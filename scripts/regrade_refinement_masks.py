"""Recheck calibrated mask metrics against retained native GIMP isolated renders.

Only mask predicates changed. Preserve the original evidence and recompute those
predicates from the original native images, without regenerating or repairing art.
"""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image

from macos_agent_workbench.campaign_release import specification
from macos_agent_workbench.graders.campaign_release import grade_release
from macos_agent_workbench.release_verifier import clear_padding, mask_evidence
from refinement_fixtures import VALID


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    assets = Path("assets/campaign-refinement")
    reference = json.loads((assets / "reference.json").read_text())
    spec = specification("release-02")
    summary = {"kind": "regrade_of_retained_native_mask_images_not_agent_attempts", "cases": {},
               "reason": "Opaque detail excludes the permitted antialias boundary; alpha tails <=4/255 are negligible.",
               "specification": spec, "native_sources": list(map(str, args.fixtures))}
    for folder in args.fixtures:
        for directory in sorted(folder.iterdir()):
            if not (directory / "evidence.json").is_file():
                continue
            name = directory.name
            evidence = json.loads((directory / "evidence.json").read_text())
            hashes = {}
            path = directory / "inspection/banner/masked-product.png"
            banner = evidence.get("layouts", {}).get("banner", {})
            if path.exists() and banner.get("checks"):
                with Image.open(path) as native:
                    banner["checks"]["product"].update(mask_evidence(native, assets, reference, spec))
                hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            path = directory / "saved" / spec["cutout"]["file"]
            if path.exists():
                with Image.open(path) as cutout:
                    evidence["cutout"]["transparency"] = (cutout.format == "PNG"
                        and ("A" in cutout.getbands() or "transparency" in cutout.info)
                        and clear_padding(cutout, spec)
                        and all(mask_evidence(cutout, assets, reference, spec).values()))
                hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            grade = grade_release(spec, evidence)
            target = args.output / name
            target.mkdir()
            (target / "evidence.json").write_text(json.dumps(evidence, indent=2))
            (target / "grade.json").write_text(grade.model_dump_json(indent=2))
            summary["cases"][name] = {"artifact_score": grade.score, "strict_success": grade.success,
                                      "native_image_sha256": hashes, "source": str(directory)}
            assert grade.success == (name in VALID), (name, grade)
    summary["status"] = "passed"
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({"status": "passed", "cases": len(summary["cases"])}))


if __name__ == "__main__":
    main()
