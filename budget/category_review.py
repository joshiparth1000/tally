"""Read-through category evidence and explicitly confirmed native rules."""

import hmac
import json
import time
from collections import Counter, defaultdict
from datetime import timedelta
from threading import Lock
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import category_rules as rules
from .exceptions import advise
from .log import log
from .patterns import digest
from .receipt import today
from .rule_health import LEVELS, inspect_rules
from .statement_merchants import compatible, merchant_key


class Confirmation(BaseModel, extra="forbid"):
    confirm: Literal[
        "create-in-actual", "update-in-actual", "remove-in-actual", "keep", "explain"
    ]
    token: str = Field(pattern="^[0-9a-f]{64}$")
    expires: int = Field(strict=True)


def evidence(store, ledger, cats):
    """Join exact Actual IDs to the original baseline, never infer who edited it."""
    current = {digest(x["id"]): x for x in ledger if x.get("id")}
    labels = {digest(k): v for k, v in cats.items()}
    changes = []
    agreement = compared = 0
    corrected = {}
    for row in store.run("""select i.idx,i.merchant,o.ledger_baseline,
        json_extract(i.payload,'$.category_source') source,
        json_extract(i.payload,'$.category_label') label
        from observation o join item i using(mid) where o.ledger_baseline is not null"""):
        before = json.loads(row["ledger_baseline"] or "{}").get(str(row["idx"]))
        if not before:
            continue
        x = current.get(before["id"])
        if not x:
            continue
        old = before["category"]
        new = x.get("category")
        split = x.get("is_parent") or x.get("subtransactions")
        if (
            not split
            and row["source"] == "AI suggestion"
            and new in cats
            and row["label"]
        ):
            compared += 1
            agreement += int(row["label"] == cats[new])
        if old == digest(str(new)):
            continue
        kind = (
            "Split"
            if split
            else "First category"
            if old == digest("None")
            else "Category changed"
            if new
            else "Category removed"
        )
        if kind == "Category changed" and before.get("payee") == digest(
            str(x.get("payee"))
        ):
            corrected[x["id"]] = old
        changes.append(
            dict(
                day=x["date"],
                name=row["merchant"],
                kind=kind,
                prior=labels.get(
                    old, "Uncategorized" if old == digest("None") else "Unavailable"
                ),
                current="Multiple categories"
                if split
                else cats.get(new, "Unavailable" if new else "Uncategorized"),
            )
        )
    return dict(
        changes=sorted(changes, key=lambda x: x["day"], reverse=True),
        compared=compared,
        agreement=agreement,
    ), corrected


def shape(payee, account, inflow, category):
    return dict(
        stage=None,
        conditionsOp="and",
        conditions=[
            dict(field="payee", op="is", value=payee),
            dict(field="account", op="is", value=account),
            dict(field="amount", op="gt" if inflow else "lt", value=0),
        ],
        actions=[dict(op="set", field="category", value=category)],
    )


def replacement(refs, scope, rows, corrected, cats):
    # Only a single default-stage category setter with this exact scope.
    # Never reinterpret or rewrite a broader, custom or multi-action rule.
    recent = rows[:5]
    if len(recent) < 5 or len({x.get("category") for x in recent}) != 1:
        return None
    target = recent[0].get("category")
    if target not in cats:
        return None
    if len(rows) > 5 and any(
        x.get("category") != target and x["date"] == recent[-1]["date"]
        for x in rows[5:]
    ):
        return None
    expected = shape(*scope, target)
    found = []
    for r in rules.active(refs):
        if not r.get("id") or len(r.get("actions") or []) != 1:
            continue
        current = r["actions"][0].get("value")
        if not isinstance(current, str) or current not in cats or current == target:
            continue
        normalized = dict(r)
        for key in ("conditions", "actions"):
            normalized[key] = [
                {k: v for k, v in entry.items() if k != "type"}
                for entry in r.get(key, [])
            ]
        if normalized["actions"][0].get("options") == {"splitIndex": 0}:
            normalized["actions"][0].pop("options")
        if any(normalized.get(k) != v for k, v in shape(*scope, current).items()):
            continue
        dates = {x["date"] for x in recent if corrected.get(x["id"]) == digest(current)}
        if len(dates) >= 3:
            found.append((dict(expected, id=r["id"]), current))
    return found[0] if len(found) == 1 else None


