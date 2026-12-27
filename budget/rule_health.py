"""Compare current rule definitions with ledger snapshots, never infer execution."""

import json
from collections import Counter
from contextlib import closing
from datetime import date

from . import category_rules as rules
from .patterns import digest

LEVELS = ("Healthy", "Monitor", "Needs review", "Broken")


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True))


def observe(store, keys, day):
    # A gap in monitoring or an edited definition restarts the observation period.
    with closing(store.connect()) as db, db:
        db.execute("begin immediate")
        db.execute("delete from tally_rule_watch where last_day < ?", (day - 7,))
        db.executemany(
            """insert into tally_rule_watch(key,first_day,last_day) values(?,?,?)
            on conflict(key) do update set last_day=excluded.last_day""",
            [(key, day, day) for key in keys],
        )
        return {
            row["key"]: dict(row)
            for row in db.execute("select * from tally_rule_watch")
        }


def inspect_rules(store, refs, ledger, corrected, end):
    active = rules.active(refs)
    names = {
        field: {
            x["id"]: x.get("name") or "Unnamed"
            for x in refs[table]
            if not x.get("tombstone")
        }
        for field, table in [
            ("category", "categories"),
            ("payee", "payees"),
            ("account", "accounts"),
        ]
    }
    excluded = {
        x["id"] for x in refs["accounts"] if x.get("closed") or x.get("offbudget")
    }
    day = end.toordinal()
    keys = [fingerprint(r) for r in active]
    watches = observe(store, keys, day)
    samples = [(x, rules.ordinary(x)) for x in ledger]
    reports = [
        assess(r, key, watches[key], samples, names, excluded, day, corrected)
        for r, key in sorted(zip(active, keys, strict=True), key=lambda pair: pair[1])
    ]
    compare(reports)
    return [finish(e, watches[e["key"]], day) for e in reports]


def assess(r, key, watch, samples, names, excluded, day, corrected):
    conditions = r.get("conditions") or []
    actions = r.get("actions") or []
    missing = set()

    def describe(c):
        field = c.get("field")
        value = c.get("value")
        values = value if isinstance(value, list) else [value]
        if field in names:
            if any(isinstance(v, str) and v and v not in names[field] for v in values):
                missing.add(field)
            label = ", ".join(
                names[field].get(v, "Unavailable") for v in values if isinstance(v, str)
            )
        elif field == "amount" and type(value) is int:
            opts = c.get("options") or {}
            field = (
                "outflow"
                if opts.get("outflow")
                else "inflow"
                if opts.get("inflow")
                else field
            )
            label = f"${value / 100:.2f}"
        elif field == "imported_payee":
            label = ", ".join(f"“{v}”" for v in values)
        else:
            label = "see Actual"
        op = c.get("op", "set")
        word = {
            "set": "→",
            "lt": "<",
            "lte": "≤",
            "gt": ">",
            "gte": "≥",
            "oneOf": "is one of",
            "isNot": "is not",
            "notOneOf": "is outside",
            "doesNotContain": "excludes",
        }.get(op, op)
        return f"{(field or 'action').replace('_', ' ')} {word} {label}"

    title = (" " + (r.get("conditionsOp") or "and") + " ").join(
        map(describe, conditions)
    )
    result = ", ".join(map(describe, actions))
    a = actions[0] if len(actions) == 1 else {}
    field = a.get("field")
    target = a.get("value")
    simple = bool(
        conditions
        and field in ("category", "payee")
        and a.get("op") == "set"
        and isinstance(target, str)
        and target
        and (a.get("options") or {}) in ({}, {"splitIndex": 0})
        and r.get("stage") in (None, "default", "pre", "post")
        and r.get("conditionsOp", "and") in ("and", "or")
    )
    fields = dict(imported_payee="", amount=1, payee="", account="")
    simple = simple and all(rules.condition(c, fields) is not None for c in conditions)
    reasons = []
    severity = 0

    def flag(level, text):
        nonlocal severity
        reasons.append(text)
        severity = max(level, severity)

    if missing:
        flag(
            3,
            "Unavailable "
            + ", ".join(sorted(missing))
            + ". Check for hidden or deleted references and repair in Actual.",
        )
    if not simple:
        flag(1, "Complex rule. Review its conditions and actions in Actual.")
    matches = []
    uncertain = not samples
    for x, eligible in samples if simple else []:
        hit = rules.matches(
            r,
            dict(
                imported_payee=(x.get("imported_payee") or "").strip() or None,
                amount=x.get("amount"),
                payee=x.get("payee"),
                account=x["account"],
            ),
        )
        if hit and eligible:
            matches.append(x)
        elif hit is not False:
            uncertain = True
    for c in conditions:
        v = c.get("value")
        if (
            c.get("field") == "imported_payee"
            and c.get("op") == "contains"
            and isinstance(v, str)
            and v.strip()
            and v != v.strip()
        ):
            extra = sum(
                v.strip().lower() in raw and v.lower() not in raw
                for raw in (
                    (x.get("imported_payee") or "").lower()
                    for x, eligible in samples
                    if eligible
                )
            )
            if extra:
                flag(
                    2,
                    f"Extra spaces exclude {extra} imported names. Check spacing in Actual.",
                )
    last = max((x["date"] for x in matches), default=None)
    age = day - watch["first_day"]
    idle = min(age, day - date.fromisoformat(last).toordinal()) if last else age
    restricted = bool(excluded) and not (
        r.get("conditionsOp", "and") == "and"
        and any(
            c.get("field") == "account"
            and c.get("op") in ("is", "oneOf")
            and all(
                isinstance(v, str) and v not in excluded
                for v in (c["value"] if isinstance(c["value"], list) else [c["value"]])
            )
            for c in conditions
            if simple
        )
    )
    if simple and (restricted or uncertain) and (not matches or idle >= 90):
        flag(
            1,
            "Some entries or accounts cannot be assessed. Usage may be understated.",
        )
    if simple and not missing and not restricted and not uncertain:
        if idle >= 365:
            flag(
                2,
                "No apparent match in a year. Consider removal after checking annual and seasonal activity.",
            )
        elif idle >= 180:
            flag(2, "No apparent match in 180 days. Check for seasonal use.")
        elif idle >= 90:
            flag(1, "No apparent match in 90 days. Monitor for seasonal activity.")
        elif not matches:
            flag(1, "No apparent matches yet. Allow more observation time.")
    values = Counter(x[field] for x in matches if x.get(field) in names[field])
    compared = sum(values.values())
    agreed = values[target] if simple else 0
    edits = (
        sum(corrected.get(x["id"]) == digest(target) for x in matches)
        if field == "category" and simple
        else 0
    )
    if edits >= 3:
        flag(
            2,
            "Repeated changes away from this category. Review the target or narrow the rule.",
        )
    if simple and matches and not compared:
        flag(1, "No comparable outcomes. Check uncategorized or unavailable targets.")
    if compared > agreed:
        mixed = len(values) > 1 and compared - max(values.values()) >= 2
        flag(
            2 if mixed or compared - agreed >= 3 else 1,
            "Mixed outcomes. Consider narrower conditions."
            if mixed
            else "Ledger differs from the current target. Check overrides and intentional edits.",
        )
    ids = {x["id"] for x in matches}
    return dict(
        key=key,
        rule=r,
        ids=ids,
        simple=simple,
        level=severity,
        reasons=reasons,
        stale=idle >= 365 and not (missing or restricted or uncertain),
        view=dict(
            title=title or "No conditions",
            result=result,
            stage=r.get("stage") or "default",
            count=len(matches) if simple else None,
            last=last,
            days=age,
            compared=compared,
            agreed=agreed,
            edits=edits,
            outcomes=[
                dict(name=names[field][v], count=n) for v, n in values.most_common()
            ],
        ),
    )


