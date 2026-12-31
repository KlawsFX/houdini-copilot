"""View modes for a capture: shading (wireframe, xray, solid), several
directions on one labelled contact sheet, and a strip of frames.

capture_screenshot shows one picture from one camera. This file adds what a
modeller checks by turning a thing around: every side at once, the wires, a
see-through pass for parts that sit inside others, and how it moves.

Every picture is an OpenGL ROP render in its own short-lived child hython
(see headless_capture, whose scene writing and scene building are reused):
a second render in the same windowless process crashes 22.0.368, so one view
is one child, and the children run side by side. It is the same path with or
without a Houdini window; it does not read the viewport's own display
settings, so it is a render of what is displayed, not the pane.

    hython look_views.py <job.json>        (the child)

Shading, as the OpenGL ROP's `shadingmode` (verified in 22.0.368):
    shaded / solid / smooth -> smooth       flat -> flat
    wireframe / wire        -> wire         hidden_line -> hidden
    xray                    -> smoothwire with every face 25% opaque, so a
                               part inside another shows through it
Directions are azimuth degrees around +Y from +Z towards +X (the same
convention as setup_look_rig's view_from) and elevation above the horizon.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

TILE = (640, 360)               # one picture of a sheet, before the label band
LABEL = 26                      # height of the label band over each picture
MAX_VIEWS = 12
MAX_FRAMES = 12
DEFAULT_FRAMES = 6
SHEET_WIDTH = 1600              # widest sheet sent back to the model
XRAY_ALPHA = 0.25
TIMEOUT = 90                    # seconds one child may take
WORKERS = 4
LIGHT_BACKGROUND = (232, 233, 236)   # behind x-ray: its dark edges read on it
DARK_BACKGROUND = (34, 36, 40)       # behind wireframe and hidden line: both draw a plain object white
SHADED_BACKGROUND = None             # headless_capture's own grey

# name -> (azimuth, elevation) of the camera seen from the subject
DIRECTIONS = {
    "front": (0.0, 0.0), "back": (180.0, 0.0),
    "right": (90.0, 0.0), "left": (-90.0, 0.0),
    "top": (0.0, 89.9), "bottom": (0.0, -89.9),
    "three_quarter": (35.0, 25.0), "three_quarter_back": (215.0, 25.0),
}
GROUPS = {
    "all": ("front", "right", "back", "left", "top", "three_quarter"),
    "orthos": ("front", "right", "top"),
    "sides": ("front", "right", "back", "left"),
}
SHADINGS = {
    "shaded": "smooth", "solid": "smooth", "smooth": "smooth",
    "flat": "flat", "wireframe": "wire", "wire": "wire",
    "hidden_line": "hidden", "hidden": "hidden", "xray": "smoothwire",
}
DEFAULT_VIEW = "three_quarter"


###### Reading the request

def parse_shading(shading: str) -> tuple[str, str]:
    """(the name asked for, the OpenGL ROP shadingmode)."""
    name = (shading or "shaded").strip().lower().replace("-", "_").replace(" ", "_")
    if name not in SHADINGS:
        raise ValueError(f"Unknown shading {shading!r}. Use one of: "
                         + ", ".join(sorted(set(SHADINGS))) + ".")
    return name, SHADINGS[name]


def _split(spec) -> list[str]:
    if isinstance(spec, str):
        spec = spec.replace(";", ",").split(",")
    return [str(item).strip() for item in (spec or ()) if str(item).strip()]


def parse_views(views) -> list[dict]:
    """A list or comma-separated string of directions into
    [{label, azimuth, elevation}] (azimuth/elevation None: look through the
    scene's own camera). Each item is a name (front, back, left, right, top,
    bottom, three_quarter, three_quarter_back), a group (all, orthos, sides),
    "camera", "turntable:N" (N azimuths round at 20 degrees up), or
    "azimuth:elevation" in degrees. Empty gives one three-quarter view."""
    out: list[dict] = []
    for item in _split(views) or [DEFAULT_VIEW]:
        key = item.lower().replace("-", "_").replace(" ", "_")
        if key in GROUPS:
            names = GROUPS[key]
        elif key in DIRECTIONS or key == "camera":
            names = (key,)
        elif key.startswith("turntable"):
            count = int(key.split(":")[1]) if ":" in key else 8
            count = max(2, min(count, MAX_VIEWS))
            out.extend({"label": f"az {round(360.0 * i / count)}",
                        "azimuth": 360.0 * i / count, "elevation": 20.0}
                       for i in range(count))
            continue
        elif ":" in key:
            try:
                azimuth, elevation = (float(part) for part in key.split(":"))
            except ValueError:
                raise ValueError(f"Cannot read the view {item!r}: use a name, or "
                                 "azimuth:elevation in degrees (for example 30:20).") from None
            out.append({"label": f"az {azimuth:g} el {elevation:g}", "azimuth": azimuth,
                        "elevation": max(-89.9, min(89.9, elevation))})
            continue
        else:
            raise ValueError(
                f"Unknown view {item!r}. Use: {', '.join(DIRECTIONS)}, camera, "
                f"{', '.join(GROUPS)}, turntable:N or azimuth:elevation (30:20).")
        for name in names:
            if name == "camera":
                out.append({"label": "scene camera", "azimuth": None, "elevation": None})
            else:
                azimuth, elevation = DIRECTIONS[name]
                out.append({"label": name.replace("_", " "), "azimuth": azimuth,
                            "elevation": elevation})
    if len(out) > MAX_VIEWS:
        raise ValueError(f"{len(out)} views is more than a sheet holds ({MAX_VIEWS}).")
    return out


def parse_frames(frames, count: int = 0, current: float = 1.0) -> list[float]:
    """Frames of a strip: "1,12,24", or "1-48" (count of them spread across it,
    DEFAULT_FRAMES unless `count` says), or "1-48:8". Empty gives none."""
    if frames is None or (isinstance(frames, str) and not frames.strip()):
        return []
    if isinstance(frames, (list, tuple)):
        listed = [float(value) for value in frames]
    else:
        text = str(frames).strip().replace(" ", "")
        span = re.fullmatch(r"(-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)(?::(\d+))?", text)
        if span:
            low, high = float(span.group(1)), float(span.group(2))
            number = int(span.group(3)) if span.group(3) else (count or DEFAULT_FRAMES)
            number = max(2, min(number, MAX_FRAMES))
            listed = [low + (high - low) * i / (number - 1) for i in range(number)]
        else:
            try:
                listed = [float(value) for value in text.split(",") if value]
            except ValueError:
                raise ValueError(f"Cannot read frames {frames!r}: use 1,12,24 or 1-48 "
                                 "(or 1-48:8 for eight of them).") from None
    if not listed:
        return []
    if len(listed) > MAX_FRAMES:
        raise ValueError(f"{len(listed)} frames is more than a strip holds ({MAX_FRAMES}).")
    return [round(value, 3) for value in listed]


def direction_of(azimuth: float, elevation: float) -> tuple[float, float, float]:
    """Where the camera sits as seen from the subject (not normalised)."""
    az, el = math.radians(azimuth), math.radians(elevation)
    return (math.cos(el) * math.sin(az), math.sin(el), math.cos(el) * math.cos(az))


def columns_for(count: int) -> int:
    if count <= 3:
        return count
    if count == 4:
        return 2
    return 3 if count <= 9 else 4


###### The sheet

def _font(size: int):
    from PIL import ImageFont
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def compose(images: list[str], labels: list[str], output_path: str,
            columns: int = 0) -> tuple[int, int]:
    """Put the pictures on one sheet, each under a label, left to right and
    top to bottom. Returns the sheet's size."""
    from PIL import Image, ImageDraw
    if not images:
        raise ValueError("Nothing to put on a sheet.")
    columns = columns or columns_for(len(images))
    columns = max(1, min(columns, len(images)))
    rows = -(-len(images) // columns)
    width, height = TILE
    sheet = Image.new("RGB", (columns * width, rows * (height + LABEL)), (24, 24, 26))
    draw = ImageDraw.Draw(sheet)
    font = _font(LABEL - 8)
    for index, (path, label) in enumerate(zip(images, labels)):
        x, y = (index % columns) * width, (index // columns) * (height + LABEL)
        with Image.open(path) as picture:
            picture = picture.convert("RGB")
            picture.thumbnail((width, height), Image.LANCZOS)
            sheet.paste(picture, (x + (width - picture.width) // 2,
                                  y + LABEL + (height - picture.height) // 2))
        draw.text((x + 8, y + 4), label, fill=(235, 235, 235), font=font)
        if index % columns:
            draw.line([(x, y), (x, y + height + LABEL)], fill=(70, 70, 74), width=1)
    sheet.save(output_path)
    return sheet.size


def _encode(path: str, width: int = SHEET_WIDTH) -> tuple[str, str]:
    """The picture as JPEG, base64, no wider than `width`."""
    import base64
    import io
    from PIL import Image
    with Image.open(path) as picture:
        picture = picture.convert("RGB")
        if picture.width > width:
            picture = picture.resize(
                (width, max(1, round(picture.height * width / picture.width))), Image.LANCZOS)
        buffer = io.BytesIO()
        picture.save(buffer, format="JPEG", quality=72)
    return base64.b64encode(buffer.getvalue()).decode("ascii"), "image/jpeg"


###### In the Houdini the tools talk to

def _scene_box(kind: str, scene: str, frame: float):
    """The world box of what a scene file holds, as six numbers, or None."""
    try:
        if kind == "sop":
            import hou
            geo = hou.Geometry()
            geo.loadFromFile(scene)
            box = geo.boundingBox()
            return list(box.minvec()) + list(box.maxvec())
        from pxr import Usd, UsdGeom
        stage = Usd.Stage.Open(scene)
        cache = UsdGeom.BBoxCache(Usd.TimeCode(frame), [UsdGeom.Tokens.default_,
                                                         UsdGeom.Tokens.render])
        box = cache.ComputeWorldBound(stage.GetPseudoRoot()).ComputeAlignedBox()
        if box.IsEmpty():
            return None
        return list(box.GetMin()) + list(box.GetMax())
    except Exception:
        return None


def _prepare(work: str, tag: str) -> tuple[dict, list[str]]:
    """Write what is displayed (see headless_capture.capture, which this
    follows) into `work`; returns the job for one picture and what the
    pictures show."""
    import hou
    from houdini_copilot_bridge import headless_capture as hc
    job = {"frame": hou.frame(), "look": True,
           "hip": hou.text.expandString("$HIP"), "job": hou.text.expandString("$JOB")}
    named = hou.node(hc.chosen_camera) if hc.chosen_camera else None
    obj_first = isinstance(named, hou.ObjNode)
    usd_file = os.path.join(work, f"scene_{tag}.usd")
    sop_file = os.path.join(work, f"scene_{tag}.bgeo.sc")
    nested = hc._write_sop(sop_file, work) if obj_first else None
    stage = hc._write_lop(usd_file) if nested is None else None
    if stage is not None:
        job.update(kind="lop", scene=usd_file, camera=stage["camera"])
        shows = "the USD stage at /stage's display node"
    else:
        if nested is None and not obj_first:
            nested = hc._write_sop(sop_file, work)
        if nested is None:
            raise RuntimeError("Nothing is displayed: no display node in /stage and no "
                               "object in /obj shows any geometry.")
        job.update(kind="sop", scene=sop_file, camera=hc._obj_camera(), nested=nested,
                   lights=hc._write_lights(work), materials=hc._write_materials(work))
        shows = "the geometry objects displayed in /obj"
    job["box"] = _scene_box(job["kind"], job["scene"], job["frame"])
    return job, [shows]


def _run(job_file: str, image: str) -> dict:
    from houdini_copilot_bridge import headless_capture as hc
    env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
    try:
        done = subprocess.run(
            [hc._hython(), os.path.abspath(__file__), job_file],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace", timeout=TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(hc.time_limit("One view", TIMEOUT)) from None
    if done.returncode != 0 or not os.path.isfile(image):
        tail = (done.stdout + done.stderr).strip()[-400:]
        raise RuntimeError(f"A view failed: {tail}")
    stats, applied = None, []
    for line in done.stdout.splitlines():
        if line.startswith("stats "):
            try:
                stats = json.loads(line[6:])
            except ValueError:
                pass
        elif line.startswith("applied "):
            applied.append(line[8:])
    return {"stats": stats, "applied": applied}


def capture_views(output_path: str, views="", shading: str = "shaded", frames="",
                  frame_count: int = 0, columns: int = 0) -> dict:
    """Render what is displayed as a labelled contact sheet (or one picture)
    to `output_path`.

    views: directions (see parse_views); empty with no frames is one
        three-quarter view.
    shading: shaded, flat, wireframe, hidden_line or xray.
    frames: a strip of frames in one direction (the first of `views`, else
        three-quarter), framed once so motion shows: "1,12,24" or "1-48".
    """
    import hou
    from houdini_copilot_bridge import headless_capture as hc
    shading_name, mode = parse_shading(shading)
    strip = parse_frames(frames, frame_count, hou.frame())
    chosen = parse_views(views)
    if strip:
        chosen = chosen[:1]
    folder = os.path.dirname(output_path) or tempfile.gettempdir()
    os.makedirs(folder, exist_ok=True)
    work = tempfile.mkdtemp(prefix="copilot_views_", dir=folder)
    start = hou.frame()
    try:
        jobs: list[tuple[str, dict, str]] = []      # label, job, the picture it makes
        shows: list[str] = []
        if strip:
            prepared = []
            try:
                for index, frame in enumerate(strip):
                    hou.setFrame(frame)
                    job, shows = _prepare(work, f"f{index}")
                    prepared.append((frame, job))
            finally:
                hou.setFrame(start)
            boxes = [job["box"] for _, job in prepared if job.get("box")]
            union = ([min(box[i] for box in boxes) for i in range(3)]
                     + [max(box[3 + i] for box in boxes) for i in range(3)]) if boxes else None
            for index, (frame, job) in enumerate(prepared):
                job["box"] = union      # one camera for the strip, or nothing would move
                jobs.append((f"frame {frame:g}", job, os.path.join(work, f"v{index}.png")))
            views_for = [chosen[0]] * len(prepared)
        else:
            job, shows = _prepare(work, "s")
            for index, view in enumerate(chosen):
                jobs.append((view["label"], dict(job), os.path.join(work, f"v{index}.png")))
            views_for = chosen
        files = []
        for index, ((label, job, image), view) in enumerate(zip(jobs, views_for)):
            folder_i = os.path.join(work, f"j{index}")
            os.makedirs(folder_i)
            job.update(image=image, shading=mode, xray=shading_name == "xray",
                       width=TILE[0], height=TILE[1],
                       own_camera=view["azimuth"] is None,
                       direction=(direction_of(view["azimuth"], view["elevation"])
                                  if view["azimuth"] is not None else None),
                       background=(DARK_BACKGROUND if mode in ("wire", "hidden")
                                   else LIGHT_BACKGROUND if mode == "smoothwire"
                                   else SHADED_BACKGROUND))
            path = os.path.join(folder_i, "job.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(job, handle)
            files.append(path)
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(files))) as pool:
            done = list(pool.map(lambda pair: _run(pair[0], pair[1][2]),
                                 zip(files, jobs)))
        labels = [f"{label}  [{shading_name}]" for label, _, _ in jobs]
        images = [image for _, _, image in jobs]
        if len(images) == 1:
            from PIL import Image
            with Image.open(images[0]) as picture:
                picture.convert("RGB").save(output_path)
            size = None
        else:
            size = compose(images, labels, output_path, columns)
        encoded, mime = _encode(output_path)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    entries = []
    for (label, _job, _image), result in zip(jobs, done):
        entry = {"view": label}
        if result["stats"] and "covered" in result["stats"]:
            entry["covered"] = result["stats"]["covered"]
        entries.append(entry)
    result = {
        "success": True, "output_path": output_path, "file_exists": os.path.isfile(output_path),
        "image_base64": encoded, "mime_type": mime, "shading": shading_name,
        "views": entries, "sheet_size": list(size) if size else None,
        "note": ("Each picture is an OpenGL render of " + "; ".join(shows) + ", not the "
                 "viewport and not Karma: no bounced light, reflections or depth of field. "
                 "Every picture is framed to fit what is displayed, so sizes differ between "
                 "views; use `covered` and the numbers from check tools, not the picture, "
                 "for measurements."),
    }
    if shading_name == "xray":
        result["note"] += (" X-ray draws every face 25% opaque with its edges: a part inside "
                           "another shows through it, and two surfaces that cut through each "
                           "other show as crossing lines.")
    if strip:
        result["note"] += " The strip uses one camera for every frame."
    if any(entry.get("covered") == 0 for entry in entries):
        result["note"] = ("A VIEW SHOWS NOTHING: its camera sees none of the scene. "
                          + result["note"])
    return result


###### The child

def _child(job_file: str) -> None:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import headless_capture as hc
    import hou
    with open(job_file, encoding="utf-8") as handle:
        job = json.load(handle)
    work = os.path.dirname(job_file)
    image = job["image"]
    for name in ("hip", "job"):
        if job.get(name):
            hou.putenv(name.upper(), job[name])
    rendered = os.path.join(work, "render.png")
    hou.setFrame(job["frame"])
    hc.WIDTH, hc.HEIGHT = job["width"], job["height"]
    if job.get("background"):
        hc.BACKGROUND = tuple(job["background"])
    applied: list = []
    if job["kind"] == "lop":
        hc._usd_to_scene(job, work, applied)
    if not job.get("own_camera"):
        job["camera"] = None            # frame the subject from `direction`
        hc.DIRECTION = tuple(job["direction"])
        if job.get("box"):
            box = job["box"]
            original = hc._frame_camera
            hc._frame_camera = lambda lo, hi, aspect, aperture, focal: original(
                box[:3], box[3:], aspect, aperture, focal)
    rop = hou.node("/out").createNode("opengl", "capture")
    rop.parm("tres").set(1)
    rop.parm("aamode").set("aa4")
    rop.parm("picture").set(rendered.replace("\\", "/"))
    rop.parm("hqlighting").set(1)
    rop.parm("shadows").set(1)
    rop.parm("ambocclusion").set(1)
    rop.parm("shadingmode").set(job["shading"])
    rop.parm("transparency").set(1)
    rop.parm("wirewidth").set(1.5)
    applied.append("shading " + job["shading"])
    hc._build_scene(job, rop, applied)
    if job.get("xray"):
        geo = hou.node("/obj/captured")
        shown = geo.displayNode()
        wrangle = geo.createNode("attribwrangle", "xray")
        wrangle.setInput(0, shown)
        wrangle.parm("class").set("primitive")
        wrangle.parm("snippet").set(f"f@Alpha = {job.get('alpha', XRAY_ALPHA)};")
        wrangle.setDisplayFlag(True)
        wrangle.setRenderFlag(True)
    rop.render(frame_range=(job["frame"], job["frame"]))
    stats = hc.image_stats(rendered)
    hc._flatten(rendered, image)
    for label in applied:
        print("applied " + label)
    if stats:
        print("stats " + json.dumps(stats))


if __name__ == "__main__":
    _child(sys.argv[1])
