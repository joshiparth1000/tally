"""Conservative preview. Only Actual executes the rules on import."""

import operator
from dataclasses import dataclass

from .rules import norm

COMPARE = {
    "is": operator.eq,
    "isNot": operator.ne,
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
}


def condition(c, fields):
    field, op, value = c.get("field"), c.get("op"), c.get("value")
    x = fields.get(field)
    if x is None:
        return None
    options = c.get("options") or {}
    if field == "amount":
        if set(options) - {"outflow", "inflow"} or type(value) is not int:
            return None
        if options.get("outflow"):
            if x > 0:
                return False
            x = -x
        elif options.get("inflow") and x < 0:
            return False
        return COMPARE[op](x, value) if op in COMPARE else None
    if options or not isinstance(x, str):
        return None
    if field == "imported_payee":
        x = x.lower()
        if isinstance(value, str):
            value = value.lower()
            if op == "contains":
                return value in x
            if op == "doesNotContain":
                return value not in x
        elif isinstance(value, list) and all(isinstance(v, str) for v in value):
            value = [v.lower() for v in value]
    if op in ("oneOf", "notOneOf") and isinstance(value, list):
        return (x in value) == (op == "oneOf")
    if op in ("is", "isNot") and isinstance(value, str):
        return COMPARE[op](x, value)
    return None


def matches(rule, fields):
    tests = [condition(c, fields) for c in rule.get("conditions") or []]
    join = rule.get("conditionsOp") or "and"
    if not tests or join not in ("and", "or"):
        return None
    decisive = join == "or"
    if decisive in tests:
        return decisive
    return None if None in tests else not decisive


@dataclass
class Preview:
    payee: str | None
    category: str | None = None
    uncertain: bool = False
    blocked: bool = False


def active(refs):
    return [
        r
        for r in refs.get("rules", [])
        if not r.get("disabled") and not r.get("tombstone")
    ]


def preview(refs, raw, account, amount, payee):
    result = Preview(payee)
    fields = dict(
        imported_payee=raw.strip(), account=account, amount=amount, payee=payee
    )
    rules = active(refs)
    # Do not guess precedence among conflicting setters within one stage.
    for stage in ("pre", None, "post"):
        setters = {}
        for rule in rules:
            level = rule.get("stage") or None
            if level == "default":
                level = None
            if level not in ("pre", None, "post"):
                result.uncertain = True
                continue
            if level != stage:
                continue
            hit = matches(rule, fields)
            if hit is False:
                continue
            actions = rule.get("actions") or []
            if not actions:
                result.uncertain = True
            for action in actions:
                field = action.get("field")
                if action.get("op") == "link-schedule":
                    continue
                if (
                    hit is None
                    or field not in ("payee", "category")
                    or action.get("op", "set") != "set"
                    or (action.get("options") or {}) not in ({}, {"splitIndex": 0})
                ):
                    result.uncertain = True
                    continue
                value = action.get("value")
                if not isinstance(value, str) or not value:
                    result.blocked = True
                    continue
                if field in setters and setters[field] != value:
                    result.uncertain = True
                setters[field] = value
        if "payee" in setters:
            if stage != "pre" and fields["payee"] != setters["payee"]:
                result.uncertain = True
            result.payee = fields["payee"] = setters["payee"]
        if "category" in setters:
            result.category = setters["category"]
    return result


def ordinary(x):
    return (
        type(x.get("amount")) is int
        and x["amount"] != 0
        and not any(
            x.get(k)
            for k in (
                "error",
                "tombstone",
                "is_parent",
                "parent_id",
                "is_child",
                "subtransactions",
                "transfer_id",
                "starting_balance_flag",
            )
        )
    )


def history(t, ledger, payee, cats, raw, allowed):
    examples = []
    ambiguous = False
    for x in sorted(ledger, key=lambda r: r.get("date") or "", reverse=True):
        if (
            x.get("tombstone")
            or x.get("error")
            or not x.get("date")
            or x["date"] >= t["date"]
        ):
            continue
        if (
            x.get("account", t["account"]) != t["account"]
            or type(x.get("amount")) is not int
            or (x["amount"] > 0) != (t["amount_cents"] > 0)
        ):
            continue
        if payee:
            if x.get("payee") != payee:
                continue
        elif not norm(raw) or norm(raw) != norm(x.get("imported_payee")):
            continue
        if x.get("payee") and x["payee"] not in allowed:
            return None, True
        if not ordinary(x) or x.get("category") not in cats:
            ambiguous = True
            continue
        examples.append(x["category"])
    return examples[:20], ambiguous or len(set(examples)) > 1


def overlap(refs, scope, exclude):
    """A rule might apply to a future amount even if no sample matches it."""
    payee, account, inflow = scope
    for rule in active(refs):
        if exclude and rule.get("id") == exclude:
            continue
        if not any(a.get("field") == "category" for a in rule.get("actions", [])):
            continue
        fields = dict(payee=payee, account=account)
        tests = []
        for c in rule.get("conditions") or []:
            if c.get("field") == "imported_payee":
                # This import-specific condition was already checked against
                # every historical name. Generic payee rules are checked below.
                tests.append(False)
            elif c.get("field") == "amount" and c.get("value") == 0:
                tests.append(condition(c, dict(amount=1 if inflow else -1)))
            else:
                tests.append(condition(c, fields))
        if not tests or (
            any(t is not False for t in tests)
            if rule.get("conditionsOp") == "or"
            else False not in tests
        ):
            return True
    return False
