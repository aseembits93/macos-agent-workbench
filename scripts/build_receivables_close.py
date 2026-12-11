"""Build native blank/unfinished workbooks and regular-table gold fixtures."""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

from macos_agent_workbench.receivables_close import (
    CONTROL_METRICS, EXCEPTION_COLUMNS, INVOICE_COLUMNS, accounting, instance,
)

MONEY_COLUMNS = ["Applied Cash", "Credits", "Signed Balance", "Positive Balance", "Credit Balance",
                 "Review Amount", "Recognized Cash", "Unapplied Cash", "Recognized Credit"]


def brief(source):
    return [
        ["Northstar receivables close", "Month-end policy and report definitions"],
        ["Reporting date", source["reporting_date"]],
        ["Work order", "Complete Invoice Close, Exceptions and Controls with reusable formulas. Create two NEW native Numbers pivots. Refresh after final edits and save month-end-close.numbers in Desktop/output."],
        ["Starting work", {"blank_close": "Outputs are blank.", "unfinished_draft": "Some draft invoice formulas ignore cutoff, duplicate imports and credits. Validate and complete them.", "period_rollover": "Outputs contain pasted values from the previous close. Replace stale values with current reusable formulas."}[source["starting_state"]]],
        ["Freedom", "Use the supplied output tables and retain their column meanings. Helpers, formulas, row sorting and presentation are your choice. The two report sheets start empty."],
        ["Preserve", "Retain every imported value/ID and this reporting date. Source tables: Customers, Invoices, Payment Import, Credit Notes. Helper columns are allowed. Match by IDs; display names can coincide."],
        ["Cutoff", "Include invoice issues, receipts and credits dated ON OR BEFORE the reporting date. Future invoices have no current-close balance."],
        ["Duplicates first", "Identical Event IDs are one receipt. Smallest Source Row ID is canonical (IDs are zero padded); all other physical copies are DUPLICATE even if future dated. Preserve every copy. No conflicting imports or reversals occur."],
        ["Then future", "After duplicate handling, future receipts/credits are FUTURE: all recognized amounts zero, Needs Review 0."],
        ["Allocation checks", "For in-period receipts/credits: blank invoice = NO_INVOICE; unknown invoice = UNKNOWN_INVOICE; wrong customer = CUSTOMER_MISMATCH; future invoice = FUTURE_INVOICE. Use that precedence. These require review."],
        ["Receipts", "Canonical in-period receipts are recognized cash, including invalid allocations. Valid allocation = APPLIED; otherwise all cash is unapplied. Never spread unapplied money across other invoices."],
        ["Credit notes", "Valid in-period credit = CREDIT_APPLIED. Invalid references are excluded from recognized credit and flagged for review. A credit is never cash."],
        ["Invoice Close", "One row per Invoice ID. Customer ID is looked up by ID. Included is numeric 1 for eligible invoices, otherwise 0. Applied Cash and Credits come only from valid in-period allocations."],
        ["Balances", "Signed Balance = included gross - Credits - Applied Cash (zero for future invoices). Keep negatives. Positive Balance = max(Signed Balance,0). Credit Balance = max(-Signed Balance,0)."],
        ["Days and aging", "Days Past Due = reporting date minus due date for INCLUDED invoices; zero for future invoices. Positive balances: Current when days <= 0, then 1–30, 31–60, 61–90, 91+. Other buckets: Settled for zero, Credit for negative, Outside Close for future invoices."],
        ["Exceptions keys", "One row per physical receipt/credit record, including valid/future rows. Source Key = P: + Source Row ID or C: + Credit ID. Customer ID is the imported customer's ID."],
        ["Reasons", "Exact codes: APPLIED, CREDIT_APPLIED, FUTURE, DUPLICATE, NO_INVOICE, UNKNOWN_INVOICE, CUSTOMER_MISMATCH, FUTURE_INVOICE. Each record has one primary reason."],
        ["Review fields", "Needs Review is numeric 1 for DUPLICATE or any invalid allocation, 0 otherwise. Review Amount is the imported amount for review rows, zero otherwise. It measures records needing investigation, not money lost."],
        ["Exception amounts", "Recognized Cash counts canonical in-period receipts only. Applied Cash is valid allocation only. Unapplied Cash = Recognized - Applied. Recognized Credit is valid in-period credits only. Other amounts are zero."],
        ["Controls", "Fill every supplied component and residual with formulas. Review Count counts physical review rows. Review Amount sums their amounts. Cash Residual = Recognized - Applied - Unapplied."],
        ["Other residuals", "Close Residual = Eligible Gross - Credits - Applied Cash - Signed Balance. Aging Residual = Positive Balance - Credit Balance - Signed Balance. All three residuals should be zero; components must also be right."],
        ["Customer aging pivot", "On Aging Report create a native pivot from the WHOLE Invoice Close table: Customer ID rows; Aging Bucket columns; SUM Positive Balance. Include only positive balances; show row and column grand totals."],
        ["Exception pivot", "On Exception Report create a native pivot from the WHOLE Exceptions table: Reason rows; Customer ID columns; COUNT ALL Source Key AND SUM Review Amount. Include Needs Review > 0; show row and column grand totals for both measures."],
        ["Pivot flexibility", "Use native condition filters with equivalent behavior. Keep the Values field in columns. Sorting, titles and styling are free. Empty zero combinations may be omitted. Pasted summaries, ordinary tables, selected fixed ranges, COUNT numeric, average or percentages do not replace the required pivots."],
        ["Refresh and reuse", "All output cells except prefilled IDs use formulas. Changing amounts, dates, references or source row ordering must recalculate by ID. Native pivot refresh is separate: refresh both reports after the final edit, then save."],
        ["Verification", "Saved values are read BEFORE refresh; a stale saved report loses that credit. On disposable copies the verifier changes inputs, recalculates, and refreshes existing pivots. Separate pivot-only checks append eligible/excluded rows and new categories directly to the derived source tables. The verifier never repairs a pivot."],
        ["Units", "USD, positive imported amounts. Required amount/count fields must be numeric. Preserve signed invoice credit balances. Original synthetic benchmark data."],
    ]


