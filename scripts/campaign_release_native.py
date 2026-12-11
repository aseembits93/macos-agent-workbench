"""Trusted GIMP-only construction of the release master, gold files and negative fixtures."""
import json
from pathlib import Path

from gimp_native import (Gegl, Gimp, Gio, assets, digest, export, inspect, isolate_product, load_layer,
                         offset, pixels, svg, text_layer, walk)


def save(image, path):
    Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(path)))


def named(image, name):
    aliases = {name, "Frost supplier proof — mask required"} if name == "Frost" else {name}
    return next(layer for layer, _, _ in walk(image.get_layers()) if layer.get_name() in aliases)


def frost_proof(vectors, directory):
    frost = ((vectors / "midnight.svg").read_text().replace("#192f43", "#355766")
             .replace("#e4c982", "#a4c6d1").replace("MIDNIGHT", "FROST"))
    (vectors / "frost.svg").write_text(frost)
    (vectors / "proof-background.svg").write_text(svg(420, 510,
        '<rect width="420" height="510" fill="#f3efdf"/>'))
    image = Gimp.Image.new(420, 510, Gimp.ImageBaseType.RGB)
    load_layer(image, "Frost original", vectors / "frost.svg", (20, 20))
    export(image, directory / "frost-transparent-reference.png")
    image.delete()
    # Read the exported full canvas so the alpha reference includes its padding.
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,
                          Gio.File.new_for_path(str(directory / "frost-transparent-reference.png")))
    alpha = pixels(image.get_layers()[0])[3::4]
    assert len(alpha) == 420 * 510
    (directory / "frost-alpha.bin").write_bytes(alpha)
    image.delete()
    image = Gimp.Image.new(420, 510, Gimp.ImageBaseType.RGB)
    load_layer(image, "Proof background", vectors / "proof-background.svg", (0, 0))
    load_layer(image, "Frost original", vectors / "frost.svg", (20, 20))
    image.flatten()
    export(image, directory / "frost-proof.png")
    image.delete()
    return alpha


def attach_mask(layer, alpha):
    mask = layer.create_mask(Gimp.AddMaskType.WHITE)
    layer.add_mask(mask)
    buffer = mask.get_buffer()
    buffer.set(buffer.get_extent(), "Y u8", alpha)
    buffer.flush()


