import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("numbers_parser")

from macos_agent_workbench.numbers_pivot_grading import (
    cell_score, displayed_cells, expected_cells, pivot_components, saved_scores, semantic_definition, source_cells,
)
from macos_agent_workbench.numbers_pivots import inspect_pivots
from macos_agent_workbench.receivables_close import instance

ROOT = Path(__file__).resolve().parents[1] / "evidence/native/numbers-close/pivot-prototype"


def native_report(path):
    return next(t for t in inspect_pivots(ROOT / path)["tables"] if t["native_pivot_flag"])


def test_two_native_measures_and_virtual_totals_are_read_by_category():
    record = native_report("filtered-refreshed.numbers")
    snapshot = json.loads((ROOT / "vm/filtered-refreshed-native.json").read_text())
    result = displayed_cells(snapshot, record)
    assert result["CUS-A", "Current", "Customer", "count_all"] == 1
    assert result["CUS-A", "Current", "Balance", "sum"] == 200
    assert result["Grand Total", "Grand Total", "Customer", "count_all"] == 6
    assert result["Grand Total", "Grand Total", "Balance", "sum"] == 1777
    assert semantic_definition(record) == semantic_definition(native_report("filtered-saved.numbers"))


def test_wrong_bucket_cannot_pass_by_retaining_grand_total():
    record = native_report("filtered-refreshed.numbers")
    snapshot = json.loads((ROOT / "vm/filtered-refreshed-native.json").read_text())
    actual = displayed_cells(snapshot, record)
    wanted = {k: round(v * (100 if k[-1] == "sum" else 1)) for k, v in actual.items() if v}
    assert cell_score(actual, wanted) == 1
    actual["CUS-A", "Current", "Balance", "sum"] = 0
    actual["CUS-A", "91+", "Balance", "sum"] = 200
    assert 0 < cell_score(actual, wanted) < 1
    assert cell_score({k: 0 for k in actual}, wanted) == 0


def test_changed_value_score_ignores_unchanged_easy_cells():
    key = ("A", "Current", "Positive Balance", "sum")
    total = ("Grand Total", "Grand Total", "Positive Balance", "sum")
    before = {key: 10000, total: 10000}
    after = {key: 20000, total: 20000}
    assert cell_score({key: 100, total: 100}, after, before) == 0
    assert cell_score({key: 200, total: 200}, after, before) == 1


def test_correctly_removed_exception_combination_counts_as_changed_success():
    key = ("CUSTOMER_MISMATCH", "A", "Source Key", "count_all")
    before = {key: 1}
    assert cell_score({}, {}, before) == 1
    assert cell_score({key: 1}, {}, before) == 0


def test_native_filtered_cells_are_not_mistaken_for_visible_categories():
    gold = ROOT.parent / "gold"
    structure = inspect_pivots(gold / "close-01.numbers")
    snapshot = json.loads((gold / "close-01-baseline.json").read_text())
    scores = saved_scores(instance("close-01"), snapshot, structure)
    assert all(all(x["definition_checks"].values()) and x["saved_score"] == 1
               for x in scores.values())
    record = next(t for t in structure["tables"] if t["sheet"] == "Exception Report")
    assert set(record["hidden_rows"]) == {"APPLIED", "CREDIT_APPLIED", "FUTURE"}
    actual = displayed_cells(snapshot, record)
    assert not any(k[0] == "APPLIED" or k[1] == "CUS-103" for k in actual)
    assert actual["Grand Total", "Grand Total", "Source Key", "count_all"] == 8


def test_pivot_construction_uses_submitted_derived_values_independently_of_financial_oracle():
    snapshot = json.loads((ROOT.parent / "gold/close-01-baseline.json").read_text())
    source = instance("close-01")
    assert source_cells(snapshot, "aging") == expected_cells(source, "aging")
    altered = copy.deepcopy(snapshot)
    table = next(t for s in altered["sheets"] for t in s["tables"] if t["name"] == "Invoice Close")
    header = table["values"][0]
    amount = header.index("Positive Balance")
    row = next(r for r in table["values"][1:] if r[amount] > 0)
    row[amount] += 100
    key = (row[header.index("Customer ID")], row[header.index("Aging Bucket")], "Positive Balance", "sum")
    assert source_cells(altered, "aging")[key] == expected_cells(source, "aging")[key] + 10000


def test_refresh_removes_categories_without_hiding_live_grand_totals():
    folder = ROOT.parent / "verification-01/gold01"
    record = next(t for t in inspect_pivots(folder / "cutoff.numbers")["tables"]
                  if t["sheet"] == "Exception Report")
    snapshot = json.loads((folder / "cutoff-cells.json").read_text())
    actual = displayed_cells(snapshot, record)
    assert actual["Grand Total", "Grand Total", "Source Key", "count_all"] == 6
    assert actual["Grand Total", "Grand Total", "Review Amount", "sum"] == 748.22
    assert not any(x[0] == "FUTURE_INVOICE" or x[1] == "CUS-102" for x in actual)


def test_numeric_bad_aging_label_is_financial_error_not_reader_failure():
    snapshot = json.loads((ROOT.parent / "gold/close-01-baseline.json").read_text())
    table = next(t for s in snapshot["sheets"] for t in s["tables"] if t["name"] == "Invoice Close")
    column = table["values"][0].index("Aging Bucket")
    for row in table["values"][1:]:
        if row[column] == "91+":
            row[column] = 91
    cells = source_cells(snapshot, "aging")
    assert any(key[1] == 91 for key in cells)
    assert cells != expected_cells(instance("close-01"), "aging")


def test_invalid_aging_source_category_preserves_exception_report_credit():
    snapshot = json.loads((ROOT.parent / "gold/close-01-baseline.json").read_text())
    table = next(t for s in snapshot["sheets"] for t in s["tables"] if t["name"] == "Invoice Close")
    header = table["values"][0]
    row = next(row for row in table["values"][1:] if row[header.index("Positive Balance")] > 0)
    row[header.index("Aging Bucket")] = None
    result = saved_scores(instance("close-01"), snapshot, inspect_pivots(ROOT.parent / "gold/close-01.numbers"))
    assert result["aging"]["saved_score"] == 0
    assert result["aging"]["source_aggregation_error"]
    assert result["exceptions"]["saved_score"] == 1


def test_missing_native_probe_cannot_receive_full_refresh_credit():
    evidence = json.loads((ROOT.parent / "verification-02/gold01-fixed/close-evidence.json").read_text())
    del evidence["probes"]["allocation"]
    reports = pivot_components(instance("close-01"), evidence)
    assert all(report["refresh_score"] < 1 and report["probe_scores"]["allocation"] == 0
               for report in reports.values())
