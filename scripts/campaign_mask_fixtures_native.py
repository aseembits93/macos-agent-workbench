"""Trusted GIMP-native fixtures for masks and the horizontal release format."""
import hashlib
import json
from pathlib import Path

from campaign_release_native import attach_mask, fixture as legacy_fixture, named, save
from gimp_native import Gegl, Gimp, Gio, digest, export, isolate_product, offset, pixels, walk

LEGACY = {"renamed", "reorganized", "alternative_layout", "wrong_offer", "wrong_variant",
          "wrong_coupon", "hidden_legal", "extra_text", "flattened", "changed_logo"}


def product_layer(image):
    return next(layer for layer, _, _ in walk(image.get_layers())
                if not layer.is_group() and (layer.get_width(), layer.get_height()) == (420, 510))


def blur_mask(mask, sigma=.5):
    effect = Gimp.DrawableFilter.new(mask, "gegl:gaussian-blur", "Mask edge softening")
    config = effect.get_config()
    config.set_property("std-dev-x", sigma)
    config.set_property("std-dev-y", sigma)
    effect.update()
    mask.append_filter(effect)
    mask.merge_filter(effect)


def main(spec_path, directory, kind):
    spec, directory = json.loads(Path(spec_path).read_text()), Path(directory)
    if kind in LEGACY:
        legacy_fixture(spec_path, directory, kind)
    banner = next(x for x in spec["layouts"] if x["id"] == "banner")
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,
                           Gio.File.new_for_path(str(directory / banner["project"])))
    product = product_layer(image) if kind != "flattened" else None
    before = digest(product) if product else None
    details = {"kind": kind, "trusted_fixture": True}
    if kind == "alternative_layout":
        positions = {"Logo": (64, 56), "headline": (64, 246), "coupon": (64, 475),
                     "legal": (64, 548), "Offer badge": (800, 55)}
        for name, position in positions.items():
            named(image, name).set_offsets(*position)
        product.set_offsets(1122, 70)
        for name, size in [("headline", 60), ("coupon", 26), ("legal", 20)]:
            named(image, name).set_font_size(size, Gimp.Unit.pixel())
    elif kind == "group_mask":
        mask = product.get_mask()
        alpha = bytes(mask.get_buffer().get(mask.get_buffer().get_extent(), 1, "Y u8", Gegl.AbyssPolicy.NONE))
        position = offset(product)
        product.remove_mask(Gimp.MaskApplyMode.DISCARD)
        group = Gimp.GroupLayer.new(image, "Reusable product mask")
        image.insert_layer(group, None, 0)
        image.reorder_item(product, group, 0)
        product.set_offsets(*position)
        attach_mask(group, alpha)
    elif kind in {"softened_mask", "softened_mask_1px", "stale_cutout"}:
        mask = product.get_mask()
        old = bytes(mask.get_buffer().get(mask.get_buffer().get_extent(), 1, "Y u8", Gegl.AbyssPolicy.NONE))
        blur_mask(mask, 1.0 if kind == "softened_mask_1px" else .5)
        new = bytes(mask.get_buffer().get(mask.get_buffer().get_extent(), 1, "Y u8", Gegl.AbyssPolicy.NONE))
        details.update(mask_before=hashlib.sha256(old).hexdigest(), mask_after=hashlib.sha256(new).hexdigest())
        assert old != new, "Native blur did not change the mask"
    elif kind == "unmasked_proof":
        product.remove_mask(Gimp.MaskApplyMode.DISCARD)
    elif kind == "disabled_mask":
        product.set_apply_mask(False)
    elif kind == "destructive_cutout":
        product.remove_mask(Gimp.MaskApplyMode.APPLY)
    elif kind in {"opaque_shadow", "clipped_shadow", "lost_light_label", "cream_halo"}:
        mask = product.get_mask()
        buffer = mask.get_buffer()
        old = bytes(buffer.get(buffer.get_extent(), 1, "Y u8", Gegl.AbyssPolicy.NONE))
        alpha = bytearray(old)
        if kind == "opaque_shadow":
            alpha = bytes(255 if x > 2 else 0 for x in old)
        elif kind == "clipped_shadow":
            alpha = bytes(0 if x < 200 else x for x in old)
        elif kind == "lost_light_label":
            raw = pixels(product)
            for y in range(143, 383):
                for x in range(83, 337):
                    index = y * 420 + x
                    if max(abs(a-b) for a,b in zip(raw[index*4:index*4+3], (243,239,223))) <= 2:
                        alpha[index] = 0
        else:
            for y in range(4, 506):
                for x in range(4, 416):
                    index = y * 420 + x
                    if not old[index] and any(old[(y+dy)*420+x+dx] > 2
                                             for dy,dx in [(-4,0),(4,0),(0,-4),(0,4)]):
                        alpha[index] = 255
        buffer.set(buffer.get_extent(), "Y u8", alpha)
        buffer.flush()
    elif kind == "wrong_banner_layout":
        product.set_offsets(800, 250)
    elif kind == "wrong_banner_promotion":
        named(image, "offer").set_text("20% OFF")
        named(image, "coupon").set_text("CODE: MID20")
        named(image, "legal").set_text("12–14 DEC 2026 · ONLINE ONLY")
    elif kind not in LEGACY | {"gold"}:
        raise ValueError(kind)
    save(image, directory / banner["project"])
    export(image, directory / banner["export"])
    if product is not None and kind != "stale_cutout":
        assert isolate_product(image, digest(product), directory / spec["cutout"]["file"])
    details.update(source_before=before, source_after=digest(product) if product else None)
    image.delete()
    (directory / "mutation.json").write_text(json.dumps(details, indent=2))
