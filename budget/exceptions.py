"""Evidence-based Inbox decisions. Recommendations never execute actions."""

import json
import re
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from itertools import islice
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import patterns
from .learning import DIRECT_KINDS
from .log import log, ref

BANKS = {
    "wells": "Wells Fargo",
    "capital": "Capital One",
    "chase": "Chase",
    "citi": "Citi",
}
ACTIONS = {
    "process": "Queue for dry-run processing. This can call AI and send a review email.",
    "ignore": "Dismiss just this alert. The email and regular bank processing stay unchanged.",
    "mute": "Hide future alerts with this bank and format in the exception list. Regular processing continues.",
    "later": "Remind me in 24 hours, while this issue is still active.",
    "monitor": "Keep model processing and validation enabled. Close this advisory until the evidence changes.",
    "check": "Recalculate validation from saved comparisons. This cannot force activation.",
    "reset": "Start template verification from zero. Keep historical records and require new validated examples.",
    "retry": "Retry the failed extraction. This can call AI and send a review email.",
}


class Case(BaseModel):
    key: str = Field(max_length=100)
    version: str = Field(max_length=64)


class Decision(Case):
    action: str
    mid: str = Field(default="", max_length=64)


class Advice(BaseModel):
    explanation: str = Field(min_length=8, max_length=370)
    reason: str = Field(min_length=8, max_length=370)
    action: str
    confidence: Literal["low", "medium", "high"]


def active(db):
    rows = []
    for kind, sql in [
        (
            "alert",
            """select mail_ref id,bank,stamp,fingerprint,candidates from layout_sample
      where kind='unknown' and stamp>=unixepoch()-604800 and fingerprint not in(select fingerprint from ignored_layout)
      and mail_ref not in (select mail_reference(mid) from mail) order by stamp desc""",
        ),
        (
            "template",
            """select fingerprint id,bank,kind,status,verified,observations,failures,last_seen stamp
      from pattern where status in ('investigate','disabled') order by last_seen desc""",
        ),
        (
            "failed",
            "select id,target,stamp,error from failed_job where kind='extract' order by stamp desc",
        ),
    ]:
        for raw in db.execute(sql):
            row = dict(raw)
            key = f"{kind}/{row['id']}"
            last = db.execute(
                "select id,version,action,stamp from exception_decision where case_key=? order by id desc limit 1",
                (key,),
            ).fetchone()
            evidence = patterns.digest(json.dumps(row, sort_keys=True))
            if (
                last
                and last["version"] == evidence
                and (
                    last["action"] in ("monitor", "ignore")
                    or (
                        last["action"] == "later"
                        and last["stamp"] + 86400 > time.time()
                    )
                )
            ):
                continue
            label = (
                BANKS.get(row.get("bank"), "Bank")
                + " · "
                + (row.get("kind") or "unrecognized notification")
                if kind != "failed"
                else "Extraction failed"
            )
            label += " · " + str(row["id"])[-5:]
            rows.append(
                dict(
                    key=key,
                    version=patterns.digest(evidence + str(last["id"] if last else 0)),
                    label=label,
                    stamp=row["stamp"],
                    type=kind,
                    advisory=kind == "template" and row["kind"] not in DIRECT_KINDS,
                    raw=row,
                    evidence=evidence,
                )
            )
    return rows


def summary(store):
    with closing(store.connect()) as db:
        counts = Counter((x["type"], x["advisory"]) for x in active(db))
    titles = {
        "alert": "Unknown notification format",
        "template": "Suspended templates",
        "failed": "Failed extraction",
    }
    return [
        dict(title=titles[k], n=n, advisory=a, type=k) for (k, a), n in counts.items()
    ]


def current(db, data):
    for item in active(db):
        if item["key"] == data.key and item["version"] == data.version:
            return item
    raise HTTPException(409, "This issue changed or was resolved. Refresh the list.")


def find_mail(s, row):
    sender = next((k for k, v in patterns.BANKS.items() if v == row["bank"]), None)
    if not sender:
        return
    for mid in islice(
        s.api.search(
            f"from:{sender} newer_than:10d in:anywhere -in:spam", include_trash=True
        ),
        500,
    ):
        if ref(mid) == row["id"]:
            mail = s.api.read(mid)
            parts = patterns.identify(mail)
            if parts and parts[:3] == (row["bank"], "unknown", row["fingerprint"]):
                return mid, mail, parts[3]


def field_name(value):
    field = value.split(".")[-1]
    return {
        "count": "transaction count",
        "amount_cents": "amount",
        "imported_id": "source ID",
        "bank_reference": "bank reference",
        "account": "account",
        "date": "date",
        "merchant": "merchant",
        "account_conflict": "conflicting accounts",
        "account_mixed": "mixed accounts",
        "index": "transaction order",
    }.get(field, "layout")


