import json
from pathlib import Path

import pytest

from macos_agent_workbench.graders.gimp import grade_gimp

ASSETS = Path(__file__).resolve().parents[1] / "assets/campaign"


def fixture():
    r = json.loads((ASSETS / "reference.json").read_text())
    e = json.loads((ASSETS / "gold-inspection.json").read_text())
    e.update(protected_regions_match=True, regions_match={"headline": True, "offer": True, "variant": True},
             draft_absent=True, badge_bbox=[872, 48, 1152, 228], badge_content_matches=True,
             export_matches=True, export_size=[1200, 1200])
    return r, e


def test_gold_and_names_are_not_an_oracle():
    r, e = fixture()
    for x in e["layers"]:
        x["name"] = "Renamed layer"
    assert grade_gimp(r, e).success


@pytest.mark.parametrize("field,weight", [("headline", .15), ("offer", .15), ("variant", .20)])
def test_partial_render_scores(field, weight):
    r, e = fixture()
    e["regions_match"][field] = False
    assert grade_gimp(r, e).score == 1 - weight


def test_hidden_or_occluded_text_does_not_pass():
    for kind in ["hidden", "occluded", "flattened"]:
        r, e = fixture()
        title = next(x for x in e["layers"] if x.get("text") == "WINTER WEEKEND")
        if kind == "hidden":
            title["effective_visible"] = False
        elif kind == "occluded":
            title["contribution_pixels"] = 0
        else:
            title.pop("text")
        assert grade_gimp(r, e).score == .85


def test_protected_art_change_invalidates_result():
    r, e = fixture()
    e["layers"] = [x for x in e["layers"] if x["pixels_sha256"] != r["protected"][0]["pixels_sha256"]]
    assert grade_gimp(r, e).score == 0


def test_mismatched_export_and_badge_tolerance():
    r, e = fixture()
    e["export_matches"] = False
    assert grade_gimp(r, e).score == .75
    e["export_matches"] = True
    e["badge_bbox"] = [870, 50, 1150, 230]
    assert grade_gimp(r, e).success
    e["badge_bbox"][1] = 51
    assert grade_gimp(r, e).score == .85


def test_corrupt():
    assert grade_gimp({}, {}).score == 0

