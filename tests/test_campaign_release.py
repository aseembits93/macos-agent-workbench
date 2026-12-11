"""Contracts exercised with retained native GIMP documents, including valid alternatives."""
import copy
import json
from pathlib import Path

import pytest

from macos_agent_workbench.campaign_release import instruction, specification
from macos_agent_workbench.graders.campaign_release import grade_release
from macos_agent_workbench.tasks import get_task, manifest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evidence/native/campaign-release/fixtures-v4"


def evidence(name):
    return json.loads((FIXTURES / name / "evidence.json").read_text())


@pytest.mark.parametrize("name", ["gold", "renamed", "reorganized", "alternative_layout"])
def test_accepts_native_valid_alternatives(name):
    assert grade_release(specification(), evidence(name)).success


@pytest.mark.parametrize("name", ["wrong_offer", "wrong_coupon", "wrong_variant", "hidden_legal",
    "misaligned_badge", "wrong_canvas", "draft_left", "occluded_copy", "faint_overlay", "extra_text", "flattened", "changed_logo",
    "stale_export", "missing_project", "missing_exports", "opaque_cutout", "wrong_cutout",
    "bad_padding", "untouched", "empty"])
def test_rejects_native_incorrect_releases(name):
    grade = grade_release(specification(), evidence(name))
    assert not grade.success
    assert 0 <= grade.score < 1


def test_deliverables_retain_independent_credit():
    spec = specification()
    assert grade_release(spec, evidence("missing_project")).score == .6
    assert grade_release(spec, evidence("missing_exports")).score == .8
    assert grade_release(spec, evidence("stale_export")).score == .9
    assert grade_release(spec, evidence("empty")).score == 0


def test_missing_evidence_cannot_inflate_score():
    spec = specification()
    broken = copy.deepcopy(evidence("gold"))
    broken["layouts"]["square"]["checks"]["copy"] = {"headline": True}
    assert grade_release(spec, broken).score == .88
    broken["layouts"]["story"]["checks"]["export"]["matches_saved_project"] = "false"
    assert grade_release(spec, broken).score == .78


def test_task_version_and_historical_instance():
    task = get_task("campaign", "release-01")
    assert len(task.deliverables) == len(set(task.deliverables)) == 5
    assert task.source == specification()
    assert sum(task.source["weights"].values()) == pytest.approx(1)
    assert [row["instance_id"] for row in manifest() if row["task_id"] == "campaign"] == ["release-02"]
    assert get_task("campaign", "winter-01").deliverables == ("winter-release.xcf", "winter-release.png")


def test_work_order_reflects_edited_constraints():
    spec = specification()
    spec["layout_rules"]["safe_margin"] = 64
    spec["font_ranges"]["headline"] = [60, 80]
    spec["layouts"][0]["texts"]["headline"]["text"] = "SPRING RELEASE"
    prompt = instruction(spec)
    assert "at least 64 pixels inside" in prompt
    assert "60–80 px" in prompt
    assert "SPRING RELEASE" in prompt