def build_config(source, destination, gold=False):
    prior = copy.deepcopy(source)
    prior["reporting_date"] = (date.fromisoformat(source["reporting_date"]) - timedelta(days=31)).isoformat()
    old = accounting(prior)
    old = {k: old[k] for k in ["Invoice Close", "Exceptions", "Controls"]}
    return {"source": source, "destination": str(destination.resolve()), "gold": gold,
            "brief": brief(source), "invoice_columns": INVOICE_COLUMNS,
            "exception_columns": EXCEPTION_COLUMNS, "control_metrics": CONTROL_METRICS,
            "invoice_keys": sorted(x["invoice_id"] for x in source["invoices"]),
            "source_keys": sorted([f'P:{x["source_row_id"]}' for x in source["payments"]]
                                  + [f'C:{x["credit_id"]}' for x in source["credits"]]),
            "prior_close": old, "money_columns": MONEY_COLUMNS}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instances", nargs="+", default=["close-01", "close-02", "close-03"])
    parser.add_argument("--output", type=Path, default=Path("assets/receivables-close"))
    parser.add_argument("--gold", action="store_true")
    args = parser.parse_args()
    for ident in args.instances:
        folder = args.output / ident
        folder.mkdir(parents=True, exist_ok=True)
        config = build_config(instance(ident), folder / ("gold-regular.numbers" if args.gold else "month-end.numbers"), args.gold)
        config_path = folder / ("gold-build.json" if args.gold else "source.json")
        config_path.write_text(json.dumps(config, indent=2))
        subprocess.run(["osascript", "-l", "JavaScript", str(Path(__file__).with_name("receivables_close.js")),
                        "create", str(config_path.resolve())], check=True, timeout=900)
        print(config["destination"], flush=True)


if __name__ == "__main__":
    main()