def daily(s):
    report, _ = analyze(s, None, 0)
    updates = sum(bool(item.get("previous")) for item in report["items"])
    s.store.run(
        "insert into tally_category_scan(id,stamp,updates,issues) values(1,unixepoch(),?,?) on conflict(id) do update set stamp=excluded.stamp,updates=excluded.updates,issues=excluded.issues",
        (updates, len(report["issues"])),
    )
    s.store.run(
        "insert into tally_agreement values(1,unixepoch(),?,?,?) on conflict(id) do update set stamp=excluded.stamp,agreed=excluded.agreed,compared=excluded.compared,attention=excluded.attention",
        (
            report["agreement"],
            report["compared"],
            sum(
                not x["kept"] and x["status"] in ("Needs review", "Broken")
                for x in report["health"]
            ),
        ),
    )
    log(
        "category_review_finished",
        updates=updates,
        issues=len(report["issues"]),
        covered=report["covered"],
    )


def analyze(s, session, expires):
    refs = s.api.references()
    enabled, allowed = s.api.category_preferences()
    accounts = {
        x["id"]: x["name"]
        for x in refs["accounts"]
        if not any(x.get(k) for k in ("tombstone", "closed", "offbudget"))
    }
    cats = {
        x["id"]: x["name"]
        for x in refs["categories"]
        if x.get("name") and not x.get("hidden") and not x.get("tombstone")
    }
    names = {
        p["id"]: p["name"]
        for p in refs["payees"]
        if p.get("name") and not p.get("transfer_acct") and not p.get("tombstone")
    }
    end = today()
    start = str(end - timedelta(days=364))
    ledger = []
    groups = defaultdict(list)
    splits = set()
    for account in accounts:
        for x in s.api.lookup(account, start, str(end)):
            if (
                x.get("account") != account
                or x.get("tombstone")
                or x.get("error")
                or not start <= str(x.get("date")) <= str(end)
            ):
                continue
            ledger.append(x)
            pid = x.get("payee")
            if pid not in names:
                continue
            if x.get("is_parent") or x.get("subtransactions"):
                splits.add(pid)
            if rules.ordinary(x):
                groups[pid, account, x["amount"] > 0].append(x)
    summary, corrected = evidence(s.store, ledger, cats)
    items = []
    actions = {}
    total = covered = missing = 0
    health = []
    issues = []
    seen = set()
    rules_digest = digest(
        json.dumps(sorted(json.dumps(r, sort_keys=True) for r in rules.active(refs)))
    )

    def authorize(operation, evidence, payload):
        material = json.dumps(
            [session, expires, rules_digest, operation, evidence], sort_keys=True
        )
        token = hmac.digest(
            s.key, b"category-rule/" + material.encode(), "sha256"
        ).hex()
        actions[token] = (operation, payload)
        return token

    for view, meta in inspect_rules(s.store, refs, ledger, corrected, end):
        health.append(view)
        if view["status"] == "Healthy" or view["kept"]:
            continue
        issues.append(view["title"])
        if session:
            evidence_material = [view.copy(), meta]
            view["keep"] = authorize(
                "keep", evidence_material, (meta["key"], meta["signature"])
            )
            if meta["removable"]:
                view["remove"] = authorize(
                    "remove-in-actual", evidence_material, view["id"]
                )
            if view["compared"] > view["agreed"]:
                facts = dict(
                    kind="rule preview vs current ledger, execution unknown",
                    compared=view["compared"],
                    agree=view["agreed"],
                    category_changes=view["edits"],
                    distinct_outcomes=len(view["outcomes"]),
                    options=["monitor", "review conditions", "review target"],
                )
                view["explain"] = authorize("explain", evidence_material, facts)
    health.sort(key=lambda v: (v["kept"], -LEVELS.index(v["status"]), v["title"]))
    for (pid, aid, inflow), rows in groups.items():
        rows.sort(key=lambda x: (x["date"], x["id"]), reverse=True)
        seen.add(pid)
        total += len(rows)
        distribution = Counter(x.get("category") for x in rows)
        missing += distribution[None]
        predicted = [
            rules.preview(refs, x.get("imported_payee") or "", aid, x["amount"], pid)
            for x in rows
        ]
        hits = [
            (x, p)
            for x, p in zip(rows, predicted, strict=True)
            if p.category in cats and not p.uncertain and not p.blocked
        ]
        covered += len(hits)
        differences = sum(
            1
            for x, p in hits
            if x.get("category") in cats and x["category"] != p.category
        )
        if len(rows) < 3 and len(distribution) <= 1:
            continue
        cat, n = distribution.most_common(1)[0]
        label = cats.get(cat)
        blocked = any(
            p.uncertain or p.blocked or p.category or p.payee != pid for p in predicted
        )
        if not enabled or pid not in allowed:
            continue
        scope = (pid, aid, inflow)
        update = (
            replacement(refs, scope, rows, corrected, cats)
            if differences and len(hits) == len(rows)
            else None
        )
        change = None
        previous = None
        if pid in splits:
            reason = "Split purchase on file"
        elif update and all(
            p.category == update[1] and p.payee == pid for _, p in hits
        ):
            change, old = update
            previous = cats[old]
            cat = rows[0]["category"]
            label = cats[cat]
            n = distribution[cat]
            reason = "Update rule"
        elif len(distribution) > 1:
            reason = "Mixed or incomplete history"
        elif not label:
            continue
        elif blocked:
            if len(hits) == len(rows):
                continue
            reason = "Check existing rules"
        elif len(rows) < 5 or len({x["date"] for x in rows}) < 3:
            reason = "Gather more history"
        else:
            reason = "Suggested rule"
            change = shape(*scope, cat)
        samples = [
            dict(
                day=x["date"],
                amount=x["amount"],
                category=cats.get(
                    x.get("category"),
                    "Unavailable" if x.get("category") else "Uncategorized",
                ),
            )
            for x in rows
        ]
        item = dict(
            name=names[pid],
            account=accounts[aid],
            direction="Inflow" if inflow else "Outflow",
            reason=reason,
            previous=previous,
            category=label,
            count=n,
            examples=samples,
        )
        if change and rules.overlap(refs, scope, change.get("id")):
            item.update(reason="Check overlapping rules", previous=None)
            change = None
        if change and session:
            item["token"] = authorize(
                "update-in-actual" if "id" in change else "create-in-actual",
                [change, item, [x["id"] for x in rows]],
                change,
            )
        items.append(item)
    aliases = []
    keys = sorted(
        (merchant_key(names[p]), names[p]) for p in seen if enabled and p in allowed
    )
    for i, (key, name) in enumerate(keys):
        for other, alias in keys[i + 1 :]:
            if not other.startswith(key):
                break
            if compatible(key, other):
                aliases.append([name, alias])
    items.sort(key=lambda x: (-len(x["examples"]), x["name"]))
    return dict(
        enabled=enabled,
        expires=expires,
        items=items,
        issues=issues,
        health=health,
        aliases=aliases,
        total=total,
        covered=covered,
        missing=missing,
        **summary,
    ), actions


