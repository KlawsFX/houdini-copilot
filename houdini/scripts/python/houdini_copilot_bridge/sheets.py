"""Pictures on disk, made into one picture the assistant can see: one file,
several side by side, frames in a row, a difference picture, and a video.

Needs numpy, Pillow and OpenImageIO (Houdini ships all three). No hou.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy
import OpenImageIO as oiio
from PIL import Image, ImageDraw, ImageFont

LINEAR = (".exr", ".hdr", ".rat", ".pic")
MAX_SIDE = 1568         # what a model can take in without it being shrunk
MAX_CELLS = 12          # frames of one file on a sheet
LABEL = 20              # height of a label strip
GAP = 4
VISIBLE_LEVELS = 3      # of 255: less than this is not seen
VISIBLE_SHARE = 0.001   # of the pixels


class Picture:
    """What one file holds: `parts` maps a layer name to (subimage, channel
    indexes), "C" first."""

    def __init__(self, path: str):
        self.path = path
        self.parts: dict = {}
        source = oiio.ImageInput.open(path)
        if source is None:
            raise ValueError(f"Cannot read {path}: {oiio.geterror()}")
        try:
            part = 0
            while source.seek_subimage(part, 0):
                spec = source.spec()
                if part == 0:
                    self.width, self.height = spec.width, spec.height
                title = spec.getattribute("oiio:subimagename") or ""
                groups: dict = {}
                for index, name in enumerate(spec.channelnames):
                    head, _, tail = name.rpartition(".")
                    if not head:
                        head = title if part and title else (
                            "C" if name in ("R", "G", "B", "A", "Y") else name)
                    groups.setdefault(head, []).append(index)
                for name, channels in groups.items():
                    self.parts.setdefault(name if name != "rgba" else "C",
                                          (part, channels))
                part += 1
        finally:
            source.close()
        if "C" not in self.parts and self.parts:
            self.parts = {"C": next(iter(self.parts.values())), **self.parts}

    def data(self, layer: str = ""):
        """The layer's values, h x w x channels."""
        name = layer or "C"
        if name not in self.parts:
            raise ValueError(f"{os.path.basename(self.path)} has no layer {name!r}: "
                             f"it has {', '.join(self.parts)}")
        part, channels = self.parts[name]
        source = oiio.ImageInput.open(self.path)
        try:
            source.seek_subimage(part, 0)
            first, last = channels[0], channels[-1] + 1
            values = numpy.asarray(source.read_image(part, 0, first, last, "float"),
                                   dtype=numpy.float32)
            spec = source.spec()
        finally:
            source.close()
        values = values.reshape(spec.height, spec.width, last - first)
        return values[..., [c - first for c in channels]]


def view(path: str, layer: str = "", region=None) -> tuple:
    """(RGB uint8 array as shown on screen, facts about it)."""
    picture = Picture(path)
    values = picture.data(layer)
    if region:
        values = crop(values, region)
    name = layer or "C"
    facts: dict = {"size": [picture.width, picture.height]}
    if len(picture.parts) > 1:
        facts["layers"] = list(picture.parts)
    values = numpy.nan_to_num(values, posinf=1e10, neginf=-1e10)
    alpha = None
    if values.shape[2] == 1:                        # depth and the like
        flat = values[..., 0]
        real = flat[numpy.abs(flat) < 1e9]
        low, high = (numpy.percentile(real, (1, 99)) if real.size else (0.0, 1.0))
        grey = numpy.clip((flat - low) / max(high - low, 1e-9), 0.0, 1.0)
        grey[numpy.abs(flat) >= 1e9] = 1.0
        rgb = numpy.repeat(grey[..., None], 3, axis=2)
        facts["shown"] = f"{name} from {low:.3g} (black) to {high:.3g} (white)"
    else:
        if values.shape[2] == 4:
            alpha = values[..., 3]
        rgb = values[..., :3]
        if rgb.shape[2] < 3:
            rgb = numpy.concatenate([rgb, rgb[..., :1]], axis=2)[..., :3]
        if name in ("N", "normal", "N_level"):
            rgb = rgb * 0.5 + 0.5
        elif path.lower().endswith(LINEAR) and name != "albedo_screen":
            facts["brightest"] = round(float(rgb.max()), 3)
            over = float((rgb.max(axis=2) > 1.0).mean())
            if over:
                facts["over_white"] = round(over, 4)
            rgb = numpy.clip(rgb, 0.0, 1.0)
            rgb = numpy.where(rgb <= 0.0031308, rgb * 12.92,
                              1.055 * numpy.power(rgb, 1 / 2.4) - 0.055)
    if alpha is not None and float(alpha.min()) < 0.999:
        # Empty is black, as in the film. A grey there was taken for a lit wall.
        empty = 1.0 - float(numpy.clip(alpha, 0.0, 1.0).mean())
        facts["empty"] = (f"{empty * 100:.0f} % of the picture holds no object "
                          "(alpha 0): black here and in the film")
    return (numpy.clip(rgb, 0.0, 1.0) * 255.0 + 0.5).astype(numpy.uint8), facts


