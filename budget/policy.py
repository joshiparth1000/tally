"""Only suggest categories from visible Actual categories. Never create rules."""

import json
import re
import time
from datetime import date
from statistics import median

from . import category_rules
from .config import Limits
from .log import log
from .patterns import digest
from .rules import norm, shift, valid

RISK = re.compile(
    r"\b(hold|temporary|estimated|adjustment|tip|fuel|gas|pump|hotel|rental|reversal|reversed|provisional|verification|refund|deposit|restaurant|may change|not final|preauth\w*)\b",
    re.I,
)


def summary_dates(parsed, rows, diff):
    """Return verified dates only if every descriptor and identity agrees."""
    if (
        parsed.kind != "summary"
        or parsed.bank != "wells"
        or not parsed.rows
        or len(parsed.rows) != len(rows)
        or any(
            not re.fullmatch(r"\d+\.(date|merchant|bank_reference)", field)
            for field in diff
        )
    ):
        return
    dates = []
    for idx, (source, t) in enumerate(zip(parsed.rows, rows, strict=True), 1):
        if (
            not norm(t["merchant"])
            or t["amount_cents"] != source["amount_cents"]
            or t["index"] != idx
            or t.get("review_classification") != "none"
            or t["state"] != "ready"
        ):
            return
        day = descriptor_date(source, t, parsed.mail["id"])
        if not day:
            return
        dates.append(day)
    return dates


def descriptor_date(source, t, mid):
    description = norm(source["merchant"])
    merchant = norm(t["merchant"])
    reference = norm(t.get("bank_reference"))
    gmail = t["imported_id"] == f"gmail:{mid}:txn:{t['index']}"
    if description.startswith("PURCHASE AUTHORIZED ON "):
        match = re.fullmatch(
            r"PURCHASE AUTHORIZED ON (\d{2}) (\d{2}) (.+) ([A-Z]\d{15}) CARD \d{4}",
            description,
        )
        if (
            not match
            or not re.search(r" \d{3,6}$", merchant)
            or not (match[3] + " ").startswith(merchant + " ")
            or match[4] != reference
        ):
            return
        if (
            not gmail
            and t["imported_id"]
            != f"bank:{t['account']}:{t['date']}:{t['amount_cents']}:{reference}"
        ):
            return
        if valid_summary_date(t, source, match[1] + match[2]):
            return t["date"]
        return
    if not gmail:
        return
    if not reference and t["date"] == source["date"]:
        if description == merchant:
            return t["date"]
        if (
            merchant == "CHASE CREDIT CARD AUTOPAY"
            and source["amount_cents"] < 0
            and re.fullmatch(
                r"CHASE CREDIT CRD AUTOPAY \d{6} \d{15}(?: [A-Z]+)*", description
            )
        ):
            return t["date"]
    if not description.startswith(merchant + " "):
        return
    detail = re.fullmatch(
        r"(MONEYLINE|PAYMENT) (\d{6}) ([A-Z0-9]+)(?: .*)?",
        description[len(merchant) + 1 :],
    )
    if not detail or len(reference) < 8:
        return
    kind, stamp, trace = detail.groups()
    if trace != reference and not (
        kind == "PAYMENT"
        and re.fullmatch(r"\d{9}", reference)
        and re.fullmatch(reference + r"[A-Z]{5}", trace)
    ):
        return
    if valid_summary_date(t, source, stamp):
        return source["date"]


def valid_summary_date(t, source, stamp):
    try:
        embedded = date.fromisoformat(t["date"])
        posted = date.fromisoformat(source["date"])
    except (TypeError, ValueError):
        return False
    return (
        source["amount_cents"] < 0
        and 0 <= (posted - embedded).days <= 3
        and any(embedded.strftime(fmt) == stamp for fmt in ("%y%m%d", "%m%d%y", "%m%d"))
    )


PARSER_REVIEW = "Bank parser and model disagree. Verify the financial fields."


def confirmed_dates(store, parsed, rows, diff, binding):
    if diff and binding and parsed.kind == "summary":
        dates = summary_dates(parsed, rows, diff)
        if dates and store.bindings(binding) == {t["account"] for t in rows}:
            return dates


