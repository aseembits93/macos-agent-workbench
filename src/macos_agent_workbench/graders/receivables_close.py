"""Independent financial and native-pivot credit; no application automation."""
from __future__ import annotations

import math
from collections import defaultdict
from decimal import Decimal

from ..models import ArtifactGrade, Criterion
from ..receivables_close import CONTROL_METRICS, EXCEPTION_COLUMNS, INVOICE_COLUMNS, accounting, probes


MONEY_FIELDS = {"Applied Cash", "Credits", "Signed Balance", "Positive Balance", "Credit Balance",
                "Review Amount", "Recognized Cash", "Unapplied Cash", "Recognized Credit",
                "Eligible Gross", "Cash Residual", "Close Residual", "Aging Residual"}
SOURCE_COLUMNS = {
    "Customers": [("customer_id", "Customer ID"), ("name", "Display Name")],
    "Invoices": [("invoice_id", "Invoice ID"), ("customer_id", "Customer ID"), ("issued", "Issued"),
                 ("due", "Due"), ("amount_cents", "Amount")],
    "Payment Import": [("source_row_id", "Source Row ID"), ("event_id", "Event ID"), ("date", "Date"),
                       ("customer_id", "Customer ID"), ("invoice_id", "Invoice ID"), ("amount_cents", "Amount")],
    "Credit Notes": [("credit_id", "Credit ID"), ("date", "Date"), ("customer_id", "Customer ID"),
                     ("invoice_id", "Invoice ID"), ("amount_cents", "Amount")],
}
SOURCE_NAMES = {"Customers": "customers", "Invoices": "invoices", "Payment Import": "payments",
                "Credit Notes": "credits"}

# Scoring is additive, with no score cap. Native fixture calibration retains the
# raw components and comparison of candidate allocations separately.
WEIGHTS = {"cash_and_credit": .12, "exceptions": .10, "invoice_close": .14,
           "aging": .08, "controls": .06, "formula_reuse": .25,
           "aging_pivot_definition": .04, "aging_pivot_saved": .04, "aging_pivot_refresh": .045,
           "exceptions_pivot_definition": .04, "exceptions_pivot_saved": .04,
           "exceptions_pivot_refresh": .045}


