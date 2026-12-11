"""Native metadata plus compositing and geometric constraints; no single required layout."""
from __future__ import annotations

import json
import subprocess
from itertools import combinations
from pathlib import Path

from PIL import Image, ImageFilter

from .native_verifier import close_pixels


def box(layer):
    x, y = layer["offset"]
    w, h = layer["size"]
    return (x, y, x + w, y + h)


def visible(layer):
    return (layer["effective_visible"] and layer.get("effective_opacity", 0) >= 99.99
            and layer.get("ink_pixels", 0) > 0
            and layer["contribution_pixels"] >= layer["ink_pixels"] * .97)


def separated(a, b, gap):
    return a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1]


def rgba(inspection, layer):
    return Image.frombytes("RGBA", tuple(layer["size"]),
                           (inspection / f"{layer['pixels_sha256']}.rgba").read_bytes())


def mask_evidence(actual, assets, reference, spec):
    checks = dict.fromkeys(("mask_background", "mask_detail", "mask_edges", "mask_shadow"), False)
    if actual.size != tuple(reference["mask_canvas"]):
        return checks
    alpha = actual.convert("RGBA").getchannel("A")
    expected = Image.frombytes("L", tuple(reference["mask_canvas"]),
                               (assets / reference["mask_reference"]).read_bytes())
    limits = spec["mask_requirements"]
    outer = expected.point(lambda x: 255 if x > 2 else 0).filter(
        ImageFilter.MaxFilter(limits["edge_allowance"] * 2 + 1))
    # The work order permits antialiasing at the boundary. Judge opaque product
    # detail in the interior, not on the same boundary pixels allowed to soften.
    interior = expected.point(lambda x: 255 if x >= 250 else 0).filter(
        ImageFilter.MinFilter(limits["edge_allowance"] * 2 + 1))
    a, e, expanded = list(alpha.getdata()), list(expected.getdata()), list(outer.getdata())
    background = [x for x, occupied in zip(a, expanded) if not occupied]
    opaque = [x for x, core in zip(a, interior.getdata()) if core]
    shadow = [abs(x - want) for x, want in zip(a, e) if 2 < want < 200]
    intersection = sum(x > 16 and want > 16 for x, want in zip(a, e))
    union = sum(x > 16 or want > 16 for x, want in zip(a, e))
    checks.update(
        mask_background=bool(background) and sum(x > limits["background_max_alpha"] for x in background) / len(background)
                         <= limits["background_max_bad_fraction"],
        mask_detail=bool(opaque) and sum(x >= 250 for x in opaque) / len(opaque)
                    >= limits["opaque_min_coverage"],
        mask_edges=bool(union) and intersection / union >= limits["silhouette_min_iou"],
        mask_shadow=bool(shadow) and sum(shadow) / len(shadow) <= limits["shadow_max_mean_alpha_error"],
    )
    return checks