def enrich(store, parsed, observation, rows, refs):
    if not parsed or not observation:
        return
    diff = json.loads(observation.differences)
    financial = any(
        x.split(".")[-1]
        in (
            "count",
            "index",
            "amount_cents",
            "date",
            "account",
            "bank_reference",
            "account_conflict",
            "account_mixed",
        )
        for x in diff
    )
    dates = confirmed_dates(store, parsed, rows, diff, observation.binding)
    if dates:
        observation = observation._replace(
            raw=observation.differences, differences="[]"
        )
        log("summary_fields_verified", transactions=len(rows))
    for i, t in enumerate(rows):
        if t["state"] == "skipped":
            continue
        if dates:
            t["date"] = dates[i]
        elif financial:
            t.update(
                state="pending",
                requires_review=True,
                review_reason=PARSER_REVIEW,
            )
        risk = RISK.search(
            parsed.body + " " + t["merchant"] + " " + str(t.get("review_reason"))
        )
        if risk and parsed.kind == "purchase" and t["state"] == "ready":
            t.update(
                state="pending",
                requires_review=True,
                review_reason="Possible temporary amount. Confirm the final charge.",
            )
        if len(parsed.rows) != len(rows) or not valid(t, refs):
            continue
        source = parsed.rows[i]
        if source.get("merchant") and not financial:
            t["imported_payee"] = source["merchant"]
        if not observation.binding or not norm(t["merchant"]):
            continue
        scope = digest(
            json.dumps(
                [parsed.key, observation.binding, t["account"], norm(t["merchant"])]
            )
        )
        t["scope"] = scope
        if diff or risk:
            store.run("delete from exemption where scope=?", (scope,))
            continue
        if abs(t["amount_cents"]) > store.limits.ceiling:
            store.run("delete from exemption where scope=?", (scope,))
            continue
        if (
            parsed.kind != "purchase"
            or len(rows) != 1
            or not source.get("merchant")
            or norm(source["merchant"]) != norm(t["merchant"])
            or t.get("review_classification") in ("ambiguous", "invalid", "duplicate")
            or t["state"] != "pending"
            or not -store.limits.ceiling <= t["amount_cents"] < 0
            or not re.fullmatch(
                r"(?:transaction |purchase |amount |is )*(?:pending|pending authorization|pending purchase)[. ]*",
                str(t.get("review_reason")).lower(),
            )
        ):
            continue
        history = store.run(
            """select decision,cast(json_extract(payload,'$.amount_cents') as bigint) amount,exists(select 1 from audit a where a.item=item.id and a.event='edited') or exists(select 1 from settlement_change c where c.mid=item.mid) corrected from item
          where (decision='ignored' or state in ('verified','completed')) and decided>? and json_extract(payload,'$.scope')=?""",
            (time.time() - 180 * 86400, scope),
        )
        if len(history) < store.limits.approvals or any(
            x["decision"] != "approved" or x["corrected"] for x in history
        ):
            continue
        if abs(t["amount_cents"]) > 3 * median(abs(x["amount"]) for x in history):
            store.run("delete from exemption where scope=?", (scope,))
            continue
        if store.run("select 1 from exemption where scope=?", (scope,)):
            t.update(
                state="ready", requires_review=False, review_reason=None, exempt=True
            )
            log("exemption_applied")
        else:
            t["remember"] = True

    return observation


DEFAULT_LIMITS = Limits()


def category(t, refs, api, limits=DEFAULT_LIMITS, *, store=None):
    if "rules" not in refs:
        return
    t["category"] = None
    t.pop("category_label", None)
    t.pop("category_source", None)
    raw = t.get("imported_payee") or t["merchant"]
    cats = {
        x["id"]: x.get("name", "") for x in refs["categories"] if not x.get("hidden")
    }
    if not valid(t, refs) or not cats:
        return
    names = {p["id"]: p for p in refs["payees"]}
    candidates = [
        k
        for k, p in names.items()
        if (p.get("name") or "").strip().lower() == t["merchant"].strip().lower()
    ]
    match = category_rules.preview(
        refs,
        raw,
        t["account"],
        t["amount_cents"],
        candidates[0] if len(candidates) == 1 else None,
    )
    uncertain = match.uncertain or len(candidates) > 1
    if match.blocked or names.get(match.payee, {}).get("transfer_acct"):
        return
    if match.category:
        if not uncertain and match.category in cats:
            t.update(category_label=cats[match.category], category_source="Actual rule")
        return
    if re.search(r"\b(transfer|autopay|payment|pymt)\b", raw, re.I) or any(
        p.get("transfer_acct")
        and norm(p.get("name")) in (norm(raw), norm(t["merchant"]))
        for p in names.values()
    ):
        return
    if "category_preferences" not in refs:
        refs["category_preferences"] = api.category_preferences()
    enabled, allowed = refs["category_preferences"]
    if (
        not enabled
        or (match.payee and match.payee not in allowed)
        or any(k not in allowed for k in candidates)
    ):
        return
    if store and store.mode == "dry-run" and not uncertain and norm(t["merchant"]):
        suggestions = store.run(
            """select distinct category from correction where learn=1 and account=? and merchant=?
            and (cast(json_extract(changes,'$.amount') as bigint)>0)=(?=1)""",
            (t["account"], norm(t["merchant"]), t["amount_cents"] > 0),
        )
        if len(suggestions) == 1 and suggestions[0]["category"] in cats:
            t.update(
                category_label=cats[suggestions[0]["category"]],
                category_source="Remembered correction",
            )
            return
    try:
        ledger = api.lookup(t["account"], shift(t["date"], -365), shift(t["date"], -1))
        examples, ambiguous = category_rules.history(
            t, ledger, match.payee, cats, raw, allowed
        )
        if examples is None:
            return
        uncertain = uncertain or ambiguous
        if not uncertain and len(examples) >= 5:
            t.update(
                category=examples[0],
                category_label=cats[examples[0]],
                category_source="Consistent history",
            )
            return
        result = api.suggest(
            raw,
            cats,
            examples,
            direction="inflow" if t["amount_cents"] > 0 else "outflow",
        )
        suggestion = result["category"]
        score = result["confidence"]
        if (
            type(score) not in (float, int)
            or not 0 <= score <= 1
            or suggestion not in cats
        ):
            return
        if (
            not uncertain
            and score >= limits.confidence / 100
            and len(examples) >= 3
            and examples.count(suggestion) == len(examples)
        ):
            t["category"] = suggestion
    except Exception as exc:
        log("category_unavailable", error=type(exc).__name__)
        return
    if suggestion in cats:
        t.update(category_label=cats[suggestion], category_source="AI suggestion")