def ledger_check(s, mid, received):
    """An explicit source reference is evidence, never match by amount alone."""
    try:
        day = datetime.fromisoformat(received).date()
        accounts = [
            a["id"]
            for a in s.api.actual("/accounts")
            if not a.get("closed") and not a.get("tombstone") and not a.get("offbudget")
        ]
        if not accounts:
            return None
        for account in accounts:
            for tx in s.api.lookup(
                account, str(day - timedelta(days=7)), str(day + timedelta(days=7))
            ):
                if (
                    tx.get("account") != account
                    or tx.get("tombstone")
                    or tx.get("error")
                    or tx.get("is_child")
                ):
                    continue
                if (tx.get("imported_id") or "").startswith(
                    f"gmail:{mid}:txn:"
                ) or re.search(
                    r"Gmail message ID: " + re.escape(mid) + r"\b",
                    tx.get("notes") or "",
                ):
                    return True
        return False
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        OSError,
        OverflowError,
    ):
        return None


def describe(s, item):
    row = item["raw"]
    kind = item["type"]
    facts = dict(issue=kind, bank=row.get("bank"))
    email = None
    subject = None
    received = None
    choices = ["later"]
    if kind == "alert":
        why = "A bank email matched the broad alert scan, but its subject did not match a supported notification type."
        impact = "This scan did not import anything. A real purchase could be missing, or the message could be informational."
        wait = "The exception ages out seven days after detection. It does not block other alerts."
        choices += ["ignore", "mute"]
        try:
            found = find_mail(s, row)
        except (httpx.HTTPError, ValueError, KeyError, OSError, RuntimeError):
            found = None
        facts.update(candidates=row["candidates"], source_available=bool(found))
        if found:
            email, mail, body = found
            subject = mail["subject"][:180]
            received = mail.get("date")
            match = ledger_check(s, email, received)
            if match is True:
                impact = "Actual already references this email on at least one entry. Check that all transactions are covered before processing again."
            elif match is False:
                impact = "No exact email reference was found in active budget accounts within seven days of the email. A manual entry or another source could still cover it."
            else:
                impact = "Tally could not verify this email against Actual. Check the ledger before deciding."
            text = subject + " " + body[:1800]
            facts.update(
                signals=sorted(
                    set(
                        re.findall(
                            r"\b(?:payment|scheduled|autopay|reminder|statement|deposit|transfer|refund|confirmation|received|declined|purchase|charged|authorized|pending|posted|credit|balance|due|transaction|completed)\b",
                            text.lower(),
                        )
                    )
                ),
                money_present=bool(re.search(r"\$\s*\d", text)),
            )
            if facts["signals"]:
                why += (
                    " Detected terms include " + ", ".join(facts["signals"][:6]) + "."
                )
            if s.store.mode == "dry-run":
                choices.append("process")
        else:
            why += " Gmail could not verify the original message. Processing is unavailable."
    elif kind == "template":
        comparisons = s.store.run(
            """select differences,external from observation where fingerprint=? and created>coalesce((select stamp from learning_reset where fingerprint=?),-1) order by created desc limit 250""",
            (row["id"], row["id"]),
        )
        reasons = []
        for field, label in [
            ("differences", "Template and model"),
            ("external", "Extracted records and Actual"),
        ]:
            fields = sorted(
                {
                    field_name(v)
                    for r in comparisons
                    for v in json.loads(r[field] or "[]")
                }
            )
            if fields:
                reasons.append(label + " differed on " + ", ".join(fields) + ".")
        why = " ".join(reasons) or "Validation has not established a reliable match."
        impact = (
            "This notification type already uses model extraction. The warning concerns validation quality, not a processing outage."
            if item["advisory"]
            else "Direct extraction is suspended for this template. New messages use model extraction, which may take longer."
        )
        wait = "Validation continues as new evidence arrives. This warning alone does not establish a missing or incorrect transaction."
        choices = ["monitor", "check", "reset", "later"]
        facts.update(
            template=row["kind"],
            observations=row["observations"],
            verified=row["verified"],
            failures=row["failures"],
        )
    else:
        why = "Extraction exhausted its automatic retries. No completed extraction was saved for this job."
        impact = "Transactions from this email may be absent from Tally. Other messages can still process."
        wait = "The failed job stays on hold until retried."
        email = row["target"]
        if s.store.mode == "dry-run":
            choices.append("retry")
    if kind == "template":
        why += f" {row['observations'] or 0} samples observed, {row['verified'] or 0} verified."
    options = {k: ACTIONS[k] for k in choices}
    facts.update(
        why=why,
        impact=impact,
        if_untouched=wait,
        options={k: v for k, v in options.items() if k not in ("reset", "mute")},
    )
    return dict(
        fallback="monitor" if kind == "template" else "later",
        why=why,
        impact=impact,
        wait=wait,
        options=options,
        email=email,
        subject=subject,
        received=received,
    ), facts


