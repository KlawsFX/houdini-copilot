"""Read rendered sequences and shots from disk: measure them (picture_checks)
and show them (sheets). Only look_at's clip writes a file."""

from __future__ import annotations

# Built-in
import base64
import glob
import io
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot import batchqueue, jobs
from houdini_copilot_bridge import picture_checks
from houdini_copilot_bridge.dispatcher import register_handler
from houdini_copilot_bridge.handlers.job_handlers import _expand

MOST_FRAMES = 2000
ACROSS = 6                  # frames a row when two or more sequences are shown
THREADS = 6
LINEAR = (".exr", ".hdr", ".rat", ".pic")
WEIGHTS = (0.2126, 0.7152, 0.0722)


def _local(path: str) -> str:
    text = _expand(str(path).strip())
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", text) or text.startswith(("\\\\", "//")):
        raise ValueError(f"{path}: only files on this computer are read")
    return os.path.normpath(os.path.join(hou.getenv("HIP") or "", text))


def _layers(path: str, wanted=("C", "albedo")) -> dict:
    """{name: float array h x w x 3} of the picture's colour and, when it has
    one, albedo. An EXR may hold them as parts or as channels of one part."""
    import numpy
    import OpenImageIO as oiio

    source = oiio.ImageInput.open(path)
    if source is None:
        raise ValueError(f"Cannot read {path}: {oiio.geterror()}")
    found: dict = {}
    try:
        part = 0
        while source.seek_subimage(part, 0):
            spec = source.spec()
            names = list(spec.channelnames)
            title = spec.getattribute("oiio:subimagename") or ""
            picks = {}
            if "albedo" in wanted:
                if title == "albedo":
                    picks["albedo"] = 0
                elif "albedo.R" in names:
                    picks["albedo"] = names.index("albedo.R")
            if "C" not in found and part == 0:
                picks["C"] = 0
            for name, first in picks.items():
                last = min(first + 3, spec.nchannels)
                data = source.read_image(part, 0, first, last, "float")
                data = numpy.asarray(data, dtype=numpy.float32)
                data = data.reshape(spec.height, spec.width, last - first)
                if data.shape[2] < 3:
                    data = numpy.repeat(data[..., :1], 3, axis=2)
                found[name] = numpy.clip(numpy.nan_to_num(data, posinf=1e4), 0, 1e4)
            part += 1
    finally:
        source.close()
    return found


def _to_screen(linear):
    import numpy
    value = numpy.clip(linear, 0.0, 1.0)
    return numpy.where(value <= 0.0031308, value * 12.92,
                       1.055 * value ** (1 / 2.4) - 0.055)


def _to_linear(screen):
    import numpy
    return numpy.where(screen <= 0.04045, screen / 12.92,
                       ((screen + 0.055) / 1.055) ** 2.4)


def _blocks(levels) -> list:
    """Average the picture into COLUMNS x ROWS blocks."""
    import numpy
    high, wide = levels.shape[:2]
    rows = numpy.linspace(0, high, picture_checks.ROWS + 1).astype(int)
    cols = numpy.linspace(0, wide, picture_checks.COLUMNS + 1).astype(int)
    if high < picture_checks.ROWS or wide < picture_checks.COLUMNS:
        raise ValueError(f"A {wide} x {high} picture is too small to check")
    summed = numpy.add.reduceat(numpy.add.reduceat(levels.astype(numpy.float64),
                                                   rows[:-1], 0), cols[:-1], 1)
    area = numpy.outer(numpy.diff(rows), numpy.diff(cols))[..., None]
    return [tuple(block) for block in
            (summed / area).round(3).reshape(-1, 3).tolist()]


def _region(picture, region):
    if not region:
        return picture
    x0, y0, x1, y1 = (int(v) for v in region)
    part = picture[max(0, y0):y1, max(0, x0):x1]
    if not part.size:
        raise ValueError(f"region {region} is outside the picture "
                         f"({picture.shape[1]} x {picture.shape[0]})")
    return part


def _frame(path: str, region) -> tuple:
    """(blocks as shown, mean linear colour of the region, size, share of the
    region clipped to white)."""
    colour = _layers(path, ("C",))["C"]
    linear = path.lower().endswith(LINEAR)
    screen = _to_screen(colour) if linear else colour
    light = colour if linear else _to_linear(colour)
    mean = tuple(float(v) for v in _region(light, region).reshape(-1, 3).mean(axis=0))
    white = float((_region(screen, region).min(axis=2) >= 0.995).mean())
    return _blocks(screen * 255.0), mean, colour.shape[1::-1], white


def _sequence(pattern: str, numbers: list[int], region) -> dict:
    paths = {n: _local(jobs._with_frame(pattern, n)) for n in numbers}
    paths = {n: p for n, p in paths.items() if os.path.isfile(p)}
    with ThreadPoolExecutor(THREADS) as pool:
        read = pool.map(lambda p: _frame(p, region), paths.values())
        return dict(zip(paths, read))


