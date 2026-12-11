"""Frozen reward outcomes from actual native Numbers submissions and probes."""
import json
from pathlib import Path

import pytest

from macos_agent_workbench.graders.receivables_close import WEIGHTS, grade_close
from macos_agent_workbench.receivables_close import instance

ROOT = Path(__file__).resolve().parents[1]
CALIBRATION = ROOT / "evidence/native/numbers-close/calibration-final/calibration.json"
CASES = ["gold01", "gold02", "gold03", "alternative_formulas", "constants", "constant_formulas",
         "zero_outputs", "duplicate_imports", "cutoff_exclusive", "credits_as_cash", "aging_boundaries",
         "source_tamper", "missing_report", "ordinary_lookalikes", "stale_saved", "start01", "start02", "start03"]


@pytest.mark.parametrize("name", CASES)
def test_retained_native_outcome(name):
    case = json.loads(CALIBRATION.read_text())["cases"][name]
    folder = ROOT / case["native_folder"] / "verification"
    path = folder / "close-evidence.json"
    evidence = (json.loads(path.read_text()) if path.exists() else
                {"baseline": json.loads((folder / "baseline-cells.json").read_text())})
    grade = grade_close(instance(case["instance"]), evidence)
    assert grade.score == case["artifact_score"]
    assert grade.success == case["strict_success"]
    assert grade.success == (name in {"gold01", "gold02", "gold03", "alternative_formulas"})
    scores = {criterion.name: criterion.score for criterion in grade.criteria}
    if name in {"constants", "constant_formulas"}:
        assert scores["formula_reuse"] == 0 and grade.score == .75
        assert scores["aging_pivot_definition"] == scores["aging_pivot_refresh"] == 1
    if name == "ordinary_lookalikes":
        assert scores["formula_reuse"] == 1 and grade.score == .75
        assert all(value == 0 for key, value in scores.items() if "_pivot_" in key)
    if name == "aging_boundaries":
        assert scores["aging"] < 1 and scores["aging_pivot_definition"] == scores["aging_pivot_saved"] == 1
    if name == "stale_saved":
        assert scores["formula_reuse"] == scores["aging_pivot_refresh"] == 1
        assert scores["aging_pivot_saved"] < 1
    if name == "source_tamper":
        assert not grade.valid and grade.score == 0


def test_missing_workbook_and_error_evidence_do_not_raise_or_award_credit():
    assert sum(WEIGHTS.values()) == pytest.approx(1)
    for evidence in [{}, {"error": "missing_workbook"}, {"error": "unreadable_artifact"}]:
        grade = grade_close(instance("close-01"), evidence)
        assert not grade.valid and grade.score == 0 and not grade.success
