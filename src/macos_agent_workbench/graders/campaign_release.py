"""Partial credit for independently verified campaign deliverables."""
from ..models import ArtifactGrade, Criterion

CHECKS = {
    "product": {"requested_product_visible", "other_product_hidden"},
    "layout": {"canvas", "clean_composite", "draft_removed", "centered_product", "badge_upper_right",
               "safe_margins", "component_spacing", "hierarchy", "legal_footer", "offer_inside_badge"},
    "export": {"matches_saved_project"},
}


def grade_release(spec: dict, evidence: dict) -> ArtifactGrade:
    criteria = []
    preservation = []
    for name, weight in spec["weights"].items():
        score = 0.0
        reasons = []
        try:
            if name.startswith("cutout_"):
                check = name.removeprefix("cutout_")
                score = float(evidence["cutout"][check])
                reasons = [] if score else [f"Cutout {check} check failed"]
            else:
                layout, group = name.split("_", 1)
                data = evidence["layouts"][layout]
                if data.get("error") or data.get("preservation"):
                    reasons = data.get("preservation") or [data["error"]]
                    preservation.extend(f"{layout}: {reason}" for reason in reasons)
                else:
                    checks = data["checks"][group]
                    expected = set(spec["layouts"][0]["texts"]) if group == "copy" else CHECKS[group]
                    definition = next(x for x in spec["layouts"] if x["id"] == layout)
                    if group == "product" and definition["product"] == spec.get("masked_product"):
                        expected = expected | {"mask_structure", "mask_background", "mask_detail", "mask_edges", "mask_shadow"}
                    if set(checks) != expected or not all(type(value) is bool for value in checks.values()):
                        raise ValueError("Incomplete criterion evidence")
                    score = sum(bool(value) for value in checks.values()) / len(checks)
                    reasons = [key for key, value in checks.items() if not value]
        except (KeyError, ValueError, TypeError, ZeroDivisionError):
            reasons = ["Missing or incomplete native evidence"]
        criteria.append(Criterion(name=name, weight=weight, score=score,
            evidence="All checks passed" if score == 1 else "; ".join(reasons)))
    # A broken project loses its own credit; other valid deliverables retain theirs.
    return ArtifactGrade(criteria=criteria, preservation=sorted(set(preservation)))
