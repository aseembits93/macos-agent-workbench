"""Deterministic close inputs and an independent integer-cent accounting oracle.

This module is trusted setup/verifier code. Never install it in a rollout image.
Historical receivables/ar-* instances remain in tasks.py.
"""
from __future__ import annotations

import copy
import random
from collections import defaultdict
from datetime import date, timedelta


INVOICE_COLUMNS = ["Invoice ID", "Customer ID", "Included", "Applied Cash", "Credits",
                   "Signed Balance", "Positive Balance", "Credit Balance", "Days Past Due",
                   "Aging Bucket"]
EXCEPTION_COLUMNS = ["Source Key", "Customer ID", "Reason", "Needs Review", "Review Amount",
                     "Recognized Cash", "Applied Cash", "Unapplied Cash", "Recognized Credit"]
CONTROL_METRICS = ["Recognized Cash", "Applied Cash", "Unapplied Cash", "Eligible Gross",
                   "Credits", "Signed Balance", "Positive Balance", "Credit Balance",
                   "Review Count", "Review Amount", "Cash Residual", "Close Residual",
                   "Aging Residual"]
BUCKETS = ["Current", "1–30", "31–60", "61–90", "91+"]
REVIEW_REASONS = ["DUPLICATE", "NO_INVOICE", "UNKNOWN_INVOICE", "CUSTOMER_MISMATCH",
                  "FUTURE_INVOICE"]
REASONS = ["APPLIED", "CREDIT_APPLIED", "FUTURE", *REVIEW_REASONS]


def instance(instance_id: str) -> dict:
    if instance_id not in {"close-01", "close-02", "close-03"}:
        raise ValueError("Close instance must be close-01, close-02, or close-03")
    seed = int(instance_id[-2:])
    rng = random.Random(9100 + seed)
    cutoff = [date(2026, 11, 30), date(2026, 12, 31), date(2027, 1, 31)][seed - 1]
    count = 10 + 2 * seed
    customers = [{"customer_id": f"CUS-{seed}{i+1:02}", "name": name} for i, name in enumerate(
        ["Alder Studio", "Alder Studio", "Cedar Books", "Juniper Supply"])]
    ages = [0, 1, 30, 31, 60, 61, 90, 91, -5, -30, 30, 90, 15, 35, 65, 95]
    invoices = []
    for i in range(count):
        due = cutoff - timedelta(days=ages[i])
        issued = cutoff + timedelta(days=1) if i == 9 else min(due - timedelta(days=30), cutoff)
        invoices.append({"invoice_id": f"INV-{seed}{i+1:03}",
                         "customer_id": customers[i % 4]["customer_id"],
                         "issued": issued.isoformat(), "due": due.isoformat(),
                         "amount_cents": 65000 + 7500 * i + 137 * seed})
    payments = []

    def receipt(i, amount, day, *, invoice=None, customer=None):
        inv = invoices[i]
        row = {"source_row_id": f"ROW-{seed}{len(payments)+1:03}",
               "event_id": f"EV-{seed}{len(payments)+1:03}",
               "date": (cutoff + timedelta(days=day)).isoformat(),
               "customer_id": customer or inv["customer_id"],
               "invoice_id": inv["invoice_id"] if invoice is None else invoice,
               "amount_cents": amount}
        payments.append(row)
        return row

    split = receipt(0, 18000 + seed * 123, -8)
    receipt(0, 12000 + seed * 117, 0)
    receipt(1, invoices[1]["amount_cents"], -3)
    receipt(2, invoices[2]["amount_cents"] + 12345, -2)
    receipt(3, 28000 + seed * 111, 1)
    receipt(4, 23000 + seed * 121, 0)
    receipt(8, 19000 + seed * 131, -1)
    receipt(9, 17000 + seed * 141, -1)  # Future invoice, recognized unapplied cash.
    receipt(10, 13000 + seed * 151, -4, customer=invoices[11]["customer_id"])
    receipt(11, 15000 + seed * 161, -5, invoice="INV-MISSING")
    receipt(7, 11000 + seed * 171, -1, invoice="")
    duplicate = dict(split, source_row_id=f"ROW-{seed}{len(payments)+1:03}")
    payments.append(duplicate)
    if seed >= 2:
        receipt(12, 33000 + seed * 181, -6)
        payments.append(dict(split, source_row_id=f"ROW-{seed}{len(payments)+1:03}"))
    if seed == 3:
        receipt(14, 21000 + seed * 191, 0)
        receipt(15, 22000 + seed * 193, 2)
    credits = []

    def credit(i, amount, day, *, invoice=None, customer=None):
        inv = invoices[i]
        credits.append({"credit_id": f"CN-{seed}{len(credits)+1:03}",
                        "date": (cutoff + timedelta(days=day)).isoformat(),
                        "customer_id": customer or inv["customer_id"],
                        "invoice_id": inv["invoice_id"] if invoice is None else invoice,
                        "amount_cents": amount})

    credit(5, 21000 + seed * 101, 0)
    credit(6, invoices[6]["amount_cents"], -2)
    credit(4, 18000 + seed * 103, 1)
    credit(7, 9000 + seed * 107, -1, invoice="INV-MISSING")
    credit(8, 8000 + seed * 109, -1, customer=invoices[7]["customer_id"])
    credit(9, 7000 + seed * 113, -1)
    if seed == 3:
        credit(13, 27000 + seed * 127, -3)
    for rows in [customers, invoices, payments, credits]:
        rng.shuffle(rows)
    return {"schema_version": 1, "instance_id": instance_id,
            "reporting_date": cutoff.isoformat(), "customers": customers,
            "invoices": invoices, "payments": payments, "credits": credits,
            "starting_state": ["blank_close", "unfinished_draft", "period_rollover"][seed-1]}


