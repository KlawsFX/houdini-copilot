"""A viewport capture for a Houdini without a window (hython, the evals).

capture_screenshot normally flipbooks the viewer, which needs the UI. Without
one, `capture()` writes what is displayed to a temp file and renders it with
the OpenGL ROP in a short-lived child hython, which is this file run as a
script:

    hython headless_capture.py <sop|lop> <scene file> <image> <frame> <look>

Why a child: in 22.0.368 a second OpenGL ROP render in the same windowless
process crashes it (a segfault in the Vulkan draw code, even with a fresh ROP
and camera each time), and the process here is the one the user's tools talk
to. The child starts from an empty scene, so the user's .hip, its name, its
unsaved state and its node graph are never touched, and nothing is saved.

What is displayed: every displayed object in /obj, its display SOP in world
space. When /obj shows nothing, the display node of /stage (flattened to a
USD file). The child frames it from a three-quarter view, lights /obj
geometry with a key and a fill (the written geometry carries no lights or
materials, only its attributes such as Cd), and puts the picture on a grey
background so dark models still read. Each capture takes about 6-7 seconds.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile

RESOLUTION = (960, 540)
DIRECTION = (1.0, 0.75, 1.0)    # where the camera sits, seen from the subject
TIMEOUT = 90                    # seconds; tool calls give up at about 120
CAMERA_PRIM = "/copilot_capture/camera"
KEY, FILL = 1.0, 0.4            # light intensities for /obj geometry
BACKGROUND = (90, 94, 100)      # empty pixels: dark objects stay visible on it


# ---- In the Houdini the tools talk to --------------------------------------

def _hython() -> str:
    import hou
    name = "hython.exe" if os.name == "nt" else "hython"
    return os.path.join(hou.text.expandString("$HFS"), "bin", name)


def _write_sop(path: str) -> bool:
    """Every displayed object's display geometry, in world space, as one
    file. False when nothing with points is displayed."""
    import hou
    merged = hou.Geometry()
    for node in hou.node("/obj").allSubChildren(recurse_in_locked_nodes=False):
        try:
            if not isinstance(node, hou.ObjNode) or not node.isObjectDisplayed():
                continue
            sop = node.displayNode()
            geo = sop.geometry() if sop is not None else None
            if geo is None or not (geo.intrinsicValue("pointcount")
                                   or geo.intrinsicValue("primitivecount")):
                continue
        except Exception:
            continue                # cameras, lights, nodes with an error
        copy = geo.freeze()
        copy.transform(node.worldTransform())
        merged.merge(copy)
    if not merged.intrinsicValue("pointcount"):
        return False
    merged.saveToFile(path)
    return True


def _write_lop(path: str) -> bool:
    """The stage at /stage's display node, flattened. False when there is none."""
    import hou
    stage_net = hou.node("/stage")
    node = stage_net.displayNode() if stage_net is not None else None
    stage = node.stage() if node is not None else None
    if stage is None or not any(True for _ in stage.Traverse()):
        return False
    stage.Export(path)
    return True


def capture(output_path: str, look: bool = False) -> list[str]:
    """Render what is displayed to `output_path` in a child hython. Returns
    what was set up for the picture; raises RuntimeError when nothing is
    displayed or the render fails."""
    import hou
    folder = os.path.dirname(output_path) or tempfile.gettempdir()
    os.makedirs(folder, exist_ok=True)
    work = tempfile.mkdtemp(prefix="copilot_capture_", dir=folder)
    try:
        scene = os.path.join(work, "scene.bgeo.sc")
        kind = "sop"
        if not _write_sop(scene):
            scene, kind = os.path.join(work, "scene.usd"), "lop"
            if not _write_lop(scene):
                raise RuntimeError(
                    "Nothing is displayed: no object in /obj and no display "
                    "node in /stage shows any geometry.")
        if os.path.exists(output_path):
            os.remove(output_path)
        # A HOME variable moves Houdini's preference folder (see tests/headless.py).
        env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
        try:
            done = subprocess.run(
                [_hython(), os.path.abspath(__file__), kind, scene, output_path,
                 repr(hou.frame()), "1" if look else "0"],
                # No stdin: a child that inherits the bridge's (a pipe in the
                # evals) waited on it until the timeout.
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                errors="replace", timeout=TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"The headless capture took over {TIMEOUT}s.") from None
        applied = [line[8:] for line in done.stdout.splitlines() if line.startswith("applied ")]
        if done.returncode != 0 or not os.path.isfile(output_path):
            tail = (done.stdout + done.stderr).strip()[-400:]
            raise RuntimeError(f"The headless capture failed: {tail}")
        return applied
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- In the child hython ---------------------------------------------------