def _check_flicker(*, frames: str, start: int, end: int, approved: str = "",
                   region: list | None = None, fps: float = 24.0) -> dict[str, Any]:
    numbers = list(range(int(start), int(end) + 1))
    if not 3 <= len(numbers) <= MOST_FRAMES:
        raise ValueError(f"Give 3 to {MOST_FRAMES} frames")
    if not jobs._FRAME.search(frames):
        raise ValueError("`frames` needs a frame mark such as ####")
    mine = _sequence(frames, numbers, region)
    if not mine:
        raise ValueError(f"No frames at {_local(jobs._with_frame(frames, numbers[0]))}")
    other = _sequence(approved, numbers, region) if approved else {}
    if approved and not other:
        raise ValueError(f"No approved frames at {approved}")
    blocks = {n: v[0] for n, v in mine.items()}
    report = picture_checks.pops(
        blocks, {n: v[0] for n, v in other.items()} if approved else None)
    wide, high = next(iter(mine.values()))[2]
    report["pops"] = [
        {"frame": frame, "levels_of_255": level,
         "around_pixel": [int((column + 0.5) * wide / picture_checks.COLUMNS),
                          int((row + 0.5) * high / picture_checks.ROWS)]}
        for level, frame, column, row in report["pops"]]
    report.update(picture_checks.oddities(blocks, numbers))
    jumps = picture_checks.steps(
        blocks, {n: v[0] for n, v in other.items()} if approved else None)
    if jumps:
        report["jumps_that_stay"] = [
            {"frame": frame, "levels_of_255": level, "share_of_picture": share,
             "around_pixel": [int((column + 0.5) * wide / picture_checks.COLUMNS),
                              int((row + 0.5) * high / picture_checks.ROWS)]}
            for level, frame, share, column, row in jumps]
    for name, found in (("brightness", mine), ("approved_brightness", other)):
        rhythm = picture_checks.rhythm(
            [sum(w * v for w, v in zip(WEIGHTS, found[n][1])) for n in sorted(found)], fps)
        if rhythm:
            report[name] = rhythm
    for name, found in (("over_time", mine), ("approved_over_time", other)):
        ordered = sorted(found)
        run = picture_checks.over_time(ordered, [found[n][1] for n in ordered],
                                       [found[n][3] for n in ordered])
        if run:
            report[name] = run
    return report


def _shot(number: int, shot: dict) -> dict:
    import numpy

    path = shot.get("file") or ""
    path = _local(path)
    if not os.path.isfile(path):
        raise ValueError(f"No picture at {path}")
    layers = _layers(path)
    colour = layers["C"]
    linear = path.lower().endswith(LINEAR)
    light = colour if linear else _to_linear(colour)
    grey = light @ WEIGHTS
    screen = (_to_screen(light) if linear else colour) @ WEIGHTS * 255.0
    lit = grey[grey > 1e-4]
    dark = light[grey <= numpy.percentile(grey, 20)].mean(axis=0)
    green = max(float(dark[1]), 1e-4)
    row = {"name": shot.get("name") or os.path.basename(path) or f"shot {number}",
           "light": round(float(numpy.median(lit)) if lit.size else 0.0, 5),
           "black": round(float(numpy.percentile(screen, 1)), 1),
           "white": round(float(numpy.percentile(screen, 99)), 1),
           "shadow_rg": round((float(dark[0]) + 1e-4) / (green + 1e-4), 2),
           "shadow_bg": round((float(dark[2]) + 1e-4) / (green + 1e-4), 2)}
    region = shot.get("region")
    if region:
        surface = _region(grey, region)
        row["surface"] = round(float(numpy.median(surface)), 5)
        if "albedo" in layers:
            albedo = _region(layers["albedo"] @ WEIGHTS, region)
            solid = albedo > 0.01
            if solid.any():
                row["light_on_surface"] = round(float(
                    numpy.median(surface[solid] / albedo[solid])), 4)
    return row


def _match_shots(*, shots: list) -> dict[str, Any]:
    if not 2 <= len(shots or []) <= 60:
        raise ValueError("Give 2 to 60 shots: {name, file, region}")
    return picture_checks.match([_shot(i, s) for i, s in enumerate(shots, 1)])


def _existing(pattern: str) -> list:
    """The frame numbers of the files that match a frame pattern."""
    mark = jobs._FRAME.search(pattern)
    name = re.compile(re.escape(pattern[:mark.start()].replace("\\", "/"))
                      + r"(\d+)" + re.escape(pattern[mark.end():].replace("\\", "/")),
                      re.IGNORECASE if os.name == "nt" else 0)
    found = (name.fullmatch(p.replace("\\", "/"))
             for p in glob.glob(jobs._FRAME.sub("*", pattern).replace("[", "[[]")))
    return sorted({int(m.group(1)) for m in found if m})


