"""Bounded operational counts. No messages, transaction IDs or model content."""

import logging
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from math import ceil
from threading import Lock

from .rules import ZONE

SERVICES = {
    "gmail": "Gmail",
    "oauth": "Google authorization",
    "actual": "Actual Budget",
    "model": "AI model",
}
HOUR = 3600
DAY = 24 * HOUR


class History(logging.Handler):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.pending = defaultdict(Counter)
        self.writing = Lock()

    def emit(self, record):
        try:
            fields = getattr(record, "fields", {})
            event = getattr(record, "event", "")
            counts = self.pending[int(record.created) // HOUR * HOUR]
            if event in ("request_finished", "request_failed"):
                service = fields["operation"].split(".")[0]
                if service in SERVICES:
                    counts[
                        service + ("_ok" if event == "request_finished" else "_failed")
                    ] += 1
                    if service == "model" and event == "request_finished":
                        for key in ("input_tokens", "output_tokens", "reported_micros"):
                            value = fields.get(key)
                            if type(value) is int and 0 <= value < 10**12:
                                counts[key] += value
                                if key == "reported_micros":
                                    counts[key + "_calls"] += 1
            elif event == "receipt_extracted":
                counts["receipt_calls"] += 1
                counts["receipt_micros"] += fields["cost_micros"]
                counts["receipt_tokens"] += (
                    fields["prompt_tokens"] + fields["completion_tokens"]
                )
            elif event == "job_failed":
                counts["job_failures"] += 1
            elif event == "job_started" and fields.get("retry"):
                counts["retries"] += 1
        except (KeyError, TypeError, ValueError, AttributeError):
            return

    def persist(self):
        with self.writing:
            now = int(time.time()) // HOUR * HOUR
            self.acquire()
            try:
                self.pending[now]["samples"] += 1
                pending, self.pending = self.pending, defaultdict(Counter)
            finally:
                self.release()
            try:
                with closing(self.store.connect()) as db, db:
                    db.execute(
                        "delete from health_hour where stamp<?", (now - 31 * DAY,)
                    )
                    db.executemany(
                        """insert into health_hour values(?,?,?) on conflict(stamp,metric)
                        do update set value=health_hour.value+excluded.value""",
                        (
                            (stamp, k, v)
                            for stamp, counts in pending.items()
                            for k, v in counts.items()
                        ),
                    )
            except Exception as exc:
                self.acquire()
                try:
                    for stamp, counts in pending.items():
                        if stamp >= now - DAY:
                            self.pending[stamp].update(counts)
                finally:
                    self.release()
                logging.getLogger("health_history").error(
                    "history_flush_failed",
                    extra=dict(
                        event="history_flush_failed",
                        fields=dict(error=type(exc).__name__),
                    ),
                )


def timing(values):
    return dict(
        count=len(values),
        mean=sum(values) / len(values),
        p95=sorted(values)[ceil(0.95 * len(values)) - 1],
    )


def trends(store, automatic, window):
    now = int(time.time())
    step = HOUR if window == "24h" else DAY
    end = (
        now // HOUR * HOUR
        if step == HOUR
        else int(
            datetime.fromtimestamp(now, ZONE)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
    )
    start = end - ({"24h": 24, "7d": 7, "30d": 30}[window] - 1) * step
    first = store.run("select min(created) stamp from mail")[0]["stamp"]
    slots = {stamp: Counter() for stamp in range(start, end + 1, step)}

    def slot(stamp):
        return slots[start + int(stamp - start) // step * step]

    args = (start, now + 1)
    durations = defaultdict(lambda: defaultdict(list))
    timings = defaultdict(list)

    def measure(created, kind, seconds):
        timings[kind].append(seconds)
        durations[start + int(created - start) // step * step][kind].append(seconds)

    for row in store.run(
        """select m.created,m.state,o.method,o.external,o.differences
        from mail m left join observation o using(mid) where m.created>=? and m.created<?""",
        args,
    ):
        b = slot(row["created"])
        b["mail"] += 1
        b["handled"] += int(row["state"] in ("active", "done"))
        if row["method"] in ("model", "direct"):
            b["extractions"] += 1
            b["direct"] += int(row["method"] == "direct")
            if row["method"] == "model" and row["external"] is not None:
                b["verified"] += 1
                b["aligned"] += int(
                    row["external"] == "[]" and row["differences"] == "[]"
                )
    for row in store.run(
        f"""select m.created,i.state,i.processed,i.decided,i.decision,
        ({automatic}) automatic,
        (select max(cleaned) from notice where item=i.id) cleaned
        from mail m join item i using(mid) where m.created>=? and m.created<?""",
        args,
    ):
        b = slot(row["created"])
        b["transactions"] += 1
        b["reviewed"] += int(row["decision"] is not None)
        b["failed"] += int(row["state"] == "failed")
        if row["state"] == "completed":
            b["completed"] += 1
            if row["automatic"]:
                b["automatic"] += 1
                if row["processed"] and row["processed"] >= row["created"]:
                    measure(
                        row["created"], "automatic", row["processed"] - row["created"]
                    )
            if (
                row["decision"] == "approved"
                and row["decided"]
                and row["processed"]
                and row["processed"] >= row["decided"]
            ):
                measure(row["created"], "approval", row["processed"] - row["decided"])
        if row["cleaned"] and row["decided"] and row["cleaned"] >= row["decided"]:
            measure(row["created"], "cleanup", row["cleaned"] - row["decided"])
    for row in store.run("select * from health_hour where stamp>=? and stamp<?", args):
        slot(row["stamp"])[row["metric"]] += row["value"]
    totals = Counter()
    for counts in slots.values():
        totals.update(counts)
    for stamp, groups in durations.items():
        for kind, values in groups.items():
            slots[stamp][kind + "_seconds"] = sum(values) / len(values)
    return dict(
        points=[
            dict(
                start=k,
                end=k + step,
                recorded=first is not None and first < k + step,
                values=v,
            )
            for k, v in slots.items()
        ],
        totals=totals,
        timing={k: timing(v) for k, v in timings.items()},
        services=[
            dict(name=name, ok=totals[key + "_ok"], failed=totals[key + "_failed"])
            for key, name in SERVICES.items()
        ],
    )
