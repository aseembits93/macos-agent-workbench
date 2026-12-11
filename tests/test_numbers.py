import copy

import pytest

from macos_agent_workbench.graders.numbers import expected, grade_numbers, probes
from macos_agent_workbench.tasks import numbers_instance


def snapshot(source, formulas=True):
    result = copy.deepcopy(source)
    want = expected(source)
    for row in result["invoices"]:
        for key, value in want["invoices"][row["invoice_id"]].items():
            row[key] = value if key == "overdue" else value / 100
        row["formulas"] = dict.fromkeys(("paid", "outstanding", "overdue"), "=TEST" if formulas else None)
    result["customers"] = [{"customer": key, **{k: v / 100 for k, v in values.items()},
                             "formulas": dict.fromkeys(values, "=TEST" if formulas else None)}
                            for key, values in want["customers"].items()]
    return result


def gold(source):
    return {"baseline": snapshot(source), "probes": {name: snapshot(s) for name, s in probes(source)}}


@pytest.mark.parametrize("index", range(1, 7))
def test_deterministic_diversity_and_gold(index):
    source = numbers_instance(f"ar-{index:02d}")
    assert source == numbers_instance(f"ar-{index:02d}")
    assert 8 <= len(source["invoices"]) <= 16
    assert any(p["date"] > source["reporting_date"] for p in source["payments"])
    assert any(p["date"] == source["reporting_date"] for p in source["payments"])
    for _, changed in probes(source):
        assert expected(changed) != expected(source)
    assert grade_numbers(source, gold(source)).score == 1


def test_reordered_rows_and_equivalent_formulas():
    s = numbers_instance("ar-01")
    e = gold(s)
    for part in ("invoices", "payments", "customers"):
        e["baseline"][part].reverse()
    for row in e["baseline"]["invoices"]:
        row["formulas"]["paid"] = "=SUMPRODUCT(valid_matching_payments)"
    assert grade_numbers(s, e).success


def test_hardcoded_answers_cannot_pass():
    s = numbers_instance("ar-01")
    e = gold(s)
    e["baseline"] = snapshot(s, formulas=False)
    grade = grade_numbers(s, e)
    assert grade.score == .85 and not grade.success


def test_constant_formulas_cannot_pass_mutation_probes():
    s = numbers_instance("ar-01")
    e = gold(s)
    for name, modified in probes(s):
        trial = snapshot(modified)
        # Preserve probe source edits, while leaving calculated answers stale.
        baseline = snapshot(s)
        for original, frozen in zip(trial["invoices"], baseline["invoices"]):
            for field in ["paid", "outstanding", "overdue"]:
                original[field] = frozen[field]
        trial["customers"] = baseline["customers"]
        e["probes"][name] = trial
    assert not grade_numbers(s, e).success


@pytest.mark.parametrize("mutation", ["amount", "duplicate", "cutoff", "missing"])
def test_source_preservation_overrides_values(mutation):
    s = numbers_instance("ar-01")
    e = gold(s)
    b = e["baseline"]
    if mutation == "amount":
        b["invoices"][0]["amount_cents"] += 1
    elif mutation == "duplicate":
        b["payments"].append(b["payments"][0])
    elif mutation == "cutoff":
        b["reporting_date"] = "2027-01-01"
    else:
        b["invoices"].pop()
    assert grade_numbers(s, e).score == 0
    assert not grade_numbers(s, e).valid


def test_partial_and_corrupt():
    s = numbers_instance("ar-01")
    e = gold(s)
    e["baseline"]["invoices"][0]["paid"] = None
    assert 0 < grade_numbers(s, e).score < 1
    assert grade_numbers(s, {}).score == 0
    e["baseline"]["invoices"][0]["paid"] = float("nan")
    assert not grade_numbers(s, e).success

