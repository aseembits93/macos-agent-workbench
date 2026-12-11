from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageChops

from .graders.numbers import probes


def verify_numbers(path: Path, source: dict, script: Path, destination: Path) -> dict:
    """Read saved baseline, then mutate only disposable filesystem copies in Numbers."""
    if not path.exists():
        return {"error": "missing_workbook"}
    if path.is_file():
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if (len(entries) > 2000 or sum(x.file_size for x in entries) > 256 * 1024 * 1024
                        or "Index/Document.iwa" not in archive.namelist()):
                    return {"error": "invalid_workbook_container"}
        except zipfile.BadZipFile:
            return {"error": "corrupt_workbook"}
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hm-probes-") as tmp:
        configs = []
        for name, modified in probes(source):
            copy = Path(tmp) / f"{name}.numbers"
            if path.is_dir():
                shutil.copytree(path, copy)
            else:
                shutil.copy2(path, copy)
            configs.append({"name": name, "source": modified, "path": str(copy)})
        result = destination / "numbers-evidence.json"
        config = {"path": str(path.resolve()), "source": source, "probes": configs,
                  "destination": str(result.resolve())}
        config_path = Path(tmp) / "config.json"
        config_path.write_text(json.dumps(config))
        subprocess.run(["osascript", "-l", "JavaScript", str(script), "verify", str(config_path)],
                       check=True, capture_output=True, timeout=240)
        return json.loads(result.read_text())


def close_pixels(actual: Image.Image, expected: Image.Image, tolerance: int = 2) -> bool:
    if actual.size != expected.size:
        return False
    difference = ImageChops.difference(actual.convert("RGBA"), expected.convert("RGBA"))
    # Color-managed exports can differ by 1–2 levels. Larger changes may affect at
    # most 0.1% of pixels; a stale title, changed artwork, or shifted badge is larger.
    bad = sum(max(pixel) > tolerance for pixel in difference.getdata())
    return bad <= actual.width * actual.height * .001


def gimp_evidence(inspection: Path, submitted_png: Path, assets: Path) -> dict:
    data = json.loads((inspection / "inspection.json").read_text())
    reference = json.loads((assets / "reference.json").read_text())
    rendered = Image.open(inspection / "render.png").convert("RGBA")
    gold = Image.open(assets / "gold.png").convert("RGBA")
    if rendered.size != (1200, 1200):
        return data
    layers = data["layers"]
    badge = [x for x in layers if x["pixels_sha256"] == reference["badge_hash"]
             and x["effective_visible"] and x.get("contribution_pixels", 0) > 100]
    bbox = None
    offer_matches = False
    badge_matches = False
    if len(badge) == 1:
        x, y = badge[0]["offset"]
        width, height = badge[0]["size"]
        bbox = [x, y, x + width, y + height]
        if width == 280 and height == 180 and x >= 0 and y >= 0 and x + width <= 1200 and y + height <= 1200:
            # Text offsets are relative to the actual badge, regardless of group organization.
            for layer in layers:
                if layer.get("text") is not None and x <= layer["offset"][0] < x + width and y <= layer["offset"][1] < y + height:
                    layer["relative_offset"] = [layer["offset"][0] - x, layer["offset"][1] - y]
            offer_matches = close_pixels(rendered.crop((x+20, y+25, x+260, y+110)),
                                         gold.crop((892, 73, 1132, 158)))
            # Artwork of the badge outside the editable offer field must remain intact.
            badge_matches = close_pixels(rendered.crop((x, y+120, x+width, y+height)),
                                         gold.crop((872, 168, 1152, 228)))
    mask = Image.new("L", (1200, 1200), 255)
    from PIL import ImageDraw
    draw = ImageDraw.Draw(mask)
    # Only task-editable regions are excluded from protected artwork checks.
    for rectangle in [(75, 320, 1120, 430), (410, 550, 790, 1020), (0, 760, 1199, 910),
                      (790, 100, 1070, 280), (872, 48, 1152, 228)]:
        draw.rectangle(rectangle, fill=0)
    if bbox:
        draw.rectangle(bbox, fill=0)
    data["protected_regions_match"] = close_pixels(
        Image.composite(rendered, gold, mask), gold)
    data["regions_match"] = {
        "headline": close_pixels(rendered.crop((75, 320, 1120, 430)), gold.crop((75, 320, 1120, 430))),
        "offer": offer_matches,
        "variant": close_pixels(rendered.crop((410, 550, 790, 1020)), gold.crop((410, 550, 790, 1020)))
    }
    data["draft_absent"] = not any(x["pixels_sha256"] == reference["draft_hash"] and x["effective_visible"] for x in layers) and all(
        close_pixels(rendered.crop(box), gold.crop(box)) for box in [(0, 760, 410, 910), (790, 760, 1200, 910)])
    data["badge_bbox"], data["badge_content_matches"] = bbox, badge_matches
    data["export_size"], data["export_matches"] = None, False
    try:
        with Image.open(submitted_png) as submitted:
            if submitted.format == "PNG":
                data["export_size"] = list(submitted.size)
                data["export_matches"] = close_pixels(submitted, rendered)
    except (OSError, ValueError):
        pass
    return data


def verify_gimp(xcf: Path, png: Path, assets: Path, script: Path, destination: Path,
                gimp: str = "/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2") -> dict:
    if not xcf.is_file():
        return {"error": "missing_project"}
    with xcf.open("rb") as stream:
        if stream.read(9) != b"gimp xcf ":
            return {"error": "corrupt_project"}
    destination.mkdir(parents=True, exist_ok=True)
    batch = (f"exec(compile(open({str(script)!r}).read(), {str(script)!r}, 'exec')); "
             f"main('inspect', {str(xcf.resolve())!r}, {str(destination.resolve())!r})")
    subprocess.run([gimp, "-n", "-d", "-s", "--batch-interpreter=python-fu-eval", "-b", batch, "--quit"],
                   check=True, capture_output=True, timeout=180)
    return gimp_evidence(destination, png, assets)