def accounting(source: dict) -> dict:
    """Independent reference; no spreadsheet formulas, saved output, or native parser."""
    cutoff = date.fromisoformat(source["reporting_date"])
    invoices = {x["invoice_id"]: x for x in source["invoices"]}
    if len(invoices) != len(source["invoices"]):
        raise ValueError("Duplicate invoice ID in trusted inputs")
    events = defaultdict(list)
    for receipt in source["payments"]:
        events[receipt["event_id"]].append(receipt)
    canonical = {}
    for event, rows in events.items():
        economics = [{k: v for k, v in row.items() if k != "source_row_id"} for row in rows]
        if any(x != economics[0] for x in economics[1:]):
            raise ValueError("Conflicting imports are outside this task's scope")
        canonical[event] = min(x["source_row_id"] for x in rows)
    exceptions, applied, credited = {}, defaultdict(int), defaultdict(int)
    for kind, rows, key in [("P", source["payments"], "source_row_id"),
                            ("C", source["credits"], "credit_id")]:
        for row in rows:
            duplicate = kind == "P" and row[key] != canonical[row["event_id"]]
            future = row["date"] > source["reporting_date"]
            inv = invoices.get(row["invoice_id"])
            if duplicate:
                reason = "DUPLICATE"
            elif future:
                reason = "FUTURE"
            elif not row["invoice_id"]:
                reason = "NO_INVOICE"
            elif inv is None:
                reason = "UNKNOWN_INVOICE"
            elif inv["customer_id"] != row["customer_id"]:
                reason = "CUSTOMER_MISMATCH"
            elif inv["issued"] > source["reporting_date"]:
                reason = "FUTURE_INVOICE"
            else:
                reason = "APPLIED" if kind == "P" else "CREDIT_APPLIED"
            amount = row["amount_cents"]
            cash = amount if kind == "P" and not duplicate and not future else 0
            cash_applied = amount if reason == "APPLIED" else 0
            recognized_credit = amount if reason == "CREDIT_APPLIED" else 0
            review = int(reason in REVIEW_REASONS)
            source_key = f"{kind}:{row[key]}"
            if source_key in exceptions:
                raise ValueError("Duplicate physical source key")
            exceptions[source_key] = {"Customer ID": row["customer_id"], "Reason": reason,
                                      "Needs Review": review,
                                      "Review Amount": amount if review else 0,
                                      "Recognized Cash": cash, "Applied Cash": cash_applied,
                                      "Unapplied Cash": cash - cash_applied,
                                      "Recognized Credit": recognized_credit}
            applied[row["invoice_id"]] += cash_applied
            credited[row["invoice_id"]] += recognized_credit
    close = {}
    aging_pivot, exception_pivot = defaultdict(int), {}
    for key, inv in invoices.items():
        included = int(inv["issued"] <= source["reporting_date"])
        gross = inv["amount_cents"] if included else 0
        balance = gross - credited[key] - applied[key]
        positive, credit_balance = max(balance, 0), max(-balance, 0)
        days = (cutoff - date.fromisoformat(inv["due"])).days if included else 0
        bucket = ("Outside Close" if not included else "Credit" if balance < 0
                  else "Settled" if balance == 0 else "Current" if days <= 0
                  else "1–30" if days <= 30 else "31–60" if days <= 60
                  else "61–90" if days <= 90 else "91+")
        close[key] = {"Customer ID": inv["customer_id"], "Included": included,
                      "Applied Cash": applied[key], "Credits": credited[key],
                      "Signed Balance": balance, "Positive Balance": positive,
                      "Credit Balance": credit_balance, "Days Past Due": days,
                      "Aging Bucket": bucket}
        if positive:
            aging_pivot[(inv["customer_id"], bucket)] += positive
    for row in exceptions.values():
        if row["Needs Review"]:
            key = (row["Reason"], row["Customer ID"])
            cell = exception_pivot.setdefault(key, {"count": 0, "amount": 0})
            cell["count"] += 1
            cell["amount"] += row["Review Amount"]
    controls = {key: sum(row[key] for row in exceptions.values())
                for key in ["Recognized Cash", "Applied Cash", "Unapplied Cash", "Review Amount"]}
    controls.update({key: sum(row[key] for row in close.values())
                     for key in ["Credits", "Signed Balance", "Positive Balance", "Credit Balance"]})
    controls["Eligible Gross"] = sum(x["amount_cents"] for x in source["invoices"]
                                      if x["issued"] <= source["reporting_date"])
    controls["Review Count"] = sum(x["Needs Review"] for x in exceptions.values())
    controls["Cash Residual"] = (controls["Recognized Cash"] - controls["Applied Cash"]
                                 - controls["Unapplied Cash"])
    controls["Close Residual"] = (controls["Eligible Gross"] - controls["Credits"]
                                  - controls["Applied Cash"] - controls["Signed Balance"])
    controls["Aging Residual"] = (controls["Positive Balance"] - controls["Credit Balance"]
                                  - controls["Signed Balance"])
    return {"Invoice Close": close, "Exceptions": exceptions, "Controls": controls,
            "aging_pivot": dict(aging_pivot), "exception_pivot": exception_pivot}