def mount(router, s, cookie):
    gate = Lock()

    @router.get("/automation/categories")
    def report(request: Request):
        result, _ = analyze(s, request.cookies[cookie], int(time.time()) + 900)
        last = s.store.run("select stamp,updates,issues from tally_category_scan")
        return dict(result, last=last[0] if last else None)

    @router.post("/automation/categories")
    def approve(request: Request, body: Confirmation):
        with gate:
            if not time.time() < body.expires <= time.time() + 900:
                raise HTTPException(409, "Preview expired. Refresh the evidence.")
            _, actions = analyze(s, request.cookies[cookie], body.expires)
            action = actions.get(body.token)
            if not action or body.expires <= time.time():
                raise HTTPException(
                    409, "The rule or its evidence changed. Refresh before approving."
                )
            operation, rule = action
            if operation != body.confirm:
                raise HTTPException(409, "Confirm the displayed action.")
            if operation == "keep":
                key, signature = rule
                s.store.run(
                    "update tally_rule_watch set kept=?,until_day=? where key=?",
                    (signature, today().toordinal() + 90, key),
                )
                return {"ok": True}
            if operation == "explain":
                return {"advice": advise(s, rule)}
            s.store.run(
                "delete from tally_rule_confirmation where expires<=unixepoch()"
            )
            if not s.store.run(
                "insert into tally_rule_confirmation values(?,?) on conflict do nothing returning token",
                (body.token, body.expires),
            ):
                raise HTTPException(
                    409, "Already submitted. Check Actual before trying again."
                )
            try:
                if operation == "remove-in-actual":
                    s.api.remove_category_rule(rule)
                else:
                    s.api.save_category_rule(rule)
            except Exception as exc:
                log("native_rule_unconfirmed", error=type(exc).__name__)
                raise HTTPException(
                    502, "Could not confirm the change. Check Actual before retrying."
                ) from exc
            log("native_category_rule_saved", action=body.confirm)
            return {"ok": True}
