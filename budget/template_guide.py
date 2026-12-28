"""Owner-only explanations. Example fragments are checked against the real parsers."""

import json
import re
from collections import Counter

import httpx
from fastapi import HTTPException

from . import patterns
from .exceptions import BANKS, field_name
from .learning import DIRECT_KINDS, SUMMARY_ROWS, THRESHOLD, field_scores

# Each example is a synthetic fragment of the visible body, never stored mail.
EXAMPLES = {
    ("capital", "purchase"): (
        "Purchase authorization",
        "Spending",
        "Card ending in 1234 was used on May 10, 2026, at Corner Cafe, a pending authorization or purchase in the amount of $12.50",
        "Reads the last four digits after “ending in”, the date after “on”, the merchant after “at” and the amount after the authorization or purchase wording.",
    ),
    ("capital", "credit"): (
        "Posted card credit",
        "Money in",
        "Card...1234 Your credit has posted Hi there, Corner Cafe recently credited your account for $12.50 on May 10, 2026",
        "Reads the card ending, merchant after the greeting, credited amount and date after “on”. The standard Capital One inbox query only requests purchase alerts.",
    ),
    ("chase", "purchase"): (
        "Card purchase",
        "Spending",
        "Account Card (...1234) Date May 10, 2026 at 1:30 PM ET Merchant Corner Cafe Amount $12.50",
        "Reads the account ending in parentheses, date before the Eastern time, merchant and Amount in order.",
    ),
    ("chase", "credit"): (
        "Card credit",
        "Money in",
        "Account Card (...1234) Date May 10, 2026 at 1:30 PM ET Merchant Corner Cafe Credit Amount $12.50",
        "Reads the account ending, date and merchant. The “Credit Amount” label distinguishes a credit from a purchase.",
    ),
    ("citi", "purchase"): (
        "Card purchase",
        "Spending",
        "Amount: $12.50 Card Ending In 1234 Merchant Corner Cafe Date May 10, 2026 Time 1:30 PM",
        "Reads Amount, Card Ending In, Merchant and Date in order. Time marks the end of the date. Citi uses visible HTML text when available.",
    ),
    ("wells", "summary"): (
        "Account summary",
        "Deposits and withdrawals",
        "account ...1234 Deposits Payroll $100.00 Withdrawals Corner Cafe $12.50 As of May 10, 2026",
        "Reads the account ending and splits Deposits and Withdrawals into separate entries. Each description ends at a dollar amount. The “As of” date is the starting date. The parser rejects partially read sections.",
    ),
    ("wells", "payroll"): (
        "Payroll deposit",
        "Money in",
        "account ...1234 Salary Deposit amount: $100.00 Deposited by: Example Employer Available balance: $150.00",
        "Reads the account ending, deposit amount and depositor. The available balance ends the name and is never the deposit. The email supplies the date.",
    ),
    ("wells", "sent"): (
        "Zelle sent",
        "Spending",
        "You sent $12.50 to Alex Date: May 10, 2026 From account: ...1234 Confirmation: TEST-123",
        "Reads the amount, recipient, date, sending account ending and confirmation reference.",
    ),
    ("wells", "received"): (
        "Zelle received",
        "Money in",
        "Wells Fargo Alert Alex sent you $12.50 Date: May 10, 2026 Confirmation: TEST-123",
        "Reads the sender, amount, date and confirmation. This layout leaves the account ending unspecified.",
    ),
    ("wells", "mobile"): (
        "Mobile check deposit",
        "Money in",
        "To: ...1234 Amount: $12.50 Deposit credit date: May 10, 2026 Available: Today Confirmation code: TEST-123",
        "Reads the destination account ending, amount, deposit credit date and confirmation code. The payee is Mobile deposit.",
    ),
}


def description(row):
    bank, kind = row["bank"], row["kind"]
    try:
        rule = json.loads(row["rule"]) if row["rule"] else None
    except (ValueError, TypeError):
        rule = {}
    if patterns.valid_layout(rule):
        credit = rule["direction"] == "credit"
        name = "Credit" if credit else "Purchase"
        sample = f"{name} {rule['suffix']}: ...1234 {rule['date']}: May 10, 2026 {rule['amount']}: $12.50 {rule['merchant']}: Corner Cafe"
        fields = f"Looks for “{rule['suffix']}” for the last four digits, “{rule['date']}” for the date, “{rule['merchant']}” for the merchant and “{rule['amount']}” for the amount. Each label must be unique."
        return (
            name,
            "Money in" if credit else "Spending",
            sample,
            fields,
            "Learned labels",
        )
    if rule is None and (bank, kind) in EXAMPLES:
        return (*EXAMPLES[bank, kind], "Built-in parser")
    return (
        "Unrecognized layout",
        None,
        None,
        "No supported field mapping is available. Tally asks the model to identify the transaction.",
        "Model only",
    )


