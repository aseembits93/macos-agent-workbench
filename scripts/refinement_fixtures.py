"""Calibrate native GIMP release-02 fixtures; these are not agent attempts."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw

from macos_agent_workbench.campaign_release import specification
from macos_agent_workbench.graders.campaign_release import grade_release
from macos_agent_workbench.release_verifier import verify_release

ROOT = Path(__file__).resolve().parents[1]
VALID = ["gold", "renamed", "reorganized", "alternative_layout", "group_mask", "softened_mask", "softened_mask_1px"]
NEGATIVE = ["unmasked_proof", "disabled_mask", "destructive_cutout", "opaque_shadow", "clipped_shadow",
            "lost_light_label", "cream_halo", "wrong_banner_layout", "wrong_banner_promotion", "stale_cutout",
            "stale_export", "missing_banner", "opaque_cutout", "wrong_cutout", "wrong_offer", "wrong_variant",
            "hidden_legal", "flattened", "changed_logo", "padding_mark"]


def native(saved, kind, spec_path, log):
    script = ROOT / "scripts/campaign_mask_fixtures_native.py"
    batch = (f"import sys; sys.path.insert(0,{str(script.parent)!r}); "
             f"from campaign_mask_fixtures_native import main; main({str(spec_path)!r},{str(saved)!r},{kind!r})")
    with log.open("w") as stream:
        subprocess.run(["/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2", "-n", "-d", "-s",
                        "--batch-interpreter=python-fu-eval", "-b", batch, "--quit"],
                       stdout=stream, stderr=stream, check=True, timeout=240)
    if not (saved / "mutation.json").is_file():
        raise RuntimeError("Native fixture mutation did not complete; inspect its log")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=VALID + NEGATIVE, default=VALID + NEGATIVE)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    spec = specification("release-02")
    spec_path = args.output / "specification.json"
    spec_path.write_text(json.dumps(spec, indent=2))
    assets = ROOT / "assets/campaign-refinement"
    summary = {"kind": "trusted_native_fixtures_not_agent_attempts", "task": "campaign/release-02",
               "spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(), "cases": {}}
    for kind in args.cases:
        started = time.monotonic()
        directory = args.output / kind
        saved = directory / "saved"
        shutil.copytree(assets / "gold", saved)
        if kind == "stale_export":
            shutil.copy2(assets / "initial.png", saved / "winter-banner.png")
        elif kind == "missing_banner":
            (saved / "winter-banner.xcf").unlink()
        elif kind in {"opaque_cutout", "wrong_cutout", "padding_mark"}:
            file = saved / spec["cutout"]["file"]
            with Image.open(file) as source:
                image = source.convert("RGBA")
            if kind == "opaque_cutout":
                backing = Image.new("RGBA", image.size, "white")
                backing.alpha_composite(image)
                image = backing.convert("RGB")
            elif kind == "padding_mark":
                ImageDraw.Draw(image).rectangle((2, 2, 9, 9), fill=(255, 255, 255, 255))
            else:
                ImageDraw.Draw(image).rectangle((130, 200, 280, 310), fill="#b85e37")
            image.save(file)
        elif kind != "gold":
            native(saved, kind, spec_path, directory / "native-mutation.log")
        evidence = verify_release(saved, spec, assets, ROOT / "scripts/gimp_native.py", directory / "inspection")
        grade = grade_release(spec, evidence)
        (directory / "evidence.json").write_text(json.dumps(evidence, indent=2))
        (directory / "grade.json").write_text(grade.model_dump_json(indent=2))
        summary["cases"][kind] = {"seconds": time.monotonic() - started, "score": grade.score,
            "strict_success": grade.success, "failed_checks": {
                c.name: c.evidence for c in grade.criteria if c.score < 1}}
        (args.output / "summary.json").write_text(json.dumps(summary, indent=2))
        print(kind, grade.score, grade.success, flush=True)
        if grade.success != (kind in VALID):
            raise RuntimeError(f"Unexpected outcome: {kind}: {summary['cases'][kind]}")
    summary["status"] = "passed"
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
