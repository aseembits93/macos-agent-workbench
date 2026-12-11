"""Exercise real XCF/PNG failure cases and genuinely different accepted layouts."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from build_campaign_release import native
from macos_agent_workbench.campaign_release import specification
from macos_agent_workbench.graders.campaign_release import grade_release
from macos_agent_workbench.release_verifier import verify_release

ROOT = Path(__file__).resolve().parents[1]
CASES = ["gold", "renamed", "reorganized", "alternative_layout", "wrong_offer", "wrong_coupon",
         "wrong_variant", "hidden_legal", "misaligned_badge", "wrong_canvas", "draft_left",
         "occluded_copy", "faint_overlay", "extra_text", "flattened", "changed_logo", "stale_export", "missing_project",
         "missing_exports", "opaque_cutout", "wrong_cutout", "bad_padding", "untouched", "empty"]
NATIVE = {"renamed", "reorganized", "alternative_layout", "wrong_offer", "wrong_coupon",
          "wrong_variant", "hidden_legal", "misaligned_badge", "wrong_canvas", "draft_left",
          "occluded_copy", "faint_overlay", "extra_text", "flattened", "changed_logo"}


def run(output, cases):
    spec = specification()
    assets = ROOT / "assets/campaign-release"
    summary = {"task": "campaign/release-01", "kind": "trusted_native_fixtures_not_agent_rollouts",
               "spec_sha256": hashlib.sha256((assets / "specification.json").read_bytes()).hexdigest(),
               "source_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in
                   ["scripts/gimp_native.py", "scripts/campaign_release_native.py", "scripts/release_fixtures.py",
                    "src/macos_agent_workbench/release_verifier.py", "src/macos_agent_workbench/graders/campaign_release.py"]}, "cases": {}}
    output.mkdir(parents=True, exist_ok=True)
    if (output / "summary.json").exists():
        previous = json.loads((output / "summary.json").read_text())
        if previous["spec_sha256"] != summary["spec_sha256"]:
            raise ValueError("Use a new evidence directory for a changed specification")
        summary["cases"].update(previous["cases"])
    for kind in cases:
        directory = output / kind
        if directory.exists():
            raise FileExistsError(f"Preserve prior results; use a fresh directory: {directory}")
        saved = directory / "saved"
        shutil.copytree(assets / "gold", saved)
        if kind in NATIVE:
            native("fixture", saved, kind)
        elif kind == "stale_export":
            shutil.copy2(assets / "initial.png", saved / "winter-square.png")
        elif kind == "missing_project":
            (saved / "winter-story.xcf").unlink()
        elif kind == "missing_exports":
            for layout in spec["layouts"]:
                (saved / layout["export"]).unlink()
        elif kind in {"opaque_cutout", "wrong_cutout", "bad_padding"}:
            path = saved / spec["cutout"]["file"]
            with Image.open(path) as source:
                image = source.convert("RGBA")
            if kind == "opaque_cutout":
                backing = Image.new("RGBA", image.size, "white")
                backing.alpha_composite(image)
                image = backing.convert("RGB")
            elif kind == "wrong_cutout":
                ImageDraw.Draw(image).rectangle((130, 200, 280, 310), fill="#b85e37")
            else:
                shifted = Image.new("RGBA", image.size)
                shifted.alpha_composite(image, (25, 0))
                image = shifted
            image.save(path)
        elif kind == "untouched":
            for layout in spec["layouts"]:
                shutil.copy2(assets / spec["input"], saved / layout["project"])
                shutil.copy2(assets / "initial.png", saved / layout["export"])
            (saved / spec["cutout"]["file"]).unlink()
        elif kind == "empty":
            for path in saved.iterdir():
                path.unlink()
        evidence = verify_release(saved, spec, assets, ROOT / "scripts/gimp_native.py", directory / "inspection")
        grade = grade_release(spec, evidence)
        (directory / "evidence.json").write_text(json.dumps(evidence, indent=2))
        (directory / "result.json").write_text(grade.model_dump_json(indent=2))
        summary["cases"][kind] = {"score": grade.score, "strict_success": grade.success,
            "failed_checks": {criterion.name: criterion.evidence for criterion in grade.criteria if criterion.score < 1}}
        (output / "summary.json").write_text(json.dumps(summary, indent=2))
        print(f"{kind}: score={grade.score}, success={grade.success}", flush=True)
        expected_success = kind in {"gold", "renamed", "reorganized", "alternative_layout"}
        if grade.success != expected_success:
            raise RuntimeError(f"Unexpected native grading outcome: {kind}: {grade.model_dump_json()}")
    summary["status"] = "passed"
    (output / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/native/campaign-release/fixtures")
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    args = parser.parse_args()
    run(args.output, args.cases)
