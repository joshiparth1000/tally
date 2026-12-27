"""Track expectations and confirmed credit associations without ledger writes."""

import json
from contextlib import closing
from datetime import timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .forms import session_hash
from .receipt import today
from .rules import norm


class Change(BaseModel):
    account: str
    purchase: str
    action: Literal["expect", "cancel", "link", "unlink"]
    credit: str = ""
    amount: int = Field(default=0, ge=0, strict=True)
    version: str


def ledger(s, account):
    refs = s.api.references()
    if not any(x["id"] == account and not x.get("tombstone") for x in refs["accounts"]):
        raise HTTPException(404, "Account unavailable.")
    payees = {x["id"]: x for x in refs["payees"]}
    end = today()
    start = str(end - timedelta(days=365))
    rows = {}
    for x in s.api.lookup(account, start, str(end)):
        p = payees.get(x.get("payee"), {})
        if (
            not x.get("id")
            or x.get("account") != account
            or x.get("cleared") is not True
            or not x.get("amount")
            or any(
                x.get(k)
                for k in ("transfer_id", "is_child", "tombstone", "error", "parent_id")
            )
            or p.get("transfer_acct")
            or not start <= x["date"] <= str(end)
        ):
            continue
        label = p.get("name") or x.get("imported_payee") or ""
        if not norm(label) or any(
            word in norm(label).split()
            for word in ("AUTOPAY", "PYMT", "PAYMENT", "TRANSFER")
        ):
            continue
        rows[x["id"]] = dict(id=x["id"], name=label, date=x["date"], amount=x["amount"])
    return rows


def snapshot(s, db, account, rows):
    purchases = {
        k: dict(x, expected=0, credits=[], received=0)
        for k, x in rows.items()
        if x["amount"] < 0
    }
    used = set()
    stale = []
    for row in db.execute("select * from refund_expected where account=?", (account,)):
        purchase = row["purchase"]
        if purchase in purchases:
            purchases[purchase]["expected"] = row["amount"]
        else:
            stale.append(dict(purchase=purchase, credit=""))
    for row in db.execute(
        "select * from refund_link where account=? order by credit", (account,)
    ):
        key, c = row["purchase"], row["credit"]
        used.add(c)
        p = purchases.get(key)
        credit = rows.get(c)
        if not p or not credit or not eligible(p, credit):
            stale.append(dict(purchase=key, credit=c))
            continue
        p["credits"].append(credit)
        p["received"] += credit["amount"]
    available = {}
    for c in sorted(rows.values(), key=lambda x: (x["date"], x["id"])):
        if c["amount"] > 0 and c["id"] not in used:
            available.setdefault(norm(c["name"]), []).append(c)
    for p in purchases.values():
        p["options"] = [c for c in available.get(norm(p["name"]), []) if eligible(p, c)]
    version = session_hash(s, json.dumps([account, purchases, stale], sort_keys=True))
    return dict(purchases=list(purchases.values()), stale=stale, version=version)


def eligible(p, c):
    return (
        norm(p["name"]) == norm(c["name"])
        and p["date"] <= c["date"]
        and 0 < c["amount"] <= -p["amount"] - p["received"]
    )


def mount(router, s):
    @router.get("/refunds")
    def refunds(account: str = ""):
        if not account:
            return dict(
                accounts=[
                    dict(id=x["id"], name=x["name"])
                    for x in s.api.actual("/accounts")
                    if not x.get("tombstone") and not x.get("closed")
                ]
            )
        rows = ledger(s, account)
        with closing(s.store.connect()) as db:
            db.execute("begin")
            return snapshot(s, db, account, rows)

    @router.post("/refunds")
    def change(data: Change):
        account, key = data.account, data.purchase
        rows = ledger(s, account)
        with closing(s.store.connect()) as db, db:
            db.execute("begin immediate")
            state = snapshot(s, db, account, rows)
            if state["version"] != data.version:
                raise HTTPException(409, "Transactions changed. Refresh before saving.")
            p = next((x for x in state["purchases"] if x["id"] == key), None)
            if data.action == "unlink":
                db.execute(
                    "delete from refund_link where account=? and purchase=? and credit=?",
                    (account, key, data.credit),
                )
            elif data.action == "cancel":
                db.execute(
                    "delete from refund_expected where account=? and purchase=?",
                    (account, key),
                )
            elif (
                data.action == "expect"
                and p
                and p["received"] < data.amount <= -p["amount"]
            ):
                db.execute(
                    "insert into refund_expected values(?,?,?) on conflict(purchase) do update set amount=excluded.amount",
                    (key, account, data.amount),
                )
            elif (
                data.action == "link"
                and p
                and any(c["id"] == data.credit for c in p["options"])
            ):
                db.execute(
                    "insert into refund_link values(?,?,?)", (data.credit, key, account)
                )
            else:
                raise HTTPException(400, "Check the amount or matching credit.")
        return dict(ok=True)