def _short(path: str) -> str:
    """A cell label: the file name without its frame mark and ending."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return jobs._FRAME.sub("", stem).rstrip("._- ") or stem


def _look(*, files, labels: list | None = None, frames: list | None = None,
          layer: str = "", region: list | None = None, diff: bool = False,
          clip: str = "") -> dict[str, Any]:
    from houdini_copilot_bridge import sheets

    files = [files] if isinstance(files, str) else list(files or ())
    if not 1 <= len(files) <= 8:
        raise ValueError("Give 1 to 8 files")
    if diff and len(files) != 2:
        raise ValueError("`diff` compares two files")
    paths = [_local(f) for f in files]
    names = [str(l) for l in (labels or ())]
    names += [_short(p) for p in paths[len(names):]]
    marked = [bool(jobs._FRAME.search(p)) for p in paths]
    numbers: list = []
    if any(marked):
        if frames:
            end = frames[1] if len(frames) > 1 else frames[0]
            numbers = batchqueue.frame_list(frames[0], end,
                                            frames[2] if len(frames) > 2 else 1)
        else:
            numbers = _existing(paths[marked.index(True)])
        if not numbers:
            raise ValueError(f"No frames at {files[marked.index(True)]}")
    elif frames:
        raise ValueError("`frames` needs a frame mark such as #### in a file")

    at = lambda path, number: path if number is None else jobs._with_frame(path, number)
    seen: dict = {}

    def one(path: str):
        if path not in seen:
            seen[path] = sheets.view(path, layer, region) if os.path.isfile(path) else None
        return seen[path]

    shown = numbers or [None]
    most = 4 if diff else sheets.MAX_CELLS
    if len(shown) > most:
        step = (len(shown) - 1) / (most - 1)
        shown = [shown[round(i * step)] for i in range(most)]
    tag = lambda name, number: name if number is None else f"{name} f{number:g}"

    info: dict = {}
    rows: list = []
    if diff:
        for number in shown:
            pair = [one(at(p, number)) for p in paths]
            if not all(pair):
                raise ValueError(f"A file of the pair is missing: "
                                 f"{[at(p, number) for p in paths]}")
            gap, facts = sheets.difference(pair[0][0], pair[1][0])
            rows.append([(tag(names[0], number), pair[0][0]),
                         (tag(names[1], number), pair[1][0]),
                         (f"difference x{facts['shown_times']:g}", gap)])
            info[tag("difference", number)] = facts
    else:
        if numbers:
            # One row a file, one column a frame, at most ACROSS to a row so
            # the cells stay large enough to see; a lone sequence is a block.
            across = (math.ceil(math.sqrt(len(shown))) if len(paths) == 1
                      else ACROSS)
            grid = [[(at(p, n), tag(names[i], n)) for n in shown[start:start + across]]
                    for start in range(0, len(shown), across)
                    for i, p in enumerate(paths)]
        else:
            cells = [(p, names[i] if len(paths) > 1 else "") for i, p in enumerate(paths)]
            wide = len(cells) if len(cells) <= 3 else math.ceil(math.sqrt(len(cells)))
            grid = [cells[i:i + wide] for i in range(0, len(cells), wide)]
        rows = [[(label, one(path)[0] if one(path) else None) for path, label in row]
                for row in grid]
        for i, path in enumerate(paths):
            entry = one(at(path, shown[0]))
            if entry:
                info[names[i]] = entry[1]
        for i, path in enumerate(paths):
            gone = [n for n in (numbers or [None]) if not os.path.isfile(at(path, n))]
            if gone:
                info.setdefault("missing", {})[names[i]] = (
                    f"{len(gone)} frames, e.g. {gone[:8]}" if numbers else path)
    canvas = sheets.sheet(rows)
    if numbers and len(shown) < len(numbers):
        info["frames_shown"] = [n for n in shown]
        info["frames_total"] = len(numbers)

    if clip:
        if not numbers or len(numbers) < 2:
            raise ValueError("`clip` needs a file with a frame mark and two frames or more")
        if len(numbers) > 600:
            raise ValueError("A clip holds up to 600 frames")
        target = _local(clip)
        pictures = []
        for number in numbers:
            row = [(tag(names[i], number) if len(paths) > 1 else "",
                    sheets.view(at(p, number), layer, region)[0]
                    if os.path.isfile(at(p, number)) else None)
                   for i, p in enumerate(paths)]
            if all(data is None for _, data in row):
                continue
            pictures.append(sheets.sheet([row], limit=1920))
        ffmpeg = os.path.join(hou.text.expandString("$HFS"), "bin",
                              "hffmpeg.exe" if os.name == "nt" else "hffmpeg")
        sheets.video(pictures, target, hou.fps(), ffmpeg)
        info["clip"] = target.replace("\\", "/")

    buffer = io.BytesIO()
    canvas.save(buffer, "JPEG", quality=92)
    return {"image_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
            "mime_type": "image/jpeg", "pictures": info}


register_handler("pictures.look", _look)
register_handler("pictures.check_flicker", _check_flicker)
register_handler("pictures.match_shots", _match_shots)
