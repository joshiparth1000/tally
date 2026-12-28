"""Single-owner Tally API. Email capabilities never grant dashboard access."""

import hashlib
import hmac
import json
import secrets
import time
from contextlib import closing
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import (
    access,
    actions,
    category_review,
    exceptions,
    forms,
    insights,
    oversight,
    refunds,
)
from .log import log
from .metrics import metrics

COOKIE = "__Host-tally"
DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS tally_session(id TEXT PRIMARY KEY, expires INTEGER, idle INTEGER, persist INTEGER);
CREATE TABLE IF NOT EXISTS tally_agreement(id INTEGER PRIMARY KEY,stamp INTEGER,agreed INTEGER,compared INTEGER,attention INTEGER);
CREATE TABLE IF NOT EXISTS tally_category_scan(id INTEGER PRIMARY KEY, stamp INTEGER, updates INTEGER, issues INTEGER);
CREATE TABLE IF NOT EXISTS tally_rule_watch(key TEXT PRIMARY KEY, first_day INTEGER, last_day INTEGER, kept TEXT, until_day INTEGER);
CREATE TABLE IF NOT EXISTS tally_rule_confirmation(token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tally_failure(stamp INTEGER);
CREATE TABLE IF NOT EXISTS refund_link(credit TEXT PRIMARY KEY, purchase TEXT NOT NULL, account TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refund_expected(purchase TEXT PRIMARY KEY, account TEXT NOT NULL, amount INTEGER NOT NULL);
"""


class Pick(BaseModel):
    kind: Literal["transaction", "schedule"]
    id: str = Field(max_length=128)
    version: str = Field(max_length=64)
    action: str = Field(max_length=16)


class Selection(BaseModel):
    picks: list[Pick] = Field(min_length=1, max_length=100)


class Workspace(BaseModel):
    purpose: Literal["receipt", "upload", "edit"]
    item: int | None = Field(default=None, gt=0, lt=2**63)


def mount(app, s, wake):
    store = s.store
    password = s.api.env.get("TALLY_PASSWORD")
    if not password:
        return
    with closing(store.connect()) as db:
        db.executescript(SCHEMA)

    # Kubernetes already provides the shared password. Keep only a keyed
    # verifier here and invalidate every prior session on credential rotation.
    def verifier(value):
        return hmac.digest(s.key, b"tally-login\0" + value.encode(), "sha256")

    expected = verifier(password)

    def session_id(value):
        return hmac.digest(expected, value.encode(), "sha256").hex()

    gate = Lock()

    def same_origin(request: Request):
        if request.headers.get("x-tally") != "1" or (
            request.method != "GET"
            and request.headers.get("origin") != s.api.env["PUBLIC_URL"].rstrip("/")
        ):
            raise HTTPException(403, "Open Tally on its own domain.")

    def owner(request: Request):
        cookie = request.cookies.get(COOKIE)
        if not cookie or len(cookie) != 43:
            raise HTTPException(401, "Sign in to continue.")
        key = session_id(cookie)
        active = (
            "where id=? and expires>unixepoch() and (persist=1 or idle>unixepoch())"
        )
        query = (
            "select id from tally_session " + active
            if request.headers.get("x-tally-passive") == "1"
            else "update tally_session set idle=unixepoch()+1800 "
            + active
            + " returning id"
        )
        if not store.run(query, (key,)):
            raise HTTPException(401, "Sign in to continue.")

    api = APIRouter(prefix="/api/v1", dependencies=[Depends(same_origin)])
    private = APIRouter(dependencies=[Depends(owner)])

    @api.post("/login")
    async def login(request: Request, response: Response):
        if (
            request.headers.get("content-type") != "application/json"
            or not request.headers.get("content-length", "").isdigit()
            or int(request.headers["content-length"]) > 2048
        ):
            raise HTTPException(400, "Invalid sign-in request.")
        try:
            body = await request.json()
            value = body["password"]
            if not isinstance(value, str):
                raise ValueError
            candidate = verifier(value)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, "Enter your password.") from exc

        token, ttl = await run_in_threadpool(
            authenticate, candidate, body.get("remember") is True
        )
        response.set_cookie(
            COOKIE,
            token,
            secure=True,
            httponly=True,
            samesite="strict",
            path="/",
            max_age=ttl,
        )
        return {"ok": True}

    def authenticate(candidate, remember):
        now = int(time.time())
        with gate:
            store.run("delete from tally_failure where stamp<=?", (now - 900,))
            row = store.run("select count(*) n,max(stamp) last from tally_failure")[0]
            if row["n"] >= 5 and now - row["last"] < min(
                300, 5 * 2 ** min(row["n"] - 5, 6)
            ):
                raise HTTPException(
                    429, "Too many attempts. Wait a few minutes and retry."
                )
            if not hmac.compare_digest(candidate, expected):
                store.run("insert into tally_failure values(?)", (now,))
                log("tally_login_failed")
                raise HTTPException(401, "Incorrect password.")
            store.run("delete from tally_failure")
            store.run(
                "delete from tally_session where expires<=? or (persist=0 and idle<=?)",
                (now, now),
            )
            token = secrets.token_urlsafe(32)
            ttl = 30 * DAY if remember else DAY
            store.run(
                "insert into tally_session values(?,?,?,?)",
                (session_id(token), now + ttl, now + 1800, int(remember)),
            )
            log("tally_login")
            return token, ttl

    @private.post("/logout")
    def logout(request: Request, response: Response):
        store.run(
            "delete from tally_session where id=?",
            (session_id(request.cookies[COOKIE]),),
        )
        response.delete_cookie(
            COOKIE, path="/", secure=True, httponly=True, samesite="strict"
        )
        return {"ok": True}

    @private.get("/session")
    def session():
        return {"mode": store.mode}

    @private.post("/workspace")
    def workspace(data: Workspace):
        if data.purpose == "edit":
            if not data.item or not store.pending(data.item):
                raise HTTPException(409, "Review is no longer pending.")
        elif data.item is not None:
            raise HTTPException(400)
        if data.purpose == "receipt" and s.api.env.get("RECEIPT_MODE") != "dry-run":
            raise HTTPException(409, "Receipt processing is unavailable.")
        token = secrets.token_urlsafe(32)
        # The signed-in browser exchanges this immediately. No email is issued.
        store.run(
            "insert into access values(?,?,?,?,?,null)",
            (
                access.digest(token),
                data.purpose,
                data.item,
                # Dashboard grants must not count toward email throttling.
                None,
                time.time() + 60,
            ),
        )
        return {"token": token}

    def version(row):
        return hashlib.sha256(
            f"{row['id']}/{row['payload']}/{row['revision']}".encode()
        ).hexdigest()

    def item(row):
        p = json.loads(row["payload"])
        reason = row["reason"] or p.get("review_reason")
        return dict(
            id=str(row["id"]),
            version=version(row),
            kind="transaction",
            merchant=row["merchant"] or "Unknown merchant",
            date=p.get("date"),
            amount=p.get("amount_cents"),
            category=p.get("category_label"),
            account=p.get("account_label"),
            state=row["state"],
            outcome=row["outcome"],
            error=row["error"],
            reason=reason,
            created=row["created"],
            remember=bool(p.get("remember") and not row["reason"]),
            duplicate="duplicate" in str(reason).lower(),
        )

    base = """select i.*,m.created,
    (select max(id) from audit where item=i.id) revision,
    (select detail from audit where item=i.id and event='pending' order by id desc limit 1) reason
    from item i join mail m on m.mid=i.mid """

    completed = "i.state='completed' and m.created>=unixepoch()-604800"
    automatic = """i.decision is null and i.outcome in ('created','updated','simulated')
        and not exists(select 1 from notice where item=i.id)"""

    @private.get("/overview")
    def overview():
        stats = store.run(f"""select count(*) processed,count(*) filter(where {automatic}) automatic
            from item i join mail m on i.mid=m.mid where {completed}""")[0]
        pending = [
            item(r)
            for r in store.run(
                base + "where i.state in ('pending','failed') order by i.id desc"
            )
        ]
        schedules = [
            dict(
                id=r["id"],
                kind="schedule",
                version=str(r["version"]),
                label=json.loads(r["payload"])["label"],
            )
            for r in store.run(
                "select * from proposal where kind='schedule' and state='pending' and due<=unixepoch() order by due,id"
            )
        ]
        count = store.run(
            f"select count(*) n from proposal where {forms.STATEMENT_PENDING}"
        )[0]["n"]
        with metrics.guard:
            values = metrics.values.copy()
        alerts = [
            label
            for key, label in [
                ("oauth", "Google sign-in"),
                ("gmail", "Gmail"),
                ("model", "AI model"),
                ("actual", "Actual Budget"),
            ]
            if values.get(key + "_failure_since")
        ]
        last = values.get("last_poll_seconds", 0)
        if not last or time.time() - last > 900:
            alerts.append("Gmail polling")
        failed = store.run("select count(*) n from failed_job")[0]["n"]
        if failed:
            alerts.append(f"{failed} failed jobs")
        if values.get("integrity_failed"):
            alerts.append("Database integrity")
        return dict(
            exceptions=exceptions.summary(store) + oversight.exceptions(store),
            stats=stats,
            items=pending,
            schedules=schedules,
            discrepancies=count,
            alerts=alerts,
            last=last,
            recent=[item(r) for r in store.run(base + "order by i.id desc limit 5")],
        )

    @private.get("/activity")
    def activity(
        q: str = "",
        before: int = 0,
        merchant: int = 0,
        transaction: int = 0,
        view: Literal[
            "all",
            "automatic",
            "processed",
            "reviewed",
            "failed",
            "delayed",
            "uncleaned",
        ] = "all",
        start: int = 0,
        end: int = 0,
    ):
        if len(q) > 120 or not all(
            0 <= n < 2**63 for n in (before, merchant, transaction)
        ):
            raise HTTPException(400)
        if (start or end) and not (
            0 < start < end < 2**63 and end - start <= 31 * 86400
        ):
            raise HTTPException(400)
        done = "i.state='completed'" if start else completed
        clause = {
            "all": "",
            "processed": f"and {done}",
            "automatic": f"and {done} and {automatic}",
            "reviewed": "and i.decision is not null",
            "failed": "and i.state='failed'",
            "delayed": "and i.decision='approved' and i.state in ('ready','failed') and i.decided<unixepoch()-600",
            "uncleaned": "and i.decided<unixepoch()-900 and exists(select 1 from notice n where n.item=i.id and n.sent is not null and n.cleaned is null)",
        }[view]
        args = (before, before, q.strip())
        if start:
            clause += " and m.created>=? and m.created<?"
            args += (start, end)
        if transaction:
            clause += " and i.id=?"
            args += (transaction,)
        if merchant:
            clause += " and i.state='completed' and exists(select 1 from item sample where sample.id=? and sample.account is i.account and sample.merchant=i.merchant)"
            args += (merchant,)
        rows = store.run(
            base
            + """where (?=0 or i.id<?) and instr(lower(coalesce(i.merchant,'')||' '||coalesce(i.outcome,i.state)||' '||coalesce(json_extract(i.payload,'$.date'),'')),lower(?)) """
            + clause
            + " order by i.id desc limit 51",
            args,
        )
        return dict(items=[item(r) for r in rows[:50]], more=len(rows) > 50)

    @private.get("/activity/{item_id}")
    def events(item_id: int):
        if not 0 < item_id < 2**63:
            raise HTTPException(400)
        return store.run(
            "select stamp,event,case when event!='edited' then detail end as detail from audit where item=? order by id",
            (item_id,),
        )

    @private.post("/decisions")
    def decide(data: Selection):
        now = time.time()
        stale = HTTPException(
            409, "A review changed. Refresh the inbox. No decisions were saved."
        )
        with closing(store.connect()) as db, db:
            db.execute("begin immediate")
            for pick in data.picks:
                if pick.kind == "schedule":
                    row = db.execute(
                        "select * from proposal where id=? and kind='schedule' and state='pending' and due<=?",
                        (pick.id, now),
                    ).fetchone()
                    if (
                        not row
                        or str(row["version"]) != pick.version
                        or pick.action not in actions.CHOICES["schedule"]
                    ):
                        raise stale
                    actions.record(db, row, pick.action, now)
                    continue
                row = db.execute(
                    base + "where i.id=? and i.state='pending'", (pick.id,)
                ).fetchone()
                if not row or version(row) != pick.version:
                    raise stale
                detail = item(row)
                if pick.action not in ("approved", "ignored") and not (
                    pick.action in ("duplicate", "remember") and detail[pick.action]
                ):
                    raise stale
                if not store.apply_choice(
                    db, row["id"], row["payload"], pick.action, now
                ):
                    raise stale
        log("tally_decisions", count=len(data.picks))
        if wake:
            wake()
        return {"saved": len(data.picks)}

    exceptions.mount(private, s)
    oversight.mount(private, s)
    category_review.mount(private, s, COOKIE)
    insights.mount(private, s, automatic)
    refunds.mount(private, s)
    api.include_router(private)
    app.include_router(api)
