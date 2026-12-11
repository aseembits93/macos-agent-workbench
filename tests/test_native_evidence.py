"""Regression checks against actual retained native extraction, not simulated rollouts."""
import json
from pathlib import Path

from macos_agent_workbench.graders.gimp import grade_gimp
from macos_agent_workbench.graders.numbers import grade_numbers
from macos_agent_workbench.tasks import numbers_instance

ROOT = Path(__file__).resolve().parents[1]


def test_saved_native_numbers_gold():
    e = json.loads((ROOT / "evidence/native/numbers-gold/numbers-evidence.json").read_text())
    assert grade_numbers(numbers_instance("ar-01"), e).success


def test_saved_native_gimp_gold():
    r = json.loads((ROOT / "assets/campaign/reference.json").read_text())
    e = json.loads((ROOT / "evidence/native/campaign-gold/evidence.json").read_text())
    assert grade_gimp(r, e).success


def test_saved_native_hardcoded_and_source_modified():
    source = numbers_instance("ar-01")
    path = ROOT / "evidence/native/numbers-fixtures"
    for kind, expected in [("hardcoded", .85), ("source_modified", 0.0)]:
        e = json.loads((path / kind / "numbers-evidence.json").read_text())
        assert grade_numbers(source, e).score == expected


def test_saved_native_export_mismatch():
    r = json.loads((ROOT / "assets/campaign/reference.json").read_text())
    e = json.loads((ROOT / "evidence/native/campaign-fixtures/mismatched_export/evidence.json").read_text())
    assert grade_gimp(r, e).score == .75
