"""Run inside GIMP 3's trusted Python batch interpreter, never during interaction.

Original vector artwork is authored here, rasterized into protected XCF layers.
Editable text is created with Gimp.TextLayer, not baked into those layers.
"""
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gegl, Gimp, Gio  # noqa: E402

INK = "#183d3a"
CREAM = "#f3efdf"


def svg(width, height, body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">{body}</svg>'


def assets(folder):
    bodies = {
        "Background": svg(1200, 1200, f'''<rect width="1200" height="1200" fill="{CREAM}"/>
          <path d="M80 262H1120 M80 1060H1120" stroke="{INK}" stroke-width="2"/>
          <circle cx="600" cy="760" r="280" fill="none" stroke="#dbd5bf" stroke-width="2"/>
          <circle cx="600" cy="760" r="316" fill="none" stroke="#dbd5bf" stroke-width="1"/>
          <text x="80" y="1130" font-family="Helvetica" font-size="24" fill="{INK}">SMALL BATCH. LONG WEEKENDS.</text>
          <text x="930" y="1130" font-family="Helvetica" font-size="19" fill="{INK}">NORTHSTAR / 01</text>'''),
        "Logo": svg(520, 140, f'''<path d="M44 0L56 32L88 44L56 56L44 88L32 56L0 44L32 32Z" fill="{INK}"/>
          <text x="111" y="44" font-family="Helvetica" font-weight="bold" font-size="42" fill="{INK}">NORTHSTAR</text>
          <text x="114" y="79" font-family="Helvetica" font-size="21" letter-spacing="8" fill="{INK}">COFFEE ROASTERS</text>'''),
        "Badge": svg(280, 180, '''<rect x="0" y="0" width="280" height="180" rx="22" fill="#c15b3e"/>
          <path d="M24 125H256" stroke="#f3efdf" stroke-width="1"/>
          <text x="140" y="154" text-anchor="middle" font-family="Helvetica" font-size="17" fill="#f3efdf" letter-spacing="2">THIS WEEKEND</text>'''),
        "Draft": svg(1200, 150, '''<rect width="1200" height="150" fill="#fbd865" fill-opacity="0.94"/>
          <text x="600" y="98" text-anchor="middle" font-family="Helvetica" font-weight="bold" font-size="72" fill="#583711">DRAFT / NOT FOR RELEASE</text>''')
    }
    for name, color, accent, words in [("Midnight", "#192f43", "#e4c982", "MIDNIGHT"),
                                      ("Sunrise", "#b85e37", "#ffe8b3", "SUNRISE")]:
        bodies[name] = svg(380, 470, f'''<ellipse cx="190" cy="450" rx="175" ry="16" fill="#183d3a" fill-opacity="0.12"/>
          <path d="M45 12H335L354 427Q190 458 26 427Z" fill="{color}"/>
          <path d="M45 12L60 45H321L335 12Z" fill="{accent}"/>
          <path d="M61 57H319" stroke="{accent}" stroke-width="2"/>
          <rect x="63" y="123" width="254" height="240" rx="3" fill="{CREAM}"/>
          <path d="M190 147L199 172L224 181L199 190L190 215L181 190L156 181L181 172Z" fill="{color}"/>
          <text x="190" y="260" text-anchor="middle" font-family="Helvetica" font-weight="bold" font-size="32" fill="{color}">{words}</text>
          <text x="190" y="294" text-anchor="middle" font-family="Helvetica" font-size="15" fill="{color}">NORTHSTAR COFFEE</text>
          <text x="190" y="333" text-anchor="middle" font-family="Helvetica" font-size="17" fill="{color}">WHOLE BEAN / 250 g</text>''')
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in bodies.items():
        (folder / f"{name.lower()}.svg").write_text(data)


def load_layer(image, name, source, offset, parent=None):
    layer = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(source)))
    image.insert_layer(layer, parent, 0)
    root = ET.fromstring(source.read_text())
    layer.scale(int(root.attrib["width"]), int(root.attrib["height"]), False)
    layer.set_name(name)
    layer.set_offsets(*offset)
    return layer


def text_layer(image, name, text, size, offset, color, parent=None):
    layer = Gimp.TextLayer.new(image, text, Gimp.Font.get_by_name("Helvetica Bold"), size, Gimp.Unit.pixel())
    image.insert_layer(layer, parent, 0)
    layer.set_color(Gegl.Color.new(color))
    layer.set_name(name)
    layer.set_offsets(*offset)
    return layer


