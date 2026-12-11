"""Native-format reader contract, using retained Numbers-created prototypes."""
import json
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("numbers_parser")

from macos_agent_workbench.numbers_pivots import PivotInspectionError, inspect_pivots


FIXTURES = (Path(__file__).resolve().parents[1] / "evidence/native/numbers-close"
            / "pivot-prototype")


def pivot(name):
    data = inspect_pivots(FIXTURES / name)
    return next(x for x in data["tables"] if x["native_pivot_flag"])


def test_native_identity_and_uuid_source_resolution():
    data = inspect_pivots(FIXTURES / "baseline-original.numbers")
    regular, report = data["tables"]
    assert regular["native_pivot_flag"] is False
    assert regular["has_pivot_owner"] is False
    assert report["native_pivot_flag"] and report["has_pivot_owner"]
    assert report["source"]["table_uuid"] == regular["table_uuid"]
    assert report["rows"][0]["source_column"]["headers"] == ["Customer"]
    assert report["columns"][0]["source_column"]["headers"] == ["Bucket"]
    assert report["values"][0]["source_column"]["headers"] == ["Balance"]
    assert report["values"][0]["aggregation"] == "sum"
    assert report["grand_totals"] == {"rows": True, "columns": True}


def test_saved_stale_cache_is_not_silently_refreshed():
    stale = pivot("stale-saved.numbers")
    fresh = pivot("refreshed-saved.numbers")
    # Cache order differs from displayed order; locate by labels, not UI offsets.
    for report, amount in [(stale, 100), (fresh, 175)]:
        matrix = report["cached_values"]
        column = matrix[0].index("Current")
        row = next(row for row in matrix if row[0] == "CUS-A")
        assert row[column] == amount
    assert stale["rows"] == fresh["rows"]
    assert stale["columns"] == fresh["columns"]
    assert stale["values"] == fresh["values"]


def test_native_count_all_and_sum_are_separate_measures():
    report = pivot("multi-saved.numbers")
    assert [(x["source_column"]["headers"], x["aggregation"])
            for x in report["values"]] == [(["Customer"], "count_all"), (["Balance"], "sum")]
    assert all(x["show_as_type"] == 0 for x in report["values"])


def test_native_whole_table_refresh_includes_new_row_and_category():
    report = pivot("sentinel-refreshed.numbers")
    matrix = report["cached_values"]
    assert any("NEW" in row for row in matrix)
    row = next(row for row in matrix if row[0] == "CUS-SENTINEL")
    assert 777 in row and 1 in row


def test_bad_container_fails_without_native_open(tmp_path):
    bad = tmp_path / "bad.numbers"
    bad.write_bytes(b"not a Numbers file")
    with pytest.raises(PivotInspectionError, match="Corrupt"):
        inspect_pivots(bad)


def test_native_selected_range_is_not_mistaken_for_whole_table():
    data = inspect_pivots(FIXTURES / "selected-range.numbers")
    reports = {t["sheet"]: t for t in data["tables"] if t["native_pivot_flag"]}
    assert reports["Table 1 Pivot"]["source"]["coverage"] == "whole_table"
    assert reports["Table 1 Pivot 1"]["source"]["coverage"] == "selected_range"


def test_native_filter_survives_refresh_and_applies_to_new_source_rows():
    before = pivot("filtered-saved.numbers")
    after = pivot("filtered-refreshed.numbers")
    def active_source_filters(report):
        return {k: v for k, v in report["filter_archives"].items()
                if k.startswith("pivot_source_cache.") and v.get("is_enabled")}
    filters = active_source_filters(before)
    assert len(filters) == 1
    assert next(iter(filters.values()))["filter_rules"][0]["predicate"]["predicate_type"] == 57
    assert active_source_filters(after) == filters
    for key in ["source", "rows", "columns", "values", "grand_totals"]:
        assert before[key] == after[key]
    row = next(r for r in after["cached_values"] if r[0] == "NEW-CUSTOMER")
    assert 777 in row


def test_ordinary_table_with_pivot_labels_and_values_has_no_native_identity():
    data = inspect_pivots(FIXTURES / "ordinary-lookalike.numbers")
    copied = [t for t in data["tables"] if t["sheet"] == "Ordinary Lookalike"
              and len(t["cached_values"]) == 7]
    assert len(copied) == 1
    assert any(1777 in row for row in copied[0]["cached_values"])
    assert not copied[0]["native_pivot_flag"]
    assert not copied[0]["has_pivot_owner"]


def test_native_package_and_zip_retain_identical_pivot_definitions_and_cache():
    folder = FIXTURES.parent / "gold"
    assert (inspect_pivots(folder / "close-01-package.numbers")["tables"]
            == inspect_pivots(folder / "close-01.numbers")["tables"])


def test_native_date_caches_survive_the_verifier_json_transport():
    data = inspect_pivots(FIXTURES.parent / "gold/close-01-package.numbers")
    transported = json.loads(json.dumps(data))
    assert transported == data
    invoices = next(t for t in transported["tables"] if t["name"] == "Invoices")
    assert datetime.fromisoformat(invoices["cached_values"][1][2]).date().isoformat() == "2026-10-01"
