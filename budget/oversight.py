"""Owner-only diagnostics and reversible projections. No ledger writes."""

import json
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import forms, rules
from .log import log
from .receipt import today
from .statement_merchants import native_aliases


class Edit(BaseModel):
    action: Literal[
        "correct", "undo", "duplicate", "keep", "update", "exclude", "include"
    ]
    version: str
    target: str = ""
    merchant: str = Field(default="", max_length=180)
    day: date | None = None
    amount: int = Field(default=0, strict=True, ge=-999999999, le=999999999)
    category: str | None = None
    learn: bool = False


class Control(BaseModel):
    kind: Literal["template", "exemption", "suggestion"]
    key: str
    version: str
    action: Literal["pause", "resume", "forget"]


def exceptions(store):
    return store.run("""select 'Failed extraction' title,count(*) n,'/?health=1' url,'Open the source email and retry extraction.' hint from failed_job having count(*)>0
    union all select 'Email cleanup failed',count(*),'/activity','Check Gmail authorization before the next automatic retry.' from item where cleanup='failed' having count(*)>0
    union all select 'Unknown notification format',count(*),'/?health=1','Inspect recent bank alerts and scan for missing mail.' from layout_sample where kind='unknown' and stamp>=unixepoch()-604800 having count(*)>0
    union all select 'Suspended templates',count(*),'/activity?tab=rules','Validation found differences. Review the affected bank templates.' from pattern where status in ('investigate','disabled') having count(*)>0
    union all select 'Unassigned account',count(*),'/inbox','Edit these pending transactions to select an account.' from item where account is null and state='pending' having count(*)>0
    union all select 'Statement investigation',count(*),'/reconcile?resume=1','Review the unresolved comparison in Reconcile.' from proposal where state='inline' and kind='investigate' having count(*)>0""")


def controls(db):
    for kind, sql in [
        (
            "template",
            """select fingerprint key,bank||' · '||kind label,status,observations,verified,failures,last_seen stamp,exists(select 1 from template_pause where key=fingerprint) paused from pattern order by last_seen desc""",
        ),
        (
            "exemption",
            """select e.scope key,e.stamp,(select merchant from item where json_extract(payload,'$.scope')=e.scope order by id desc limit 1) label from exemption e""",
        ),
        (
            "suggestion",
            "select cast(item as text) key,merchant label,account,category from correction where category is not null and learn=1",
        ),
    ]:
        for r in db.execute(sql):
            yield dict(r, kind=kind)


def version(s, obj):
    return forms.session_hash(s, json.dumps(obj, sort_keys=True))


def valid_date(day):
    try:
        value = date.fromisoformat(day)
        return value.isoformat() == day and 1 < value.year < 9999
    except (TypeError, ValueError):
        return False


def candidate_rows(row, t, ledger, names):
    candidates = []
    for x in ledger:
        if (
            not x.get("id")
            or x.get("account") != row["account"]
            or any(x.get(k) for k in ("tombstone", "is_child", "parent_id", "error"))
        ):
            continue
        if not valid_date(x.get("date")) or type(x.get("amount")) is not int:
            continue
        days = (date.fromisoformat(x["date"]) - date.fromisoformat(t["date"])).days
        if abs(days) > 7:
            continue
        name = names.get(x.get("payee")) or x.get("imported_payee") or "Unknown"
        exact = bool(
            (t.get("imported_id") and x.get("imported_id") == t["imported_id"])
            or rules.same_source(x.get("notes") or "", row["mid"], row["idx"])
        )
        same = x["amount"] == t["amount_cents"]
        if not exact:
            if not any(
                rules.similar(t["merchant"], v) for v in (name, x.get("imported_payee"))
            ):
                continue
            if not same and (
                abs(days) > 3
                or x["amount"] * t["amount_cents"] <= 0
                or abs(x["amount"] - t["amount_cents"]) > abs(t["amount_cents"]) * 0.4
            ):
                continue
        candidates.append(
            dict(
                id=x["id"],
                name=name,
                day=x["date"],
                amount=x["amount"],
                days=days,
                exact=exact,
                same=same,
                protected=rules.protected(x),
            )
        )
    return sorted(
        candidates,
        key=lambda c: (not c["exact"], not c["same"], abs(c["days"]), c["id"]),
    )


BASE = """select i.id,i.mid,i.idx,i.account,i.payload,i.state,i.outcome,i.decision,c.action,c.target,c.changes,c.ledger,c.learn,c.revision
from item i left join correction c on c.item=i.id """