def export(image, path):
    procedure = Gimp.get_pdb().lookup_procedure("file-png-export")
    config = procedure.create_config()
    for key, value in {"run-mode": Gimp.RunMode.NONINTERACTIVE, "image": image,
                       "file": Gio.File.new_for_path(str(path)), "compression": 9,
                       "include-color-profile": False, "include-comment": False}.items():
        config.set_property(key, value)
    result = procedure.run(config)
    if result.index(0) != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError(f"PNG export failed: {result.index(0)}")


def pixels(layer):
    buffer = layer.get_buffer()
    return bytes(buffer.get(buffer.get_extent(), 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE))


def digest(layer):
    return hashlib.sha256(pixels(layer)).hexdigest()


def offset(layer):
    result = layer.get_offsets()
    return list(result[-2:])


def walk(layers, parent_visible=True, parent=None):
    for layer in layers:
        visible = parent_visible and layer.get_visible() and layer.get_opacity() > 0
        yield layer, visible, parent
        if layer.is_group():
            yield from walk(layer.get_children(), visible, layer)


def render_bytes(image):
    copy = image.duplicate()
    try:
        layer = copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        if layer is None:
            return bytes(image.get_width() * image.get_height() * 4)
        # Canvas is opaque; the background covers all pixels.
        return pixels(layer)
    finally:
        copy.delete()


def inspect(image, directory, contribution=True):
    export(image, directory / "render.png")
    original = render_bytes(image)
    layers = []
    for layer, visible, parent in walk(image.get_layers()):
        if layer.is_group():
            continue
        pos = offset(layer)
        raw = pixels(layer)
        effective_opacity = layer.get_opacity()
        effective_masks = int(layer.get_mask() is not None)
        ancestor = layer.get_parent()
        while ancestor is not None:
            effective_opacity *= ancestor.get_opacity() / 100
            effective_masks += int(ancestor.get_mask() is not None)
            ancestor = ancestor.get_parent()
        item = {"name": layer.get_name(), "pixels_sha256": hashlib.sha256(raw).hexdigest(), "offset": pos,
                "size": [layer.get_width(), layer.get_height()], "effective_visible": bool(visible),
                "opacity": layer.get_opacity(), "effective_opacity": effective_opacity,
                "has_mask": layer.get_mask() is not None, "filters": len(layer.get_filters()),
                "effective_mask_count": effective_masks,
                "ink_pixels": sum(alpha > 2 for alpha in raw[3::4]), "contribution_pixels": 0,
                "contribution_strength": 0}
        if isinstance(layer, Gimp.TextLayer):
            color = layer.get_color().get_rgba()
            item.update(text=layer.get_text(), font=layer.get_font().get_name(),
                        font_size=layer.get_font_size()[0], color=[round(x, 6) for x in color],
                        relative_offset=[pos[0] - offset(parent)[0], pos[1] - offset(parent)[1]] if parent else pos)
        if visible and contribution:
            layer.set_visible(False)
            without = render_bytes(image)
            layer.set_visible(True)
            # A layer cannot affect pixels outside its bounds unless a filter
            # expands it; release tasks reject added filters on protected art.
            # Restrict the scan to the visible bounds rather than rescanning
            # the full portrait canvas for each short text line.
            width, height = image.get_width(), image.get_height()
            left, top = max(0, pos[0]), max(0, pos[1])
            right, bottom = min(width, pos[0] + layer.get_width()), min(height, pos[1] + layer.get_height())
            for y in range(top, bottom):
                start, end = (y * width + left) * 4, (y * width + right) * 4
                before, after = original[start:end], without[start:end]
                item["contribution_pixels"] += sum(before[i:i+4] != after[i:i+4] for i in range(0, len(before), 4))
                item["contribution_strength"] += sum(abs(a-b) for a, b in zip(before, after))
        layers.append(item)
    return {"canvas": [image.get_width(), image.get_height()], "layers": layers}