def _frame_camera(box_min, box_max, aspect: float, aperture: float, focal: float):
    """Position and rotation of a camera that looks at the box from DIRECTION
    and just fits all eight corners in the frame."""
    import hou
    length = math.sqrt(sum(v * v for v in DIRECTION))
    back = [v / length for v in DIRECTION]
    rotate = (-math.degrees(math.asin(back[1])),
              math.degrees(math.atan2(back[0], back[2])), 0.0)
    rows = hou.hmath.buildRotate(*rotate).asTupleOfTuples()
    right, up, toward = (hou.Vector3(rows[i][:3]) for i in range(3))
    center = (hou.Vector3(box_min) + hou.Vector3(box_max)) * 0.5
    tan_x = aperture / 2.0 / focal
    tan_y = tan_x / aspect
    distance = 0.0
    for corner in [(x, y, z) for x in (box_min[0], box_max[0])
                   for y in (box_min[1], box_max[1]) for z in (box_min[2], box_max[2])]:
        offset = hou.Vector3(corner) - center
        depth = offset.dot(toward)          # towards the camera
        distance = max(distance, depth + abs(offset.dot(right)) / tan_x,
                       depth + abs(offset.dot(up)) / tan_y)
    distance = max(distance * 1.08, 1e-3)   # a little margin
    return center + toward * distance, rotate, distance


def _render_sop(scene: str, rop, applied: list) -> None:
    import hou
    obj = hou.node("/obj")
    geo = obj.createNode("geo", "captured")
    geo.createNode("file").parm("file").set(scene)
    box = geo.displayNode().geometry().boundingBox()
    camera = obj.createNode("cam", "capture_camera")
    camera.parmTuple("res").set(RESOLUTION)
    position, rotate, distance = _frame_camera(
        box.minvec(), box.maxvec(), RESOLUTION[0] / RESOLUTION[1],
        camera.evalParm("aperture"), camera.evalParm("focal"))
    camera.parmTuple("t").set(position)
    camera.parmTuple("r").set(rotate)
    camera.parm("near").set(distance * 0.001)
    camera.parm("far").set(distance * 100)
    # The captured file holds no lights: a key from above the camera's left
    # and a soft environment fill.
    key = obj.createNode("hlight", "key")
    key.parm("light_type").set("distant")
    key.parmTuple("r").set((rotate[0] - 35, rotate[1] - 40, 0))
    key.parm("light_intensity").set(KEY)
    fill = obj.createNode("envlight", "fill")
    fill.parm("light_intensity").set(FILL)
    applied.append("key and fill light")
    rop.parm("camera").set(camera.path())


def _render_lop(scene: str, rop, applied: list) -> None:
    import hou
    from pxr import Usd, UsdGeom
    net = hou.node("/stage")
    layer = net.createNode("sublayer")
    layer.parm("filepath1").set(scene)
    stage = layer.stage()
    # Houdini's USD time codes are frame numbers.
    cache = UsdGeom.BBoxCache(Usd.TimeCode(hou.frame()),
                              [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    box = cache.ComputeWorldBound(stage.GetPseudoRoot()).ComputeAlignedRange()
    if box.IsEmpty():
        raise RuntimeError("the stage has no geometry with extent")
    # No lights are added: measured on 22.0.368, the OpenGL ROP draws a stage
    # with its headlight whatever USD lights it holds.
    camera = net.createNode("camera", "capture_camera")
    camera.setInput(0, layer)
    camera.parm("primpath").set(CAMERA_PRIM)
    position, rotate, distance = _frame_camera(
        tuple(box.GetMin()), tuple(box.GetMax()), RESOLUTION[0] / RESOLUTION[1],
        camera.evalParm("horizontalAperture"), camera.evalParm("focalLength"))
    camera.parmTuple("t").set(position)
    camera.parmTuple("r").set(rotate)
    camera.parm("clippingRange1").set(distance * 0.001)
    camera.parm("clippingRange2").set(distance * 100)
    rop.parm("opsource").set("lop")
    rop.parm("loppath").set(camera.path())
    rop.parm("cameraprim").set(CAMERA_PRIM)


def _flatten(rendered: str, image: str) -> None:
    """Save the render as `image` over a grey background: empty pixels are
    transparent black, so a dark model would vanish into them once the alpha
    is dropped (JPEG, and the JPEG the model is sent)."""
    from PIL import Image
    with Image.open(rendered) as picture:
        picture = picture.convert("RGBA")
    flat = Image.new("RGB", picture.size, BACKGROUND)
    flat.paste(picture, mask=picture.getchannel("A"))
    flat.save(image)


def _child(kind: str, scene: str, image: str, frame: float, look: bool) -> None:
    import hou
    try:
        import PIL  # noqa: F401  (ships with Houdini)
        rendered = os.path.join(os.path.dirname(scene), "render.png")
    except ImportError:
        rendered = image            # no background then, but still a picture
    hou.setFrame(frame)
    rop = hou.node("/out").createNode("opengl", "capture")
    rop.parm("tres").set(1)
    rop.parm("res1").set(RESOLUTION[0])
    rop.parm("res2").set(RESOLUTION[1])
    rop.parm("aamode").set("aa4")
    rop.parm("picture").set(rendered.replace("\\", "/"))
    rop.parm("hqlighting").set(1)       # high-quality lighting with shadows,
    rop.parm("shadows").set(1)          # the ROP's defaults, set on purpose
    applied: list = []
    if look:
        rop.parm("ambocclusion").set(1)
        applied.append("ambient occlusion")
    (_render_sop if kind == "sop" else _render_lop)(scene, rop, applied)
    rop.render(frame_range=(frame, frame))
    if rendered != image:
        _flatten(rendered, image)
    for label in applied:
        print("applied " + label)


if __name__ == "__main__":
    _child(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5] == "1")