def build(spec_path, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    spec = json.loads(Path(spec_path).read_text())
    vectors = directory / "vectors"
    assets(vectors)
    width, height = spec.get("background_canvas", [1200, 1920])
    (vectors / "background.svg").write_text(svg(width, height,
        f'<rect width="{width}" height="{height}" fill="#f3efdf"/>'))
    alpha = frost_proof(vectors, directory) if spec.get("masked_product") else None
    image = Gimp.Image.new(1200, 1200, Gimp.ImageBaseType.RGB)
    protected = {}
    for name, filename, pos in [
        ("Background", "background", (0, 0)), ("Logo", "logo", (80, 78)),
        ("Midnight", "midnight", (410, 550)), ("Sunrise", "sunrise", (410, 550))]:
        layer = load_layer(image, name, vectors / f"{filename}.svg", pos)
        protected[name] = {"pixels_sha256": digest(layer), "size": [layer.get_width(), layer.get_height()]}
    named(image, "Midnight").set_visible(False)
    if alpha is not None:
        layer = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, image,
                                     Gio.File.new_for_path(str(directory / "frost-proof.png")))
        image.insert_layer(layer, None, 0)
        layer.set_name("Frost supplier proof — mask required")
        layer.set_offsets(390, 530)
        layer.set_visible(False)
        protected["Frost"] = {"pixels_sha256": digest(layer), "size": [420, 510]}
    for name, text, size, pos in [
        ("headline", "AUTUMN WEEKEND", 76, (80, 330)),
        ("coupon", "CODE: FALL10", 28, (80, 1030)),
        ("legal", "ENDS 30 NOV 2026 · ONLINE ONLY", 22, (80, 1114))]:
        text_layer(image, name, text, size, pos, "#183d3a")
    group = Gimp.GroupLayer.new(image, "Offer badge")
    image.insert_layer(group, None, 0)
    badge = load_layer(image, "Badge", vectors / "badge.svg", (790, 100), group)
    protected["Badge"] = {"pixels_sha256": digest(badge), "size": [badge.get_width(), badge.get_height()]}
    text_layer(image, "offer", "10% OFF", 46, (824, 144), "#f3efdf", group)
    draft = load_layer(image, "DRAFT", vectors / "draft.svg", (0, 760))
    reference = {"schema_version": 1, "protected": protected, "draft_hash": digest(draft), "layouts": {}}
    if alpha is not None:
        reference.update(masked_product="Frost", mask_reference="frost-alpha.bin", mask_canvas=[420, 510])
    save(image, directory / spec["input"])
    export(image, directory / "initial.png")
    image.delete()
    gold = directory / "gold"
    gold.mkdir(exist_ok=True)
    for layout in spec["layouts"]:
        image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(directory / spec["input"])))
        image.resize(*layout["canvas"], 0, 0)
        named(image, "Logo").set_offsets(*layout["logo_offset"])
        named(image, "Offer badge").set_offsets(*layout["badge_offset"])
        for product in spec.get("products", ["Midnight", "Sunrise"]):
            name = "Frost supplier proof — mask required" if product == "Frost" else product
            layer = named(image, name)
            layer.set_offsets(*layout["product_offset"])
            layer.set_visible(product == layout["product"])
            if product == layout["product"] == spec.get("masked_product"):
                attach_mask(layer, alpha)
        for field, target in layout["texts"].items():
            layer = named(image, field)
            layer.set_text(target["text"])
            layer.set_font(Gimp.Font.get_by_name(target["font"]))
            layer.set_font_size(target["size"], Gimp.Unit.pixel())
            layer.set_color(Gegl.Color.new(target["color"]))
            position = target["offset"]
            if target.get("relative_to"):
                position = [a + b for a, b in zip(position, layout["badge_offset"])]
            layer.set_offsets(*position)
        named(image, "DRAFT").set_visible(False)
        save(image, gold / layout["project"])
        export(image, gold / layout["export"])
        inspected = directory / "inspection" / layout["id"]
        inspected.mkdir(parents=True, exist_ok=True)
        data = inspect(image, inspected)
        (inspected / "inspection.json").write_text(json.dumps(data, indent=2))
        reference["layouts"][layout["id"]] = {"texts": {
            field: next(layer for layer in data["layers"] if layer["name"] == field)
            for field in layout["texts"]}}
        reference["layouts"][layout["id"]]["product_contribution"] = next(
            layer["contribution_pixels"] for layer in data["layers"]
            if layer["pixels_sha256"] == protected[layout["product"]]["pixels_sha256"])
        reference["layouts"][layout["id"]]["strength"] = {name: next(
            layer["contribution_strength"] for layer in data["layers"]
            if layer["pixels_sha256"] == protected[name]["pixels_sha256"])
            for name in ("Logo", "Badge", layout["product"])}
        image.delete()
    cutout = spec["cutout"]
    if alpha is not None:
        layout = next(x for x in spec["layouts"] if x["id"] == cutout["matches_layout"])
        source = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,
                               Gio.File.new_for_path(str(gold / layout["project"])))
        assert isolate_product(source, protected[cutout["product"]]["pixels_sha256"], gold / cutout["file"])
        source.delete()
        (directory / "reference.json").write_text(json.dumps(reference, indent=2))
        (directory / "specification.json").write_text(json.dumps(spec, indent=2))
        return
    source = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(directory / spec["input"])))
    image = Gimp.Image.new(*cutout["canvas"], Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new_from_drawable(named(source, cutout["product"]), image)
    image.insert_layer(layer, None, 0)
    layer.set_visible(True)
    layer.set_offsets(*cutout["offset"])
    assert digest(layer) == protected[cutout["product"]]["pixels_sha256"]
    export(image, gold / cutout["file"])
    image.delete()
    source.delete()
    (directory / "reference.json").write_text(json.dumps(reference, indent=2))
    (directory / "specification.json").write_text(json.dumps(spec, indent=2))


def fixture(spec_path, directory, kind):
    """Mutate disposable copies, never the canonical master or agent evidence."""
    spec = json.loads(Path(spec_path).read_text())
    directory = Path(directory)
    for layout in spec["layouts"]:
        xcf = directory / layout["project"]
        image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(xcf)))
        if kind == "wrong_offer" and layout["id"] == "story":
            named(image, "offer").set_text("20% OFF")
        elif kind == "wrong_variant" and layout["id"] == "story":
            named(image, "Midnight").set_visible(True)
            named(image, "Sunrise").set_visible(False)
        elif kind == "wrong_coupon" and layout["id"] == "story":
            named(image, "coupon").set_text("CODE: MID20")
        elif kind == "hidden_legal":
            named(image, "legal").set_visible(False)
        elif kind == "extra_text":
            text_layer(image, "Unapproved claim", "FREE SHIPPING", 24, (64, 720), "#183d3a")
        elif kind in {"occluded_copy", "faint_overlay"}:
            layer = Gimp.Layer.new(image, "cover", image.get_width(), image.get_height(), Gimp.ImageType.RGBA_IMAGE,
                                  100, Gimp.LayerMode.NORMAL)
            image.insert_layer(layer, None, 0)
            Gimp.context_set_foreground(Gegl.Color.new("#f3efdf"))
            layer.fill(Gimp.FillType.FOREGROUND)
            if kind == "faint_overlay":
                layer.set_opacity(95)
        elif kind == "misaligned_badge":
            pos = offset(named(image, "Offer badge"))
            named(image, "Offer badge").set_offsets(pos[0], layout["product_offset"][1] + 100)
        elif kind == "wrong_canvas" and layout["id"] == "story":
            image.resize(1080, 1700, 0, 0)
        elif kind == "draft_left":
            named(image, "DRAFT").set_visible(True)
        elif kind == "flattened":
            image.flatten()
        elif kind == "changed_logo":
            named(image, "Logo").scale(500, 140, False)
        elif kind == "renamed":
            for i, (layer, _, _) in enumerate(walk(image.get_layers())):
                layer.set_name(f"Designer layer {i}")
        elif kind == "reorganized":
            # Equivalent organization: move the offer text out of its group.
            layer = named(image, "offer")
            pos = offset(layer)
            image.reorder_item(layer, None, 0)
            layer.set_offsets(*pos)
            image.remove_layer(named(image, "DRAFT"))
        elif kind == "alternative_layout":
            alternate = ({"Logo": (80, 56), "Offer badge": (848, 56),
                          layout["product"]: (420, 504), "headline": (72, 260),
                          "coupon": (72, 1020), "legal": (72, 1120)} if layout["id"] == "square" else
                         {"Logo": (64, 64), "Offer badge": (720, 520),
                          layout["product"]: (365, 820), "headline": (64, 310),
                          "coupon": (64, 1460), "legal": (64, 1760)})
            for name, position in alternate.items():
                named(image, name).set_offsets(*position)
            for name, size in zip(("headline", "coupon", "legal"),
                                  (64, 26, 20) if layout["id"] == "square" else (60, 30, 24)):
                named(image, name).set_font_size(size, Gimp.Unit.pixel())
        save(image, xcf)
        if kind != "stale_export":
            export(image, directory / layout["export"])
        image.delete()


def main(mode, spec_path, directory, kind=None):
    if mode == "build":
        build(spec_path, directory)
    elif mode == "fixture":
        fixture(spec_path, directory, kind)
    else:
        raise ValueError(mode)