def numeric(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def cents(value) -> int | None:
    if not numeric(value):
        return None
    amount = Decimal(str(value)) * 100
    rounded = amount.to_integral_value()
    return int(rounded) if abs(amount - rounded) <= Decimal("0.001") else None


def matches(field, actual, wanted) -> bool:
    if field in MONEY_FIELDS:
        return cents(actual) == wanted
    if isinstance(wanted, (int, float)):
        return numeric(actual) and actual == wanted
    return isinstance(actual, str) and actual == wanted


def tables(snapshot: dict) -> dict:
    out = {}
    required = {"Brief", "Invoice Close", "Exceptions", "Controls", *SOURCE_COLUMNS}
    for sheet in snapshot.get("sheets", []):
        for table in sheet.get("tables", []):
            if table["name"] not in required:
                continue
            if table["name"] in out:
                raise ValueError("Ambiguous duplicate table name")
            out[table["name"]] = table
    return out


def rows(table: dict, key: str) -> dict:
    matrix = table.get("values", [])
    if not matrix:
        return {}
    headers = matrix[0]
    named = [x for x in headers if isinstance(x, str) and x]
    if key not in named or len(set(named)) != len(named):
        raise ValueError("Ambiguous/missing output headers")
    out = {}
    for values in matrix[1:]:
        row = {name: value for name, value in zip(headers, values, strict=True)
               if isinstance(name, str) and name}
        ident = row[key]
        if ident is None or ident == "":
            if any(x not in (None, "") for x in values):
                raise ValueError("Unkeyed nonempty row")
            continue
        if not isinstance(ident, str) or ident in out:
            raise ValueError("Duplicate or nonstring row key")
        out[ident] = row
    return out


def preserved(source: dict, snapshot: dict) -> bool:
    try:
        tabs = tables(snapshot)
        if tabs["Brief"]["values"][1] != ["Reporting date", source["reporting_date"]]:
            return False
        for name, columns in SOURCE_COLUMNS.items():
            actual = rows(tabs[name], columns[0][1])
            wanted = {x[columns[0][0]]: x for x in source[SOURCE_NAMES[name]]}
            if actual.keys() != wanted.keys():
                return False
            for key, record in wanted.items():
                for internal, label in columns:
                    value = actual[key].get(label)
                    if internal == "amount_cents":
                        if cents(value) != record[internal]:
                            return False
                    elif record[internal] == "" and value in (None, ""):
                        continue
                    elif value != record[internal]:
                        return False
        return True
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def outputs(snapshot: dict) -> dict:
    tabs = tables(snapshot)
    return {name: rows(tabs.get(name, {}), key) for name, key in [
        ("Invoice Close", "Invoice ID"), ("Exceptions", "Source Key"), ("Controls", "Metric")]}


def average(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def correctness(source: dict, snapshot: dict) -> dict:
    wanted, actual = accounting(source), outputs(snapshot)
    groups = defaultdict(lambda: defaultdict(list))
    for key, record in wanted["Exceptions"].items():
        got = actual["Exceptions"].get(key, {})
        category = key[:1] + ":" + record["Reason"]
        for field in ["Recognized Cash", "Applied Cash", "Unapplied Cash", "Recognized Credit"]:
            groups["cash_and_credit"][category].append(matches(field, got.get(field), record[field]))
        for field in ["Customer ID", "Reason", "Needs Review", "Review Amount"]:
            groups["exceptions"][category].append(matches(field, got.get(field), record[field]))
    for key, record in wanted["Invoice Close"].items():
        got = actual["Invoice Close"].get(key, {})
        category = record["Aging Bucket"]
        for field in ["Customer ID", "Included", "Applied Cash", "Credits", "Signed Balance",
                      "Positive Balance", "Credit Balance"]:
            groups["invoice_close"][category].append(matches(field, got.get(field), record[field]))
        for field in ["Days Past Due", "Aging Bucket"]:
            groups["aging"][category].append(matches(field, got.get(field), record[field]))
    for key, value in wanted["Controls"].items():
        groups["controls"]["residuals" if key.endswith("Residual") else "components"].append(
            matches(key, actual["Controls"].get(key, {}).get("Value"), value))
    result = {name: average(average(values) for values in categories.values())
              for name, categories in groups.items()}
    # Extra output rows can otherwise fabricate exceptions or distort pivots while
    # every expected ID still happens to be present.
    for name, component in [("Exceptions", "exceptions"), ("Invoice Close", "invoice_close")]:
        if actual[name].keys() - wanted[name].keys():
            result[component] = 0.0
    return result


def formula_coverage(snapshot: dict) -> float:
    tabs = tables(snapshot)
    found = []
    for name, required in [("Invoice Close", INVOICE_COLUMNS), ("Exceptions", EXCEPTION_COLUMNS)]:
        table = tabs.get(name, {})
        matrix, formulas = table.get("values", []), table.get("formulas", [])
        if not matrix:
            found.append(False)
            continue
        key_column = matrix[0].index(required[0]) if required[0] in matrix[0] else None
        for row_index, values in enumerate(matrix[1:], 1):
            if key_column is None or values[key_column] in (None, ""):
                continue
            for field in required[1:]:
                col = matrix[0].index(field) if field in matrix[0] else -1
                value = formulas[row_index][col] if col >= 0 and row_index < len(formulas) else None
                found.append(isinstance(value, str) and value.lstrip().startswith("="))
    table = tabs.get("Controls", {})
    values, formulas = table.get("values", []), table.get("formulas", [])
    headers = values[0] if values else []
    key_col = headers.index("Metric") if "Metric" in headers else None
    value_col = headers.index("Value") if "Value" in headers else None
    by_metric = ({row[key_col]: i for i, row in enumerate(values[1:], 1)}
                 if key_col is not None else {})
    for key in CONTROL_METRICS:
        row = by_metric.get(key)
        value = (formulas[row][value_col] if row is not None and value_col is not None
                 and row < len(formulas) else None)
        found.append(isinstance(value, str) and value.lstrip().startswith("="))
    return average(found)


def changed_correctness(original: dict, modified: dict, snapshot: dict, name: str) -> float:
    before, after, got = accounting(original), accounting(modified), outputs(snapshot)
    groups = defaultdict(list)
    for table in ["Invoice Close", "Exceptions"]:
        for key, record in after[table].items():
            for field, value in record.items():
                if name == "source_order" or before[table][key][field] != value:
                    groups[table].append(matches(field, got[table].get(key, {}).get(field), value))
    for key, value in after["Controls"].items():
        if name == "source_order" or before["Controls"][key] != value:
            groups["Controls"].append(matches(key, got["Controls"].get(key, {}).get("Value"), value))
    return average(average(values) for values in groups.values())


def financial_components(source: dict, evidence: dict) -> dict:
    baseline = evidence["baseline"]
    if not preserved(source, baseline):
        raise ValueError("Immutable source records or reporting date changed")
    result = correctness(source, baseline)
    trial_scores = {}
    for name, modified in probes(source):
        snapshot = evidence.get("probes", {}).get(name)
        trial_scores[name] = (changed_correctness(source, modified, snapshot, name)
                              if snapshot and preserved(modified, snapshot) else 0.0)
    coverage = formula_coverage(baseline)
    # Reordering preserves the answers, so constants would pass that case.
    # Treat it as an invariance factor, not easy independent reuse credit.
    changing = [value for key, value in trial_scores.items() if key != "source_order"]
    result["formula_reuse"] = coverage * average(changing) * trial_scores["source_order"]
    return {"scores": result, "formula_coverage": coverage, "probe_scores": trial_scores}


def grade_close(source: dict, evidence: dict) -> ArtifactGrade:
    from ..numbers_pivot_grading import pivot_components

    reason = evidence.get("error")
    if reason or not preserved(source, evidence.get("baseline", {})):
        reason = reason or "Immutable source records or reporting date changed or missing"
        return ArtifactGrade(valid=False, preservation=[reason], criteria=[
            Criterion(name=name, weight=weight, score=0., evidence=reason)
            for name, weight in WEIGHTS.items()])
    try:
        financial = financial_components(source, evidence)
    except (KeyError, TypeError, ValueError, IndexError) as error:
        financial = {"scores": {}, "error": f"Unreadable output tables: {error}"}
    try:
        pivots = pivot_components(source, evidence)
    except (KeyError, TypeError, ValueError, IndexError) as error:
        pivots = {"error": f"Unreadable pivot evidence: {error}"}
    criteria = []
    for name, weight in WEIGHTS.items():
        if "_pivot_" in name:
            kind, component = name.split("_pivot_")
            report = pivots.get(kind, {})
            score = report.get(component + "_score", 0.)
            if component == "definition":
                failed = [key for key, passed in report.get("definition_checks", {}).items() if not passed]
                detail = "Native definition checks passed" if score == 1 else "Failed: " + ", ".join(failed)
            elif component == "saved":
                detail = (f"Saved aggregation of submitted source: {score:.4f}; "
                          f"independent financial diagnostic: {report.get('financial_display_score', 0):.4f}")
            else:
                detail = (f"Native refresh probes: {report.get('probe_scores', {})}; "
                          f"new-category/filter sentinel: {report.get('sentinel_score', 0):.4f}")
            detail = pivots.get("error") or report.get("source_aggregation_error") or detail
        else:
            score = financial["scores"].get(name, 0.)
            detail = (f"Category-balanced financial accuracy: {score:.4f}" if name != "formula_reuse" else
                      f"Formula coverage: {financial.get('formula_coverage', 0):.4f}; "
                      f"input-change probes: {financial.get('probe_scores', {})}")
            detail = financial.get("error") or detail
        criteria.append(Criterion(name=name, weight=weight, score=float(score), evidence=detail))
    return ArtifactGrade(criteria=criteria)