def assess(s, row, ledger, names):
    t = json.loads(row["payload"])
    source = dict(
        merchant=t["merchant"],
        day=t["date"],
        amount=t["amount_cents"],
        category=t.get("category"),
    )
    eligible = bool(
        row["account"] and valid_date(t.get("date")) and t.get("amount_cents")
    )
    matches = candidate_rows(row, t, ledger, names) if eligible else []
    keys = {m["id"] for m in matches}
    evidence = version(
        s, sorted([x for x in ledger if x.get("id") in keys], key=lambda x: x["id"])
    )
    action = row["action"]
    stale = bool(action and row["ledger"] != evidence)
    if row["state"] != "completed":
        status = "Pending"
    elif stale:
        status = "Changed"
    elif action == "exclude" or (row["outcome"] == "skipped" and not action):
        status = "Excluded"
    elif action:
        status = "Projected"
    elif not eligible:
        status = "Incomplete"
    elif len(matches) == 1 and matches[0]["exact"] and matches[0]["same"]:
        status = "Matched"
    elif matches:
        status = "Check match"
    else:
        status = "Missing"
    return dict(
        source=source,
        candidates=matches,
        status=status,
        action=action,
        target=row["target"],
        changes=json.loads(row["changes"] or "{}"),
        stale=stale,
        version=version(s, [row, evidence]),
        ledger=evidence,
        editable=bool(
            eligible and s.store.mode == "dry-run" and row["state"] == "completed"
        ),
        outcome=row["outcome"],
    )


def load_item(s, item):
    if not 0 < item < 2**63:
        raise HTTPException(400, "Invalid transaction.")
    rows = s.store.run(BASE + "where i.id=?", (item,))
    if not rows:
        raise HTTPException(404, "Transaction unavailable.")
    row = rows[0]
    refs = s.api.references()
    names, _ = native_aliases(refs)
    day = json.loads(row["payload"]).get("date")
    ledger = (
        s.api.lookup(row["account"], rules.shift(day, -7), rules.shift(day, 7))
        if valid_date(day) and row["account"]
        else []
    )
    if row["account"] and not any(
        a["id"] == row["account"] and not a.get("tombstone") for a in refs["accounts"]
    ):
        raise HTTPException(409, "Account unavailable. Check Actual.")
    result = assess(s, row, ledger, names)
    result["categories"] = {
        c["id"]: c.get("name") or c["id"]
        for c in refs["categories"]
        if not c.get("hidden")
    }
    return row, result


def save(s, item, data):
    if s.store.mode != "dry-run":
        raise HTTPException(403, "Projections require dry run.")
    row, r = load_item(s, item)
    stale = HTTPException(409, "Transaction changed. Reload before deciding.")
    if data.version != r["version"] or (r["stale"] and data.action != "undo"):
        raise stale
    if not r["editable"]:
        raise HTTPException(400, "Review this transaction in Inbox.")
    target = next((m for m in r["candidates"] if m["id"] == data.target), None)
    src = r["source"]
    changes = {}
    action = data.action
    if action == "correct":
        if (
            not valid_date(str(data.day))
            or not data.amount
            or not data.merchant.strip()
            or (data.category and data.category not in r["categories"])
            or (data.learn and not data.category)
        ):
            raise HTTPException(
                400, "Check merchant, date, nonzero amount and category."
            )
        changes = dict(
            merchant=data.merchant.strip(),
            day=str(data.day),
            amount=data.amount,
            category=data.category,
        )
    elif action in ("duplicate", "update"):
        if not target or (
            action == "update"
            and (
                target["protected"]
                or target["same"]
                or target["amount"] * src["amount"] <= 0
            )
        ):
            raise stale
        if action == "update":
            changes = {"amount": src["amount"]}
    elif action == "keep" and (
        not r["candidates"] or any(m["exact"] for m in r["candidates"])
    ):
        raise stale
    elif action == "include" and r["status"] != "Missing":
        raise stale
    elif action == "exclude" and row["outcome"] != "simulated":
        raise stale
    elif action == "undo" and not row["action"]:
        raise stale
    with closing(s.store.connect()) as db, db:
        db.execute("begin immediate")
        current = db.execute(BASE + "where i.id=?", (item,)).fetchone()
        if not current or dict(current) != row:
            raise stale
        if action == "undo":
            db.execute("delete from correction where item=?", (item,))
        else:
            if row["action"]:
                raise stale
            if (
                action == "update"
                and db.execute(
                    "select 1 from correction where target=? and action='update'",
                    (data.target,),
                ).fetchone()
            ):
                raise HTTPException(
                    409, "Another projection already updates that entry."
                )
            learn = action == "correct" and data.learn
            db.execute(
                """insert into correction(item,action,target,changes,ledger,account,merchant,category,learn,revision) values(?,?,?,?,?,?,?,?,?,1)""",
                (
                    item,
                    action,
                    data.target
                    if target and action in ("duplicate", "update")
                    else None,
                    json.dumps(changes),
                    r["ledger"],
                    row["account"],
                    rules.norm(src["merchant"]),
                    data.category if learn else None,
                    learn,
                ),
            )
        db.execute(
            "insert into audit(item,stamp,event,detail) values(?,unixepoch(),'dry-run projection',?)",
            (item, action),
        )
    log("projection_saved", item=item, action=action)
    return {"ok": True}