def isolate_product(image, source_hash, destination):
    """Native composite of one preserved layer, including its ancestor masks."""
    copy = image.duplicate()
    try:
        found = [layer for layer, _, _ in walk(copy.get_layers())
                 if not layer.is_group() and digest(layer) == source_hash]
        if len(found) != 1:
            return False
        product = found[0]
        for layer, _, _ in walk(copy.get_layers()):
            if not layer.is_group():
                layer.set_visible(layer == product)
        ancestor = product.get_parent()
        while ancestor is not None:
            ancestor.set_visible(True)
            ancestor = ancestor.get_parent()
        x, y = offset(product)
        copy.resize(product.get_width(), product.get_height(), -x, -y)
        export(copy, destination)
        return True
    finally:
        copy.delete()


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    vectors = directory / "vectors"
    assets(vectors)
    image = Gimp.Image.new(1200, 1200, Gimp.ImageBaseType.RGB)
    background = load_layer(image, "Background", vectors / "background.svg", (0, 0))
    logo = load_layer(image, "Northstar logo", vectors / "logo.svg", (80, 78))
    midnight = load_layer(image, "Midnight", vectors / "midnight.svg", (410, 550))
    midnight.set_visible(False)
    sunrise = load_layer(image, "Sunrise", vectors / "sunrise.svg", (410, 550))
    headline = text_layer(image, "Headline", "AUTUMN WEEKEND", 76, (80, 330), INK)
    group = Gimp.GroupLayer.new(image, "Offer badge")
    image.insert_layer(group, None, 0)
    badge = load_layer(image, "Badge background", vectors / "badge.svg", (790, 100), group)
    offer = text_layer(image, "Offer", "10% OFF", 46, (824, 144), CREAM, group)
    draft = load_layer(image, "DRAFT", vectors / "draft.svg", (0, 760))
    Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(directory / "campaign.xcf")))
    export(image, directory / "initial.png")
    headline.set_text("WINTER WEEKEND")
    offer.set_text("20% OFF")
    midnight.set_visible(True)
    sunrise.set_visible(False)
    draft.set_visible(False)
    group.set_offsets(872, 48)
    Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(directory / "gold.xcf")))
    export(image, directory / "gold.png")
    data = inspect(image, directory)
    references = {x["name"]: x for x in data["layers"]}
    reference = {"protected": [], "midnight_hash": digest(midnight), "sunrise_hash": digest(sunrise),
                 "badge_hash": digest(badge), "draft_hash": digest(draft)}
    for layer, visible in [(background, True), (logo, True), (midnight, False), (sunrise, False)]:
        reference["protected"].append({"pixels_sha256": digest(layer), "offset": offset(layer),
            "size": [layer.get_width(), layer.get_height()], "required_visible": visible})
    for field in ["headline", "offer"]:
        item = references[field.title()]
        reference[field] = {"font": item["font"], "font_size": item["font_size"],
                            "color": item["color"], "offset": item["relative_offset"]}
    (directory / "reference.json").write_text(json.dumps(reference, indent=2))
    (directory / "gold-inspection.json").write_text(json.dumps(data, indent=2))
    image.delete()


def verify(path, destination, reference=None):
    destination.mkdir(parents=True, exist_ok=True)
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(path)))
    data = inspect(image, destination)
    # Save separate native composite per layer to support reference matching,
    # including a mask for arbitrary badge/group organization.
    for layer, visible, parent in walk(image.get_layers()):
        if layer.is_group():
            continue
        layer_id = digest(layer)
        # Raw layer RGBA lets the host verify visible pixel masks without a name oracle.
        (destination / f"{layer_id}.rgba").write_bytes(pixels(layer))
    (destination / "inspection.json").write_text(json.dumps(data, indent=2))
    if reference is not None:
        ref = json.loads(Path(reference).read_text())
        if ref.get("masked_product"):
            isolate_product(image, ref["protected"][ref["masked_product"]]["pixels_sha256"],
                            destination / "masked-product.png")
        allowed = {asset["pixels_sha256"] for asset in ref["protected"].values()}
        for layer, visible, parent in walk(image.get_layers()):
            if not layer.is_group() and not isinstance(layer, Gimp.TextLayer) and digest(layer) not in allowed:
                layer.set_visible(False)
        export(image, destination / "clean.png")
    image.delete()


def main(mode, path, destination=None, reference=None):
    if mode == "build":
        build(Path(path))
    elif mode == "inspect":
        verify(Path(path), Path(destination))
    elif mode == "inspect_release":
        verify(Path(path), Path(destination), reference)
    else:
        raise ValueError(mode)
