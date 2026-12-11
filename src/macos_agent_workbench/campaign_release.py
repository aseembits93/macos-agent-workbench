"""Versioned campaign work order shared by asset builders, runtime and verifier."""
from __future__ import annotations

import json
from pathlib import Path


def specification(instance_id="release-01") -> dict:
    filename = {"release-01": "campaign_release.json", "release-02": "campaign_refinement.json"}.get(instance_id)
    if filename is None:
        raise ValueError("Unknown campaign release version")
    return json.loads((Path(__file__).with_name("task_specs") / filename).read_text())


def deliverables(spec: dict) -> tuple[str, ...]:
    return tuple(name for layout in spec["layouts"] for name in (layout["project"], layout["export"])) + (spec["cutout"]["file"],)


def instruction(spec: dict) -> str:
    if spec.get("schema_version") == 2:
        return refinement_instruction(spec)
    rules = spec["layout_rules"]
    lines = [spec["title"], spec["brief"],
        "The master contains both original product layers, brand artwork, editable copy and a draft overlay. "
        "Make two separate XCF projects. Resize the canvas for the story; do not scale or distort the artwork. "
        "Keep one copy of the original background, logo, badge artwork and EACH product layer unchanged and editable as separate layers in each XCF. "
        "Leave their opacity, masks and filters unchanged. "
        "Only the requested product should be visible. Keep the cream background at (0, 0); its extra area may extend outside the canvas. "
        "Use only the supplied artwork and required copy; do not add other visual elements. "
        "Remove the draft overlay (hide or delete it). Text must remain editable, fully visible and unobscured. "
        "Layer names and group organization are your choice.",
        "Adapt the composition to each format; the exact placement and spacing are your choice. "
        "Keep the logo in the masthead above the headline, the headline and offer badge above the product, "
        f"the coupon below the product, and the legal line below the coupon in the bottom {rules['footer_band']} pixels. "
        f"Center the product horizontally (within {rules['center_tolerance']} pixels). Keep the badge to the right of the canvas center. "
        f"Keep all foreground components at least {rules['safe_margin']} pixels inside the canvas and at least {rules['component_gap']} pixels apart. "
        f"The offer belongs inside the badge's upper {rules['offer_bottom']} pixels, with at least {rules['offer_padding']} pixels of inset; leave the existing THIS WEEKEND strip unobscured. "
        "Preserve original artwork dimensions: logo 520×140, products 380×470, badge 280×180. "
        "Choose a readable type scale within the ranges below; all font sizes are in pixels."]
    for layout in spec["layouts"]:
        lines += [f"\n{layout['id'].upper()}: {layout['canvas'][0]}×{layout['canvas'][1]}; feature {layout['product']}."]
        for name, text in layout["texts"].items():
            lo, hi = spec["font_ranges"][name]
            size = str(lo) if lo == hi else f"{lo}–{hi}"
            lines.append(f"{name}: {text['text']!r}; {text['font']}, {size} px, {text['color']}.")
        lines.append(f"Save {layout['project']} and export its matching {layout['export']}.")
    cutout = spec["cutout"]
    lines += [f"\nCUTOUT: export {cutout['file']}, {cutout['canvas'][0]}×{cutout['canvas'][1]}, "
              f"containing only the original {cutout['product']} artwork at {cutout['offset']}. "
              f"Keep its original size, colors, silhouette and shadow. Preserve transparency with {cutout['offset'][0]} pixels of horizontal padding and {cutout['offset'][1]} pixels of vertical padding on each side; no background, logo, text or other product.",
              f"Save all five deliverables in {spec['output_directory']}. Check both exports after your final edits."]
    return "\n".join(lines)


def refinement_instruction(spec):
    rules = spec["layout_rules"]
    lines = [spec["title"], spec["brief"],
        "Create three separate editable XCF projects from the open master. Change canvas size for each placement; "
        "do not scale or distort the artwork. Keep one copy of the original background, logo, badge and all three "
        "product layers in every project, with their original pixels and dimensions. Only the requested product is visible. "
        "Keep the cream background at (0,0), fully opaque; its extra area may extend outside the canvas. "
        "Remove the draft overlay (hide or delete). Use only supplied artwork and the required copy. "
        "Text stays editable, fully visible and unobscured. Layer names and grouping are your choice.",
        "FROST MASK: the hidden Frost supplier proof includes a cream rectangle. Make a reusable, nondestructive "
        "layer or group mask for the banner and commerce cutout; retain the proof's source pixels. Keep the entire product "
        "and its light label opaque, remove the surrounding cream field, and retain a faint semitransparent shadow. "
        f"A small antialiased edge within {spec['mask_requirements']['edge_allowance']} pixels is fine. "
        "Do not erase label details, leave a rectangular matte, or turn the shadow opaque. "
        "Keep the other original artwork's opacity, masks and filters unchanged; do not add filters.",
        f"For all placements, keep each foreground component at least {rules['safe_margin']} pixels inside the canvas "
        f"and at least {rules['component_gap']} pixels apart. The legal line belongs in the bottom {rules['footer_band']} pixels. "
        f"The offer sits inside the badge's upper {rules['offer_bottom']} pixels with at least {rules['offer_padding']} pixels "
        "of inset; leave THIS WEEKEND unobscured. Exact positions and spacing are your choice.",
        "SQUARE AND STORY: logo in the masthead above the headline; headline and badge above the product; coupon "
        f"below the product; legal line below the coupon. Center the product horizontally within {rules['center_tolerance']} "
        "pixels. Place the badge to the right of the canvas center.",
        "BANNER: use a horizontal composition. Put logo, headline, coupon and legal line in that top-to-bottom order "
        "in a left copy column. Put the badge entirely in the upper half, with its left edge to the right of canvas center. "
        "Keep the entire copy column to the left of the badge, and the badge to the left of Frost, with the same minimum gaps. "
        f"Center Frost vertically within {rules['center_tolerance']} pixels.",
        "Preserve dimensions: logo 520×140, badge 280×180, Midnight/Sunrise 380×470, Frost proof 420×510. "
        "Choose a readable type scale within the ranges below; sizes are pixels."]
    for layout in spec["layouts"]:
        lines.append(f"\n{layout['id'].upper()}: {layout['canvas'][0]}×{layout['canvas'][1]}; feature {layout['product']}.")
        for field, target in layout["texts"].items():
            lo, hi = spec["font_ranges"][field]
            size = str(lo) if lo == hi else f"{lo}–{hi}"
            lines.append(f"{field}: {target['text']!r}; {target['font']}, {size} px, {target['color']}.")
        lines.append(f"Save {layout['project']} and export its matching {layout['export']}.")
    cutout = spec["cutout"]
    lines += [f"\nCUTOUT: {cutout['file']}, {cutout['canvas'][0]}×{cutout['canvas'][1]}, containing only the masked Frost proof "
        "at its original size and position within that rectangle. Keep 20 pixels of transparent padding on every edge. "
        "It must match the masked product in the saved banner project, including its edges and shadow.",
        f"Save all seven deliverables in {spec['output_directory']}. Check the exports and cutout after your final edits."]
    return "\n".join(lines)