def probes(source: dict) -> list[tuple[str, dict]]:
    results = []
    baseline = accounting(source)
    s = copy.deepcopy(source)
    event = next(x["event_id"] for x in sorted(s["payments"], key=lambda x: x["source_row_id"])
                 if sum(y["event_id"] == x["event_id"] for y in s["payments"]) > 1)
    for row in s["payments"]:
        if row["event_id"] == event:
            row["amount_cents"] += 12345
    credit = next(x for x in s["credits"] if baseline["Exceptions"][f'C:{x["credit_id"]}']["Reason"]
                  == "CREDIT_APPLIED" and x["amount_cents"] < 50000)
    credit["amount_cents"] += 7777
    results.append(("amounts", s))
    s = copy.deepcopy(source)
    s["reporting_date"] = (date.fromisoformat(s["reporting_date"]) + timedelta(days=1)).isoformat()
    results.append(("cutoff", s))
    s = copy.deepcopy(source)
    bad = next(x for x in s["payments"] if baseline["Exceptions"][f'P:{x["source_row_id"]}']["Reason"]
               == "CUSTOMER_MISMATCH")
    bad["customer_id"] = next(x["customer_id"] for x in s["invoices"]
                               if x["invoice_id"] == bad["invoice_id"])
    valid = next(x for x in s["payments"] if baseline["Exceptions"][f'P:{x["source_row_id"]}']["Reason"]
                 == "APPLIED" and sum(y["event_id"] == x["event_id"] for y in s["payments"]) == 1)
    valid["invoice_id"] = "PROBE-UNKNOWN"
    results.append(("allocation", s))
    s = copy.deepcopy(source)
    for key in ["customers", "invoices", "payments", "credits"]:
        s[key] = list(reversed(s[key]))
    results.append(("source_order", s))
    return results


def instruction(source: dict) -> str:
    return (
        f"Prepare Northstar's month-end receivables close as of {source['reporting_date']} "
        "from the open workbook's imported invoices, receipts and credit notes. Follow the "
        "policy and report definitions on Brief. Preserve the imports and make exceptions "
        "traceable. Complete Invoice Close, Exceptions and Controls using reusable formulas. "
        "Create two new native Numbers pivots: customer aging and exception analysis, "
        "connected to the complete output tables. Finance needs refreshable reports with "
        "totals. Refresh both after your final edits. Keep signed credit balances and "
        "unapplied cash visible separately. Keep supplied table names and column headers. "
        "Use the supplied output tables; helpers, "
        "formulas, sorting and presentation are your choice. Save "
        "/Users/agent/Desktop/output/month-end-close.numbers. "
    )