def crop(values, region):
    x0, y0, x1, y1 = (int(v) for v in region)
    part = values[max(0, y0):y1, max(0, x0):x1]
    if not part.size:
        raise ValueError(f"region {list(region)} is outside the picture "
                         f"({values.shape[1]} x {values.shape[0]})")
    return part


def difference(first, second) -> tuple:
    """(amplified difference as uint8 RGB, what it measures)."""
    if first.shape != second.shape:
        raise ValueError(f"The two pictures are not the same size: "
                         f"{first.shape[1]} x {first.shape[0]} and "
                         f"{second.shape[1]} x {second.shape[0]}")
    gap = numpy.abs(first.astype(numpy.int16) - second.astype(numpy.int16))
    worst = gap.max(axis=2)
    changed = worst >= VISIBLE_LEVELS
    share = float(changed.mean())
    facts = {"changed_pixels": round(share, 4),
             "mean_change_of_255": round(float(gap.mean()), 2),
             "largest_change_of_255": int(worst.max())}
    if changed.any():
        rows, cols = numpy.nonzero(changed)
        facts["box"] = [int(cols.min()), int(rows.min()), int(cols.max()) + 1,
                        int(rows.max()) + 1]
    if share < VISIBLE_SHARE:
        facts["note"] = ("under 0.1 % of the pixels change by 3 of 255 or more: "
                         "a viewer will not see it")
    top = max(1.0, float(numpy.percentile(worst, 99.9)), float(worst.max()) * 0.25)
    gain = 255.0 / top
    facts["shown_times"] = round(gain, 1)
    return numpy.clip(gap * gain, 0, 255).astype(numpy.uint8), facts


def _font():
    try:
        return ImageFont.load_default(size=14)
    except TypeError:
        return ImageFont.load_default()


def sheet(rows: list, limit: int = MAX_SIDE):
    """`rows` of [(label, RGB array or None)] as one PIL image, every cell the
    same size, the whole no larger than `limit` a side. A lone unlabelled
    picture is only shrunk when it has to be."""
    cells = [cell for row in rows for cell in row]
    shapes = [c[1].shape for c in cells if c[1] is not None]
    if not shapes:
        raise ValueError("None of the files was found")
    high, wide = max(s[0] for s in shapes), max(s[1] for s in shapes)
    columns = max(len(row) for row in rows)
    labelled = any(label for label, _ in cells)
    band = LABEL if labelled else 0
    scale = min(1.0,
                (limit - GAP * (columns - 1)) / (wide * columns),
                (limit - (band + GAP) * len(rows)) / (high * len(rows)))
    size = (max(1, int(wide * scale)), max(1, int(high * scale)))
    canvas = Image.new("RGB", (size[0] * columns + GAP * (columns - 1),
                               (size[1] + band) * len(rows) + GAP * (len(rows) - 1)),
                       (40, 40, 40))
    pen, font = ImageDraw.Draw(canvas), _font()
    for r, row in enumerate(rows):
        for c, (label, data) in enumerate(row):
            x, y = c * (size[0] + GAP), r * (size[1] + band + GAP)
            if label:
                pen.text((x + 4, y + 2), label, fill=(235, 235, 235), font=font)
            if data is None:
                pen.text((x + 4, y + band + 4), "missing", fill=(255, 90, 90), font=font)
                continue
            picture = Image.fromarray(data)
            if picture.size != (wide, high):
                picture = picture.crop((0, 0, wide, high))
            if scale < 1.0:
                picture = picture.resize(size, Image.LANCZOS)
            canvas.paste(picture, (x, y + band))
    return canvas


def video(frames: list, path: str, fps: float, ffmpeg: str) -> None:
    """PIL images as an MP4 at `path`."""
    target = Path(path)
    if target.suffix.lower() != ".mp4":
        raise ValueError("The clip is written as .mp4")
    if target.exists():     # Ask mode may call this: it replaces nothing
        raise ValueError(f"{path} already exists: give another name")
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="copilot_clip_"))
    try:
        for number, picture in enumerate(frames):
            even = (picture.width // 2 * 2, picture.height // 2 * 2)
            picture.crop((0, 0) + even).save(work / f"f{number:05d}.png",
                                             compress_level=1)
        done = subprocess.run(
            [ffmpeg, "-n", "-loglevel", "error", "-framerate", str(fps),
             "-i", str(work / "f%05d.png"), "-c:v", "libopenh264", "-b:v", "12M",
             "-pix_fmt", "yuv420p", str(target)],
            capture_output=True, text=True, timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode != 0 or not target.is_file():
            raise RuntimeError(f"The video could not be written: {done.stderr[-300:]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
