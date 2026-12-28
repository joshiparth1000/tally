"""Owner-only transaction evidence, merchant summaries and extraction recovery."""

import hmac
import json
import re
import time
from contextlib import closing
from datetime import date, timedelta
from itertools import islice
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import forms, patterns, rules
from .health_history import SERVICES, trends
from .integrations.litellm import CONTRACT
from .log import log
from .metrics import metrics
from .statement_merchants import native_aliases


class Mapping(BaseModel):
    source: str
    payee: str


class Retry(BaseModel):
    mid: str = Field(pattern=r"^[a-f0-9]{1,32}$")


class Replay(Retry):
    expires: int
    proof: str = Field(pattern=r"^[a-f0-9]{64}$")


def mount(router, s, automatic):
    store = s.store

    @router.get("/investigate/{item_id}")
    def investigate(item_id: int):
        if not 0 < item_id < 2**63:
            raise HTTPException(400)
        rows = store.run(
            """select i.*,o.method,p.bank,r.verdict,r.rule from item i
        left join observation o on i.mid=o.mid left join pattern p using(fingerprint)
        left join prediction r on r.item=i.id where i.id=?""",
            (item_id,),
        )
        if not rows:
            raise HTTPException(404)
        row = rows[0]
        t = json.loads(row["payload"])
        mid = row["mid"]
        facts = {
            "Bank": row["bank"],
            "Merchant": t.get("imported_payee") or t.get("merchant"),
            "Transaction date": t.get("date"),
            "Extraction": row["method"],
            "Account": t.get("account_label"),
            "Category": t.get("category_label"),
            "Category source": t.get("category_source"),
            "Review": t.get("review_reason"),
            "Classification": row["rule"] or t.get("review_classification"),
            "Prediction": row["verdict"],
            "Decision": row["decision"],
            "Outcome": row["outcome"] or row["state"],
        }
        if isinstance(t.get("amount_cents"), int):
            facts["Amount"] = f"${t['amount_cents'] / 100:,.2f}"
        if row["account"] and t.get("date"):
            try:
                d = date.fromisoformat(t["date"])
                matches = [
                    x
                    for x in s.api.lookup(
                        row["account"],
                        str(d - timedelta(days=7)),
                        str(d + timedelta(days=7)),
                    )
                    if not x.get("tombstone")
                    and not x.get("is_child")
                    and x.get("account") == row["account"]
                    and (
                        (
                            t.get("imported_id")
                            and x.get("imported_id") == t["imported_id"]
                        )
                        or rules.same_source(x.get("notes") or "", mid, row["idx"])
                    )
                ]
                facts["Exact source matches (±7 days)"] = str(len(matches))
                if len(matches) == 1:
                    x = matches[0]
                    facts["Actual transaction"] = (
                        f"{x['date']} · ${x['amount'] / 100:,.2f}"
                    )
                    for label, sql in [
                        (
                            "Receipt",
                            "select operation value from receipt_audit where target=? order by id desc limit 1",
                        ),
                        (
                            "Statement",
                            "select state value from proposal where json_extract(payload,'$.target')=? order by decided desc limit 1",
                        ),
                    ]:
                        related = store.run(sql, (x["id"],))
                        if related:
                            facts[label] = related[0]["value"]
            except (
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
                OSError,
                httpx.HTTPError,
            ):
                facts["Actual lookup"] = "Unavailable"
        return dict(
            facts={k: v for k, v in facts.items() if v},
            email=mid if re.fullmatch("[a-f0-9]+", mid) else None,
        )

    @router.get("/merchants")
    def merchants():
        refs = s.api.references()
        payees, aliases = native_aliases(refs)
        categories = {x["id"]: x.get("name") for x in refs["categories"]}
        accounts = {x["id"]: x.get("name") for x in refs["accounts"]}
        groups = {}
        for r in store.run(f"""select i.merchant,i.account,json_extract(payload,'$.category_label') category,json_extract(payload,'$.category') category_id,
        min(i.id) sample,count(*) n,sum(case when {automatic} then 1 else 0 end) auto,max(json_extract(payload,'$.date')) last
        from item i where i.state='completed' and i.merchant!='' group by 1,2,3,4"""):
            name = r["merchant"]
            g = groups.setdefault(
                (r["account"], name),
                dict(
                    sample=str(r["sample"]),
                    name=r["merchant"],
                    account=accounts.get(r["account"]),
                    count=0,
                    auto=0,
                    last="",
                    categories={},
                    rules=[payees[i] for i in aliases.get(name, ()) if payees[i]],
                ),
            )
            g["count"] += r["n"]
            g["auto"] += r["auto"]
            g["last"] = max(g["last"], r["last"] or "")
            if category := r["category"] or categories.get(r["category_id"]):
                cats = g["categories"]
                cats[category] = cats.get(category, 0) + r["n"]
        mappings = store.run(
            "select * from statement_alias join statement_alias_label using(source)"
        )
        for m in mappings:
            m.update(account=accounts.get(m["account"]), label=payees.get(m["payee"]))
        return dict(
            groups=sorted(groups.values(), key=lambda g: g["count"], reverse=True),
            mappings=mappings,
        )

    @router.post("/merchants/forget")
    def forget(data: Mapping):
        if not store.run(
            "delete from statement_alias where source=? and payee=? returning source",
            (data.source, data.payee),
        ):
            raise HTTPException(409, "Mapping changed. Reload this page.")
        log("statement_alias_forgotten")
        return {"ok": True}

    @router.get("/health/trends")
    def history(window: Literal["24h", "7d", "30d"] = "7d"):
        return trends(store, automatic, window)

    @router.get("/health")
    def health():
        v = metrics.snapshot(store)
        agreement = store.run(
            "select stamp,agreed,compared,attention from tally_agreement"
        )
        return dict(
            services=[
                dict(
                    name=name,
                    last=v.get(key + "_last_success"),
                    failed=v.get(key + "_failure_since"),
                )
                for key, name in SERVICES.items()
            ],
            poll=v.get("last_poll_seconds"),
            now=int(time.time()),
            agreement=agreement[0] if agreement else None,
            signals={
                k: v.get(k, 0)
                for k in (
                    "scheduler_enabled",
                    "queue_depth",
                    "queue_age_seconds",
                    "retrying",
                    "proposal_retries",
                    "approval_age_seconds",
                    "cleanup_age_seconds",
                    "oldest_pending_notice_seconds",
                    "integrity_failed",
                    "failed_items",
                    "patterns_active",
                    "patterns_suspended",
                    "patterns_learning",
                    "patterns_paused",
                    "templates_awaiting",
                    "receipt_month_calls",
                    "receipt_month_micros",
                )
            },
            queue=store.run(
                "select kind,count(*) n,unixepoch()-min(created) age,max(attempt) attempts from work group by kind order by age desc"
            ),
            failed=store.run(
                "select id,kind,stamp,target mid from failed_job order by stamp desc"
            ),
            dry=store.mode == "dry-run",
        )

    @router.post("/health/test")
    def test_services():
        failed = []
        for name, call in [
            ("Gmail", lambda: s.api.gmail("profile")),
            ("Actual Budget", lambda: s.api.actual("/accounts")),
        ]:
            try:
                call()
            except (httpx.HTTPError, ValueError, OSError, KeyError, RuntimeError):
                failed.append(name)
        return dict(
            message="Failed checks · " + ", ".join(failed)
            if failed
            else "Gmail and Actual responded successfully."
        )

    def dry_only():
        if store.mode != "dry-run":
            raise HTTPException(403, "Only available in dry run.")

    @router.post("/health/retry/{job}")
    def retry(job: int, data: Retry):
        dry_only()
        if not 0 < job < 2**63:
            raise HTTPException(400, "Invalid job.")
        with closing(store.connect()) as db, db:
            db.execute("begin immediate")
            if not store.take_failed_job(db, job, data.mid):
                raise HTTPException(409, "Job no longer eligible.")
            store.queue_extraction(db, data.mid)
        return dict(message="Extraction queued.")

    @router.post("/health/scan")
    def scan():
        dry_only()
        found = {}
        for query in CONTRACT["queries"]:
            search = (
                "in:anywhere newer_than:7d -in:spam from:" + query.split("from:", 1)[1]
            )
            for mid in islice(s.api.search(search, include_trash=True), 100):
                if mid in found or store.run("select 1 from mail where mid=?", (mid,)):
                    continue
                mail = s.api.read(mid)
                identified = patterns.identify(mail)
                if not identified:
                    continue
                expires = int(time.time()) + 600
                found[mid] = dict(
                    mid=mid,
                    bank=identified[0],
                    date=str(mail["date"]),
                    expires=expires,
                    proof=forms.session_hash(s, f"recover/{mid}/{expires}"),
                )
                if len(found) >= 20:
                    return list(found.values())
        return list(found.values())

    @router.post("/health/replay")
    def replay(data: Replay):
        dry_only()
        if data.expires <= time.time() or not hmac.compare_digest(
            data.proof, forms.session_hash(s, f"recover/{data.mid}/{data.expires}")
        ):
            raise HTTPException(409, "Scan again before recovering.")
        with closing(store.connect()) as db, db:
            db.execute("begin immediate")
            if not db.execute(
                "insert into mail(mid) values(?) on conflict do nothing", (data.mid,)
            ).rowcount:
                raise HTTPException(409, "Already received.")
            store.queue_extraction(db, data.mid)
        return dict(message="Notification queued.")