def mount(router, s):
    store = s.store

    @router.get("/coverage")
    def coverage():
        refs = s.api.references()
        names, _ = native_aliases(refs)
        accounts = {a["id"]: a["name"] for a in refs["accounts"]}
        groups = defaultdict(list)
        for row in store.run(
            BASE
            + "join mail m on m.mid=i.mid where m.created>=unixepoch()-2592000 order by i.id desc"
        ):
            groups[row["account"]].append(row)
        result = []
        for account, rows in groups.items():
            days = [json.loads(row["payload"]).get("date") for row in rows]
            valid = [
                d
                for d in days
                if valid_date(d)
                and str(today() - timedelta(days=365))
                <= d
                <= str(today() + timedelta(days=1))
            ]
            try:
                ledger = (
                    s.api.lookup(
                        account, rules.shift(min(valid), -7), rules.shift(max(valid), 7)
                    )
                    if valid and account in accounts
                    else []
                )
            except (httpx.HTTPError, ValueError, OSError):
                ledger = None
            by_day = defaultdict(list)
            for x in ledger or []:
                if valid_date(x.get("date")):
                    by_day[x["date"]].append(x)
            details = []
            for row, day in zip(rows, days, strict=True):
                t = json.loads(row["payload"])
                if not valid_date(day) or not account or not t.get("amount_cents"):
                    status = "Incomplete"
                elif ledger is None or day not in valid or account not in accounts:
                    status = "Unavailable"
                else:
                    window = [
                        x
                        for n in range(-7, 8)
                        for x in by_day.get(rules.shift(day, n), ())
                    ]
                    status = assess(s, row, window, names)["status"]
                details.append(
                    dict(
                        id=str(row["id"]),
                        merchant=t["merchant"],
                        day=day,
                        amount=t["amount_cents"],
                        status=status,
                        projected=bool(row["action"]),
                    )
                )
            result.append(
                dict(
                    name=accounts.get(account, "Unknown account"),
                    counts=Counter(x["status"] for x in details),
                    items=details,
                )
            )
        return result

    @router.get("/comparison/{item}")
    def comparison(item: int):
        return load_item(s, item)[1]

    @router.post("/comparison/{item}")
    def decide(item: int, data: Edit):
        return save(s, item, data)

    @router.get("/automation")
    def automation():
        with closing(store.connect()) as db:
            rows = [dict(row, version=version(s, row)) for row in controls(db)]
        refs = s.api.references()
        return dict(
            rows=rows,
            actual=sum(
                not x.get("disabled") and not x.get("tombstone")
                for x in refs.get("rules", [])
            ),
            accounts={x["id"]: x["name"] for x in refs["accounts"]},
            categories={x["id"]: x.get("name") for x in refs["categories"]},
        )

    @router.post("/automation")
    def change(data: Control):
        with closing(store.connect()) as db, db:
            db.execute("begin immediate")
            row = next(
                (
                    r
                    for r in controls(db)
                    if r["kind"] == data.kind and r["key"] == data.key
                ),
                None,
            )
            if not row or version(s, row) != data.version:
                raise HTTPException(409, "Rule changed. Refresh before editing.")
            if data.kind == "template" and data.action == "pause" and not row["paused"]:
                db.execute("insert into template_pause values(?)", (data.key,))
            elif data.kind == "template" and data.action == "resume" and row["paused"]:
                db.execute("delete from template_pause where key=?", (data.key,))
            elif data.kind == "exemption" and data.action == "forget":
                db.execute("delete from exemption where scope=?", (data.key,))
            elif data.kind == "suggestion" and data.action == "forget":
                db.execute(
                    "update correction set learn=0,revision=revision+1 where item=?",
                    (data.key,),
                )
            else:
                raise HTTPException(400, "Invalid rule action.")
        log("automation_control", kind=data.kind, action=data.action)
        return {"ok": True}