def layout_evidence(spec, layout, reference, inspection, png, assets=None):
    data = json.loads((inspection / "inspection.json").read_text())
    layers = data["layers"]
    rendered = Image.open(inspection / "render.png").convert("RGBA")
    protected = {}
    failures = []
    for name, asset in reference["protected"].items():
        matches = [layer for layer in layers if layer["pixels_sha256"] == asset["pixels_sha256"]
                   and layer["size"] == asset["size"]]
        if len(matches) != 1:
            failures.append(f"Original {name} artwork missing, duplicated, resized or changed")
        else:
            protected[name] = matches[0]
            if ((matches[0].get("has_mask") and name != spec.get("masked_product"))
                    or matches[0].get("filters", 0)):
                failures.append(f"Original {name} has an added mask or filter")
    if failures:
        return {"preservation": failures, "checks": {}}
    for name in ("Background", "Logo", "Badge"):
        if not protected[name]["effective_visible"] or protected[name].get("effective_opacity", 0) < 99.99:
            failures.append(f"Original {name} must remain fully visible")
    if protected["Background"]["offset"] != [0, 0]:
        failures.append("Original background moved")
    if not visible(protected["Logo"]):
        failures.append("Original logo clipped or obscured")
    for name in ("Logo", "Badge"):
        if protected[name]["contribution_strength"] < reference["layouts"][layout["id"]]["strength"][name] * .97:
            failures.append(f"Original {name} appearance obscured")
    if failures:
        return {"preservation": failures, "checks": {}}
    fields, copy = {}, {}
    for field, target in layout["texts"].items():
        lo, hi = spec["font_ranges"][field]
        # GIMP reports linear-light color components, not encoded sRGB bytes.
        color = reference["layouts"][layout["id"]]["texts"][field]["color"]
        def styled(layer):
            return ("text" in layer and layer["font"] == target["font"]
                    and lo <= layer["font_size"] <= hi
                    and len(layer["color"]) == 4
                    and all(abs(a - b) < .00001 for a, b in zip(color, layer["color"])))
        found = [layer for layer in layers if layer.get("text") == target["text"] and layer["effective_visible"]]
        if not found:
            # Incorrect copy still has measurable layout. Typography identifies
            # the role without trusting layer names or conflating two criteria.
            found = [layer for layer in layers if styled(layer)]
        if len(found) != 1:
            copy[field] = False
            continue
        layer = fields[field] = found[0]
        gold = reference["layouts"][layout["id"]]["texts"][field]
        contrast = layer["contribution_strength"] / max(1, layer["ink_pixels"])
        minimum_contrast = gold["contribution_strength"] / max(1, gold["ink_pixels"]) * .90
        copy[field] = layer["text"] == target["text"] and visible(layer) and styled(layer) and contrast >= minimum_contrast
    product = protected[layout["product"]]
    others = [protected[name] for name in spec.get("products", ["Midnight", "Sunrise"])
              if name != layout["product"]]
    product_checks = {"requested_product_visible": (product["effective_visible"]
                      and product["effective_opacity"] >= 99.99
                      and product["contribution_strength"] >= reference["layouts"][layout["id"]]["strength"][layout["product"]] * .97
                      and product["contribution_pixels"] >= reference["layouts"][layout["id"]]["product_contribution"] * .97),
                      "other_product_hidden": all(not x["effective_visible"] for x in others)}
    if layout["product"] == spec.get("masked_product"):
        product_checks["mask_structure"] = product.get("effective_mask_count", 0) > 0
        try:
            with Image.open(inspection / "masked-product.png") as masked:
                product_checks.update(mask_evidence(masked, assets, reference, spec))
        except (OSError, ValueError):
            product_checks.update(dict.fromkeys(
                ("mask_background", "mask_detail", "mask_edges", "mask_shadow"), False))
    rules = spec["layout_rules"]
    w, h = layout["canvas"]
    margin, gap = rules["safe_margin"], rules["component_gap"]
    p, badge, logo = box(product), box(protected["Badge"]), box(protected["Logo"])
    # GIMP renders the same composition with unapproved raster overlays hidden.
    # Native compositing preserves its color-space/alpha behavior exactly.
    reconstruction = Image.open(inspection / "clean.png").convert("RGBA")
    geometry = {"canvas": data["canvas"] == layout["canvas"],
        "clean_composite": (close_pixels(rendered, reconstruction) and not any(
            "text" in layer and layer["effective_visible"] and layer["contribution_pixels"] > 0
            and layer not in fields.values() for layer in layers)),
        "draft_removed": not any(layer["pixels_sha256"] == reference["draft_hash"] and layer["effective_visible"] for layer in layers),
        "centered_product": abs((p[0] + p[2]) / 2 - w / 2) <= rules["center_tolerance"],
        "badge_upper_right": badge[0] >= w / 2 and badge[3] + gap <= p[1],
        "safe_margins": False, "component_spacing": False, "hierarchy": False,
        "legal_footer": False, "offer_inside_badge": False}
    horizontal = layout.get("composition") == "horizontal"
    if horizontal:
        geometry["centered_product"] = abs((p[1] + p[3]) / 2 - h / 2) <= rules["center_tolerance"]
        geometry["badge_upper_right"] = badge[0] >= w / 2 and badge[3] <= h / 2 and badge[2] + gap <= p[0]
    if len(fields) == 4:
        headline, coupon, legal, offer = [box(fields[name]) for name in ("headline", "coupon", "legal", "offer")]
        components = [logo, badge, p, headline, coupon, legal]
        geometry.update({
            "safe_margins": all(x >= margin and y >= margin and right <= w - margin and bottom <= h - margin
                                for x, y, right, bottom in components),
            "component_spacing": all(separated(a, b, gap) for a, b in combinations(components, 2)),
            "hierarchy": (logo[3] + gap <= headline[1] and headline[3] + gap <= p[1]
                          and p[3] + gap <= coupon[1] and coupon[3] + gap <= legal[1]),
            "legal_footer": legal[1] >= h - rules["footer_band"],
            "offer_inside_badge": (offer[0] >= badge[0] + rules["offer_padding"]
                and offer[1] >= badge[1] + rules["offer_padding"]
                and offer[2] <= badge[2] - rules["offer_padding"]
                and offer[3] <= badge[1] + rules["offer_bottom"])})
        if horizontal:
            geometry["hierarchy"] = (logo[3] + gap <= headline[1] and headline[3] + gap <= coupon[1]
                and coupon[3] + gap <= legal[1]
                and max(x[2] for x in [logo, headline, coupon, legal]) + gap <= badge[0]
                and badge[2] + gap <= p[0])
    export = False
    try:
        with Image.open(png) as submitted:
            export = submitted.format == "PNG" and list(submitted.size) == layout["canvas"] and close_pixels(submitted, rendered)
    except (OSError, ValueError):
        pass
    return {"preservation": [], "checks": {"copy": copy, "product": product_checks,
            "layout": geometry, "export": {"matches_saved_project": export}}}