def compare(reports):
    for i, entry in enumerate(reports):
        if not entry["simple"]:
            continue
        rule = entry["rule"]
        action = rule["actions"][0]
        for other in reports[:i]:
            if not other["simple"]:
                continue
            peer = other["rule"]
            b = peer["actions"][0]
            if action["field"] != b["field"] or rule.get("stage") != peer.get("stage"):
                continue
            same = all(
                rule.get(k) == peer.get(k) for k in ("conditions", "conditionsOp")
            )
            overlap = len(entry["ids"] & other["ids"])
            if same and action == b:
                entry["duplicate"] = True
                msg = "Identical conditions and action. Keep one copy."
            elif (same or overlap) and action["value"] != b["value"]:
                msg = f"Conflicting targets on {overlap} shared entries. Review both rules."
            else:
                continue
            for left, right in ((entry, other), (other, entry)):
                left["level"] = max(2, left["level"])
                left["reasons"].append(
                    msg
                    + " Related rule: "
                    + right["view"]["title"]
                    + " → "
                    + right["view"]["result"]
                )


def finish(entry, watch, day):
    view = entry["view"]
    r = entry["rule"]
    level = entry["level"]
    view.update(status=LEVELS[level], reasons=entry["reasons"], id=r.get("id"))
    signature = fingerprint([level, entry["reasons"]])
    kept = watch["kept"] == signature and day < (watch["until_day"] or 0)
    view["kept"] = kept
    removable = bool(
        entry["simple"]
        and isinstance(r.get("id"), str)
        and r["id"]
        and level == 2
        and not kept
        and (entry.get("duplicate") or entry["stale"] or view["edits"] >= 3)
        and r["actions"][0]["field"] == "category"
        and r.get("stage") in (None, "default")
    )
    return view, dict(
        key=entry["key"],
        signature=signature,
        removable=removable,
        ids=sorted(entry["ids"]),
    )
