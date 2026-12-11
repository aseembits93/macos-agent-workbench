"""Retained native-mask calibration, including equivalent valid constructions."""
import json
from pathlib import Path

import pytest

from macos_agent_workbench.campaign_release import specification
from macos_agent_workbench.graders.campaign_release import grade_release
from macos_agent_workbench.tasks import get_task, manifest

ROOT = Path(__file__).resolve().parents[1] / "evidence/native/campaign-refinement"


@pytest.mark.parametrize("name", ["gold", "renamed", "reorganized", "alternative_layout",
                                  "group_mask", "softened_mask", "softened_mask_1px"])
def test_native_valid_masks_and_compositions(name):
    evidence = json.loads((ROOT / "calibration-final-02" / name / "evidence.json").read_text())
    grade = grade_release(specification("release-02"), evidence)
    assert grade.success and grade.score == 1
    if name == "softened_mask":
        mutation = json.loads((ROOT / "fixtures-01" / name / "saved/mutation.json").read_text())
        assert mutation["mask_before"] != mutation["mask_after"]
        assert mutation["source_before"] == mutation["source_after"]


@pytest.mark.parametrize("name", ["unmasked_proof", "disabled_mask", "destructive_cutout",
    "opaque_shadow", "clipped_shadow", "lost_light_label", "cream_halo", "wrong_banner_layout",
    "wrong_banner_promotion", "stale_cutout", "stale_export", "missing_banner", "opaque_cutout",
    "wrong_cutout", "wrong_offer", "wrong_variant", "hidden_legal", "flattened", "changed_logo", "padding_mark"])
def test_native_failure_modes_remain_distinct(name):
    evidence = json.loads((ROOT / "calibration-final-02" / name / "evidence.json").read_text())
    grade = grade_release(specification("release-02"), evidence)
    assert not grade.success and 0 <= grade.score < 1
    failed = {x.name for x in grade.criteria if x.score < 1}
    if name == "stale_cutout":
        assert failed == {"cutout_matches_project"}
    if name == "stale_export":
        assert failed == {"banner_export"}
    if name == "padding_mark":
        assert failed == {"cutout_transparency"}
    if name == "wrong_banner_promotion":
        assert "banner_copy" in failed
        assert not any(x.startswith(("square_", "story_")) for x in failed)


def test_current_tasks_and_historical_versions_are_addressable():
    task = get_task("campaign", "release-02")
    assert len(task.deliverables) == len(set(task.deliverables)) == 7
    assert task.source == specification("release-02")
    assert sum(task.source["weights"].values()) == pytest.approx(1)
    assert [row["instance_id"] for row in manifest()] == ["close-01", "close-02", "close-03", "release-02"]
    assert len(get_task("campaign", "release-01").deliverables) == 5
    assert get_task("receivables", "ar-06").deliverables == ("receivables-close.numbers",)