def automatic(row):
    return (
        row["kind"] in DIRECT_KINDS
        and (
            bool(row["rule"])
            or (row["bank"], row["kind"])
            not in {
                ("capital", "purchase"),
                ("wells", "sent"),
                ("wells", "received"),
                ("wells", "mobile"),
            }
        )
        and description(row)[2] is not None
    )


def title(row):
    return BANKS.get(row["bank"], "Bank") + " · " + description(row)[0]


def guide(store, key):
    row = store.pattern(key)
    if not row:
        raise HTTPException(404, "Template unavailable.")
    bank, kind = row["bank"], row["kind"]
    _, direction, sample, fields, method = description(row)
    sender = next((k for k, v in patterns.BANKS.items() if v == bank), None)
    subject = patterns.SUBJECTS.get(bank, {}).get(kind)
    observations = store.run(store.TEMPLATE_HISTORY, (key,))
    scores = field_scores(kind, reversed(observations))
    critical = [x for field, x in scores.items() if field != "merchant"]
    required = THRESHOLD.get(kind, 10)
    progress = min(x["confirmed"] for x in critical)
    rows = min(x["rows"] for x in critical)
    last = None
    for obs in observations:
        reasons = []
        for field, label in [
            ("differences", "Template vs. model"),
            ("external", "Extraction vs. Actual"),
        ]:
            differences = sorted(
                {field_name(v) for v in json.loads(obs[field] or "[]")}
            )
            if differences:
                reasons.append(label + " · " + ", ".join(differences))
        if reasons:
            last = dict(stamp=obs["created"], reasons=reasons)
            break
    variants = store.run(
        "select fingerprint from pattern where bank=? and kind=? order by first_seen,fingerprint",
        (bank, kind),
    )
    recent = store.run(
        """select i.id,i.mid,i.merchant,json_extract(i.payload,'$.date') as day,cast(json_extract(i.payload,'$.amount_cents') as bigint) amount,o.method from observation o join item i using(mid) where o.fingerprint=? order by i.id desc limit 3""",
        (key,),
    )
    for item in recent:
        item["id"] = str(item["id"])
        if not re.fullmatch("[a-f0-9]+", item["mid"]):
            item["mid"] = None
    if automatic(row):
        route = "Direct extraction requires one unambiguous account from the bank and last four digits, one transaction and at least two consistent verified examples. Risk terms, references and periodic spot checks still send individual alerts to AI."
    elif kind == "summary":
        route = "AI reads these multi-entry summaries even when validation succeeds. The parser independently checks the extracted rows."
    elif bank == "capital" and kind == "purchase":
        route = "The required pending authorization wording triggers an AI check even for a validated layout."
    elif kind in ("sent", "received", "mobile"):
        route = "The confirmation reference requires AI extraction even when this template is validated."
    else:
        route = "AI processes this layout until the fields and direction can be identified reliably."
    if kind == "purchase" and automatic(row):
        route += " Whole-dollar purchases also go to AI."
    return dict(
        sender=sender,
        subject=subject,
        direction=direction,
        sample=sample,
        fields=fields,
        method=method,
        route=route,
        variants=len(variants),
        position=next(i for i, x in enumerate(variants, 1) if x["fingerprint"] == key),
        required=required,
        verified=progress,
        rowGoal=SUMMARY_ROWS if kind == "summary" else None,
        rows=rows,
        last=last,
        recent=recent,
    )


def compare_layouts(s, key):
    row = s.store.pattern(key)
    if not row:
        raise HTTPException(404, "Template unavailable.")
    variants = s.store.run(
        """select p.fingerprint,(select mid from observation o where o.fingerprint=p.fingerprint order by created desc,rowid desc limit 1) mid from pattern p where bank=? and kind=? order by first_seen,fingerprint""",
        (row["bank"], row["kind"]),
    )
    results = []
    for index, variant in enumerate(variants, 1):
        if index > 8 and variant["fingerprint"] != key:
            continue
        data = dict(
            position=index,
            selected=variant["fingerprint"] == key,
            labels=[],
            structure={},
            available=False,
        )
        results.append(data)
        if not variant["mid"]:
            continue
        try:
            layout = {}
            match = patterns.identify(s.api.read(variant["mid"]), layout=layout)
            if match and match[2] == variant["fingerprint"]:
                data.update(
                    available=True,
                    labels=layout["labels"],
                    structure=Counter(layout["tags"]),
                )
        except (ValueError, KeyError, httpx.HTTPError, RuntimeError, OSError):
            continue
    return results