def clear_padding(image, spec):
    alpha = image.convert("RGBA").getchannel("A")
    x, y = spec["cutout"]["offset"]
    w, h = image.size
    return all(alpha.crop(bounds).getextrema() == (0, 0) for bounds in
               [(0, 0, w, y), (0, h-y, w, h), (0, 0, x, h), (w-x, 0, w, h)])


def cutout_evidence(path, expected_path, spec):
    result = {"content": False, "transparency": False}
    try:
        with Image.open(path) as submitted, Image.open(expected_path) as expected:
            if submitted.format != "PNG" or list(submitted.size) != spec["cutout"]["canvas"]:
                return result
            actual = submitted.convert("RGBA")
            expected = expected.convert("RGBA")
            # Color/content credit considers opaque product pixels; alpha has its own credit.
            opaque = expected.getchannel("A").point(lambda value: 255 if value >= 250 else 0)
            colors = Image.composite(actual.convert("RGB"), expected.convert("RGB"), opaque)
            result["content"] = close_pixels(colors, expected.convert("RGB"))
            alpha = actual.getchannel("A")
            result["transparency"] = (("A" in submitted.getbands() or "transparency" in submitted.info) and clear_padding(actual, spec)
                and close_pixels(alpha, expected.getchannel("A")))
    except (OSError, ValueError):
        pass
    return result


def verify_release(saved: Path, spec: dict, assets: Path, native: Path, work: Path) -> dict:
    if json.loads((assets / "specification.json").read_text()) != spec:
        raise RuntimeError("Verifier task assets do not match the selected task specification")
    reference = json.loads((assets / "reference.json").read_text())
    evidence = {"schema_version": 1, "layouts": {}}
    for layout in spec["layouts"]:
        xcf = saved / layout["project"]
        if not xcf.is_file() or xcf.read_bytes()[:9] != b"gimp xcf ":
            evidence["layouts"][layout["id"]] = {"error": "Missing or corrupt editable project"}
            continue
        inspection = work / layout["id"]
        inspection.mkdir(parents=True, exist_ok=True)
        batch = (f"exec(compile(open({str(native)!r}).read(), {str(native)!r}, 'exec')); "
                 f"main('inspect_release', {str(xcf)!r}, {str(inspection)!r}, {str(assets / 'reference.json')!r})")
        command = ["/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2", "-n", "-d", "-s",
                   "--batch-interpreter=python-fu-eval", "-b", batch, "--quit"]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=180)
            evidence["layouts"][layout["id"]] = layout_evidence(spec, layout, reference, inspection, saved / layout["export"], assets)
        except subprocess.CalledProcessError:
            evidence["layouts"][layout["id"]] = {"error": "Native GIMP could not read the project"}
        except (OSError, ValueError, KeyError, TypeError):
            evidence["layouts"][layout["id"]] = {"error": "Incomplete native inspection"}
    evidence["cutout"] = cutout_evidence(saved / spec["cutout"]["file"], assets / "gold" / spec["cutout"]["file"], spec)
    if spec.get("masked_product"):
        evidence["cutout"].update(transparency=False, matches_project=False)
        try:
            with Image.open(saved / spec["cutout"]["file"]) as cutout:
                evidence["cutout"]["transparency"] = (cutout.format == "PNG"
                    and ("A" in cutout.getbands() or "transparency" in cutout.info)
                    and clear_padding(cutout, spec)
                    and all(mask_evidence(cutout, assets, reference, spec).values()))
                with Image.open(work / spec["cutout"]["matches_layout"] / "masked-product.png") as masked:
                    evidence["cutout"]["matches_project"] = cutout.format == "PNG" and close_pixels(cutout, masked)
        except (OSError, ValueError):
            pass
    return evidence
