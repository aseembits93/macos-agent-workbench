from __future__ import annotations

from ..models import ArtifactGrade, Criterion

WEIGHTS = {"headline": .15, "offer": .15, "variant": .20, "draft": .10, "badge": .15, "export": .25}


def grade_gimp(reference: dict, evidence: dict) -> ArtifactGrade:
    """Evidence is emitted by the clean verifier, including counterfactual renders.

    Raster hashes identify protected content, independently of names or grouping.
    Contribution measures and target-region comparisons reject hidden/occluded decoys.
    """
    try:
        layers = evidence["layers"]
        if evidence["canvas"] != [1200, 1200]:
            return zero("Canvas dimensions changed")
        protected = reference["protected"]
        for asset in protected:
            matches = [x for x in layers if x["pixels_sha256"] == asset["pixels_sha256"]
                       and x["offset"] == asset["offset"] and x["size"] == asset["size"]]
            if len(matches) != 1:
                return zero("Protected artwork missing, duplicated, or changed")
            if asset["required_visible"] and not matches[0]["effective_visible"]:
                return zero("Protected artwork is hidden")
        if not evidence["protected_regions_match"]:
            return zero("Protected visible artwork was obscured or altered")
        scores = {}
        for field, text in [("headline", "WINTER WEEKEND"), ("offer", "20% OFF")]:
            spec = reference[field]
            matches = [x for x in layers if x.get("text") == text and x["effective_visible"]
                       and x.get("contribution_pixels", 0) >= 100
                       and x.get("font") == spec["font"]
                       and abs(x.get("font_size", 0) - spec["font_size"]) <= .01
                       and x.get("color") == spec["color"]
                       and x.get("relative_offset", x["offset"]) == spec["offset"]]
            scores[field] = float(len(matches) == 1 and evidence["regions_match"][field])
        scores["variant"] = float(evidence["regions_match"]["variant"] and any(
            x["pixels_sha256"] == reference["midnight_hash"] and x["effective_visible"]
            and x.get("contribution_pixels", 0) > 100 for x in layers) and not any(
            x["pixels_sha256"] == reference["sunrise_hash"] and x["effective_visible"] for x in layers))
        scores["draft"] = float(evidence["draft_absent"])
        box = evidence.get("badge_bbox")
        scores["badge"] = float(box is not None and abs(box[1] - 48) <= 2
                                and abs(1200 - box[2] - 48) <= 2
                                and evidence["badge_content_matches"])
        scores["export"] = float(evidence["export_matches"] and evidence["export_size"] == [1200, 1200])
        return ArtifactGrade(criteria=[Criterion(name=k, weight=w, score=scores[k],
            evidence=f"Independent content/render check: {'pass' if scores[k] else 'fail'}")
            for k, w in WEIGHTS.items()])
    except (KeyError, ValueError, TypeError):
        return zero("Missing, corrupt, or incomplete verifier evidence")


def zero(reason: str) -> ArtifactGrade:
    return ArtifactGrade(valid=False, preservation=[reason], criteria=[
        Criterion(name=k, weight=w, score=0.0, evidence=reason) for k, w in WEIGHTS.items()])