def advise(s, facts):
    key = patterns.digest(json.dumps(facts, sort_keys=True))
    store = s.store
    with closing(store.connect()) as db, db:
        db.execute("begin immediate")
        db.execute("delete from exception_cache where expires<=unixepoch()")
        old = db.execute(
            "select answer from exception_cache where key=?", (key,)
        ).fetchone()
        if old:
            return json.loads(old[0]) if old[0] else None
        db.execute("insert into exception_cache values(?,null,unixepoch()+300)", (key,))
    try:
        result = Advice.model_validate(s.api.explain_exception(facts))
        if result.action not in facts["options"] or re.search(
            r"https?://|www[.]|@|\d{6,}", result.reason + result.explanation, re.I
        ):
            raise ValueError
    except (
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        RuntimeError,
        httpx.HTTPError,
        OSError,
    ) as exc:
        log("exception_advice_unavailable", error=type(exc).__name__)
        return None
    store.run(
        "update exception_cache set answer=?,expires=unixepoch()+604800 where key=?",
        (result.model_dump_json(), key),
    )
    return result.model_dump()


def mount(router, s):
    store = s.store

    @router.get("/exceptions")
    def cases():
        with closing(store.connect()) as db:
            items = [
                {k: v for k, v in x.items() if k not in ("raw", "evidence")}
                for x in active(db)
            ]
        return dict(
            items=items,
            recurring=store.run(
                """select json_extract(payload,'$.label') label,issued stamp from proposal
                where kind='exception' and state='sent' and json_extract(payload,'$.label') is not null
                order by issued desc limit 30"""
            ),
            history=store.run(
                "select label,action,stamp from exception_decision order by id desc limit 30"
            ),
            muted=store.run("select bank,fingerprint from ignored_layout"),
        )

    @router.post("/exceptions/analyze")
    def analyze(data: Case):
        with closing(store.connect()) as db:
            item = current(db, data)
        detail, facts = describe(s, item)
        return dict(detail, advice=advise(s, facts))

    @router.post("/exceptions/resolve")
    def resolve(data: Decision):
        with closing(store.connect()) as db:
            item = current(db, data)
        if data.action == "process":
            try:
                found = (
                    find_mail(s, item["raw"])
                    if item["type"] == "alert" and store.mode == "dry-run"
                    else None
                )
            except (
                httpx.HTTPError,
                ValueError,
                KeyError,
                OSError,
                RuntimeError,
            ) as exc:
                raise HTTPException(
                    409, "Gmail is unavailable. Try again later."
                ) from exc
            if not found or found[0] != data.mid:
                raise HTTPException(409, "Unable to verify source email.")
        with closing(store.connect()) as db, db:
            db.execute("begin immediate")
            item = current(db, data)
            row = item["raw"]
            kind = item["type"]
            action = data.action
            key = row["id"]
            if action == "later":
                message = "Deferred for 24 hours."
            elif kind == "alert" and action == "ignore":
                message = "Dismissed this alert."
            elif kind == "alert" and action == "mute":
                db.execute(
                    "insert into ignored_layout values(?,?)",
                    (row["fingerprint"], row["bank"]),
                )
                message = "Format hidden. Restore it from Activity."
            elif kind == "template" and action == "monitor":
                message = "Monitoring continues. New evidence can reopen this advisory."
            elif kind == "template" and action in ("check", "reset"):
                if action == "reset":
                    db.execute(
                        "insert into learning_reset values(?,?) on conflict(fingerprint) do update set stamp=excluded.stamp",
                        (key, time.time()),
                    )
                outcome = store.refresh_pattern(db, key)
                message = (
                    "Validation recalculated. Current status is "
                    + outcome["status"]
                    + "."
                )
            elif store.mode == "dry-run" and (
                (kind == "alert" and action == "process")
                or (kind == "failed" and action == "retry")
            ):
                mid = data.mid
                if action == "process":
                    if not db.execute(
                        "insert into mail(mid) values(?) on conflict do nothing", (mid,)
                    ).rowcount:
                        raise HTTPException(409, "Already received.")
                elif not store.take_failed_job(db, key, mid):
                    raise HTTPException(409, "Retry unavailable.")
                store.queue_extraction(db, mid)
                message = "Queued for dry-run extraction."
            else:
                raise HTTPException(400, "Action unavailable.")
            db.execute(
                "insert into exception_decision(case_key,version,label,action) values(?,?,?,?)",
                (item["key"], item["evidence"], item["label"], action),
            )
        log("exception_decision", action=action, kind=kind)
        return dict(message=message)

    @router.post("/exceptions/restore")
    def restore(data: Case):
        with closing(store.connect()) as db, db:
            if not db.execute(
                "delete from ignored_layout where fingerprint=? and bank=?",
                (data.key, data.version),
            ).rowcount:
                raise HTTPException(409, "Format already restored.")
            db.execute(
                "insert into exception_decision(case_key,version,label,action) values(?,?,?,'restore')",
                (
                    data.key,
                    data.version,
                    BANKS.get(data.version, "Bank") + " · notifications",
                ),
            )
        return {"ok": True}
