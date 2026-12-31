"""A measured check of a reference photo, and of a capture or render against it.

Read-only: it reads image files and nothing else, and the scene is never
touched (image_stats). Files are read from disk only: no URLs, no network
paths.

All functions run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import os
import re
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import image_stats
from houdini_copilot_bridge.dispatcher import register_handler

SIDE = 160                 # the longest side, in pixels, that is measured
PIXELS = 60_000_000        # the most pixels a file may hold
LINEAR_FILES = (".exr", ".hdr")                 # scene-linear, read by Houdini as stored
PICTURE_FILES = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff")
SPACES = ("", "srgb", "linear")


###### Helpers

def _file(path: str, what: str) -> str:
    """A local image file to read, or an error saying why not."""
    if not path or not path.strip():
        raise hou.OperationFailed(f"{what}: no path was given")
    expanded = hou.text.expandString(path.strip())
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", expanded) or expanded.startswith(("\\\\", "//")):
        raise hou.OperationFailed(
            f"{what}: {path} is a URL or a network path; only files on this machine are read")
    full = os.path.abspath(expanded)
    if not os.path.isfile(full):
        raise hou.OperationFailed(f"{what}: no file at {full}")
    if os.path.splitext(full)[1].lower() not in LINEAR_FILES + PICTURE_FILES:
        raise hou.OperationFailed(
            f"{what}: {os.path.basename(full)} is not a picture this reads "
            f"({', '.join(LINEAR_FILES + PICTURE_FILES)})")
    return full


def _rows(array) -> list[list]:
    """A float array (height, width, 3 or 4) as rows of colour tuples, None
    where the picture is transparent."""
    colour = array[..., :3].tolist()
    if array.shape[2] < 4:
        return colour
    solid = (array[..., 3] >= 0.5).tolist()
    return [[px if ok else None for px, ok in zip(row, hit)]
            for row, hit in zip(colour, solid)]


def _shrink(array):
    """Average a float array down in whole blocks until its longest side is
    at most SIDE. Colour is weighted by alpha when there is one."""
    import numpy
    height, width = array.shape[:2]
    step = -(-max(height, width) // SIDE)
    if step <= 1:
        return array
    high, wide = height // step * step, width // step * step
    array = array[:high, :wide]
    blocks = array.reshape(high // step, step, wide // step, step, array.shape[2])
    if array.shape[2] < 4:
        return blocks.mean(axis=(1, 3))
    alpha = blocks[..., 3:]
    weight = alpha.sum(axis=(1, 3))
    colour = (blocks[..., :3] * alpha).sum(axis=(1, 3)) / numpy.maximum(weight, 1e-9)
    return numpy.concatenate([colour, alpha.mean(axis=(1, 3))], axis=2)


def _by_houdini(path: str, label: str) -> tuple[Any, str]:
    """Float colour read by Houdini, top row first, as stored in the file for
    EXR and HDR, and converted to linear by Houdini for any other format."""
    import numpy
    wide, high = hou.imageResolution(path)
    if wide * high > PIXELS:
        raise hou.OperationFailed(f"{label}: {wide} x {high} is over {PIXELS // 1_000_000} "
                                  "million pixels, which is not read")
    data = numpy.frombuffer(hou.loadImageDataFromFile(path, hou.imageDepth.Float32),
                            dtype=numpy.float32).reshape(high, wide, 4)[::-1]
    data = numpy.clip(numpy.nan_to_num(data, nan=0.0, posinf=1e4, neginf=0.0), 0.0, 1e4)
    return _shrink(data), f"{wide} x {high}"


def _by_pil(path: str, label: str):
    """8-bit colour in 0 to 1, top row first, as stored; None when this
    cannot read it (a 16-bit file)."""
    import numpy
    from PIL import Image
    with Image.open(path) as picture:
        wide, high = picture.size
        if wide * high > PIXELS:
            raise hou.OperationFailed(f"{label}: {wide} x {high} is over "
                                      f"{PIXELS // 1_000_000} million pixels, which is not read")
        if picture.mode not in ("1", "L", "LA", "P", "PA", "RGB", "RGBA"):
            return None, f"{wide} x {high}"
        picture.draft("RGB", (SIDE * 2, SIDE * 2))
        has_alpha = picture.mode in ("LA", "PA", "RGBA") or (
            picture.mode == "P" and "transparency" in picture.info)
        picture = picture.convert("RGBA" if has_alpha else "RGB")
        data = numpy.asarray(picture, dtype=numpy.float32) / 255.0
    return _shrink(data), f"{wide} x {high}"


def _read(path: str, space: str, label: str) -> tuple[list[list], bool, dict[str, str]]:
    """The rows of a picture, whether they are linear, and what was read."""
    kind = os.path.splitext(path)[1].lower()
    if space not in SPACES:
        raise hou.OperationFailed(f"{label}: colour space is '{space}'; use srgb or linear, "
                                  "or leave it empty")
    if kind in LINEAR_FILES:
        array, size = _by_houdini(path, label)
        linear, assumed = space != "srgb", "linear (scene-referred)"
        if space == "srgb":
            assumed = "srgb (given by you)"
    else:
        array, size = None, ""
        try:
            array, size = _by_pil(path, label)
        except hou.OperationFailed:
            raise
        except Exception:
            array = None
        if array is None:
            array, size = _by_houdini(path, label)
            linear, assumed = True, "linear (Houdini converts this format as it reads it)"
        else:
            linear = space == "linear"
            assumed = "linear (given by you)" if linear else "srgb (display-referred)"
    return _rows(array), linear, {
        "file": os.path.basename(path), "size": size, "colour_space": assumed,
        "measured_on": f"{len(array[0])} x {len(array)} px"}


###### reference.check_reference

def _check_reference(*, reference_path: str, other_path: str = "", colorspace: str = "",
                     other_colorspace: str = "") -> dict[str, Any]:
    """Measure a reference picture and, given another, compare the two.
    Read-only.

    Limits, stated in the reply where they apply: the numbers come from a
    thumbnail at most 160 px on its longest side, so small specks of clipped
    colour are under-counted; an 8-bit file is taken as sRGB and an EXR or
    HDR as linear unless `colorspace` says otherwise; layout is read in
    thirds, so pictures of different framing are compared roughly; depth and
    subject masks are not measured."""
    first = _file(reference_path, "reference_path")
    rows, linear, read = _read(first, colorspace, "reference")
    other_rows, other_linear, other_read = None, False, None
    if other_path:
        second = _file(other_path, "other_path")
        other_rows, other_linear, other_read = _read(second, other_colorspace, "other")
    report = image_stats.report(rows, linear, other_rows, other_linear)
    report["reference"].update(read)
    if other_read:
        report["other"].update(other_read)
        a, b = report["reference"].get("size"), other_read["size"]
        wa, ha = (int(v) for v in a.split(" x "))
        wb, hb = (int(v) for v in b.split(" x "))
        if abs(wa / ha - wb / hb) > 0.1 * wa / ha:
            report["notes"].append(
                f"the pictures are framed differently ({a} against {b}): layout compares "
                "thirds of the frame, not matching places")
    else:
        report["notes"].append("no other_path was given: nothing was compared")
    report["notes"].append("depth and subject masks are not measured")
    return report

register_handler("reference.check_reference", _check_reference)
