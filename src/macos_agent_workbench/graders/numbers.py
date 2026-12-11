from __future__ import annotations

import copy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from ..models import ArtifactGrade, Criterion

WEIGHTS = {"paid": .20, "outstanding": .20, "overdue": .20, "customers": .25, "formulas": .15}


def expected(source: dict) -> dict:
    invoices, customers = {}, {}
    for inv in source["invoices"]:
        paid = sum(p["amount_cents"] for p in source["payments"]
                   if p["invoice_id"] == inv["invoice_id"] and p["date"] <= source["reporting_date"])
        balance = inv["amount_cents"] - paid
        overdue = balance > 0 and inv["due"] < source["reporting_date"]
        invoices[inv["invoice_id"]] = {"paid": paid, "outstanding": balance,
                                       "overdue": "Yes" if overdue else "No"}
        totals = customers.setdefault(inv["customer"], dict.fromkeys(
            ("invoiced", "paid", "outstanding", "overdue_balance"), 0))
        for k, value in {"invoiced": inv["amount_cents"], "paid": paid,
                         "outstanding": balance, "overdue_balance": balance if overdue else 0}.items():
            totals[k] += value
    return {"invoices": invoices, "customers": customers}


def probes(source: dict) -> list[tuple[str, dict]]:
    """Changed inputs on independent disposable copies; all three change an answer."""
    results = []
    s = copy.deepcopy(source)
    payment = next(p for p in s["payments"] if p["date"] <= s["reporting_date"])
    payment["amount_cents"] = max(1, payment["amount_cents"] - 1234)
    results.append(("payment_amount", s))
    s = copy.deepcopy(source)
    next(p for p in s["payments"] if p["date"] > s["reporting_date"])["date"] = s["reporting_date"]
    results.append(("payment_date", s))
    s = copy.deepcopy(source)
    s["reporting_date"] = (date.fromisoformat(s["reporting_date"]) + timedelta(days=14)).isoformat()
    results.append(("reporting_date", s))
    return results


def keyed(rows: list[dict], key: str) -> dict:
    values = {row[key]: row for row in rows}
    if len(values) != len(rows):
        raise ValueError(f"Duplicate {key}")
    return values


def cents(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value)) * 100
        if not number.is_finite() or abs(number - number.to_integral_value()) > Decimal("0.01"):
            return None
        return int(number.to_integral_value())
    except (InvalidOperation, ValueError, OverflowError):
        return None


def preserved(source: dict, snapshot: dict) -> bool:
    if snapshot.get("reporting_date") != source["reporting_date"]:
        return False
    for section, key in [("invoices", "invoice_id"), ("payments", "payment_id")]:
        actual = keyed(snapshot[section], key)
        wanted = keyed(source[section], key)
        if actual.keys() != wanted.keys():
            return False
        for identity, row in wanted.items():
            for field, value in row.items():
                if actual[identity].get(field) != value:
                    return False
    return set(keyed(snapshot["customers"], "customer")) == set(source["customers"])


def cell_scores(source: dict, snapshot: dict) -> dict[str, float]:
    want = expected(source)
    invs, custs = keyed(snapshot["invoices"], "invoice_id"), keyed(snapshot["customers"], "customer")
    scores = {}
    for field in ("paid", "outstanding", "overdue"):
        correct = 0
        for ident, values in want["invoices"].items():
            value = invs.get(ident, {}).get(field)
            correct += (value == values[field] if field == "overdue" else cents(value) == values[field])
        scores[field] = correct / len(want["invoices"])
    correct = sum(cents(custs.get(ident, {}).get(field)) == value
                  for ident, values in want["customers"].items() for field, value in values.items())
    scores["customers"] = correct / (len(want["customers"]) * 4)
    return scores


def formula_fraction(snapshot: dict) -> float:
    cells = [(row, field) for row in snapshot["invoices"] for field in ("paid", "outstanding", "overdue")]
    cells += [(row, field) for row in snapshot["customers"]
              for field in ("invoiced", "paid", "outstanding", "overdue_balance")]
    if not cells:
        return 0.0
    return sum(isinstance(row.get("formulas", {}).get(field), str) and
               row["formulas"][field].lstrip().startswith("=") for row, field in cells) / len(cells)


def grade_numbers(source: dict, evidence: dict) -> ArtifactGrade:
    try:
        baseline = evidence["baseline"]
        if not preserved(source, baseline):
            return zero("Source records, customer keys, or reporting date changed")
        scores = cell_scores(source, baseline)
        trial_scores = []
        for name, modified in probes(source):
            trial = evidence.get("probes", {}).get(name)
            if trial is None or not preserved(modified, trial):
                trial_scores.append(0.0)
            else:
                values = cell_scores(modified, trial)
                trial_scores.append(sum(values.values()) / len(values))
        scores["formulas"] = formula_fraction(baseline) * sum(trial_scores) / 3
        return ArtifactGrade(criteria=[Criterion(name=k, weight=w, score=float(scores[k]),
            evidence=(f"Formula coverage {formula_fraction(baseline):.3f}; disposable probe scores {trial_scores}"
                      if k == "formulas" else f"Correct cell fraction {scores[k]:.3f}"))
            for k, w in WEIGHTS.items()])
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return zero("Missing, corrupt, or ambiguous workbook evidence")


def zero(reason: str) -> ArtifactGrade:
    return ArtifactGrade(valid=False, preservation=[reason], criteria=[
        Criterion(name=k, weight=w, score=0.0, evidence=reason) for k, w in WEIGHTS.items()])

