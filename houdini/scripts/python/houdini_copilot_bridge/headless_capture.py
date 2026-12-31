"""A viewport capture for a Houdini without a window (hython, the evals).

capture_screenshot normally flipbooks the viewer, which needs the UI. Without
one, `capture()` writes what is displayed to temp files and renders them with
the OpenGL ROP in a short-lived child hython, which is this file run as a
script:

    hython headless_capture.py <job.json>

Why a child: in 22.0.368 a second OpenGL ROP render in the same windowless
process crashes it (a segfault in the Vulkan draw code, even with a fresh ROP
and camera each time), and the process here is the one the user's tools talk
to. The child starts from an empty scene, so the user's .hip, its name, its
unsaved state and its node graph are never touched, and nothing is saved.

The picture shows the scene as it was set up, as far as OpenGL can:

- Geometry: the display node of /stage when its stage holds geometry a
  render would show (flattened to a USD file, which the child turns into
  polygons), because that is what a render sees. Otherwise, or when the
  camera that was named is an /obj camera, every displayed geometry object
  in /obj, its display SOP in world space.
- Camera: the one named with set_viewport_camera, else the scene's only
  camera (for a stage: the render settings' camera first). With none, or with
  several and none named, a three-quarter view that fits everything.
- Lights: the scene's own, displayed and enabled. With none, a default key
  and fill. Stage lights are rebuilt as object lights, because the OpenGL ROP
  draws a stage with its headlight whatever lights it holds.
- Materials: the nodes of /mat and /shop are copied, so paths into them
  still resolve; a material kept elsewhere is copied on its own. A stage
  material shows as its base colour only.

It is still OpenGL: no bounced light, no reflections of other objects, hard
shadows. The reply says so, and its numbers leave the backdrop out.

Karma is not used: without a window it needs a licence of its own, and it
ends the process when it finds none. Each capture takes about 6-8 seconds.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

WIDTH, HEIGHT = 960, 540
DIRECTION = (1.0, 0.75, 1.0)    # where the camera sits, seen from the subject
TIMEOUT = 90                    # seconds one capture may take
KEY, FILL = 1.0, 0.4            # the default lights' intensities
BACKGROUND = (90, 94, 100)      # empty pixels: dark objects stay visible on it
LIGHT_TYPES = ("hlight", "envlight", "light")
# How OpenGL draws area lights, measured on 22.0.368 through this file's own
# render settings (a ground 7 units under a light, against a point light of
# the same intensity): a normalised grid reads 3.1 times the point light,
# which is the pi a flat emitter gives straight ahead, and a disk reads 4.7
# times dimmer than a grid of the same power. See _for_opengl.
FLAT_ON_AXIS = 3.1
# What stands in for a Karma physical sky's dome, whose colours only Karma
# computes: a fill two stops under the sun that comes with it, blue under a
# high sun and paler under a low one, or a pale grey when the sun is off.
SKY_COLOUR, SKY_LOW, SKY_ALONE = (0.5, 0.68, 1.0), (0.8, 0.78, 0.85), (0.85, 0.9, 1.0)
SKY_FILL = 0.25
DISK_SHORTFALL = 4.7
# Objects whose geometry is a control shape, not scenery.
HELPERS = ("cam", "null", "bone", "rivet", "blend", "sticky", "pathcv", "path", "handle",
           "fetch", "switcher", "microphone", "sound", "stereocamrig", "ambient")
MATERIAL_NETWORKS = ("/mat", "/shop")

# The camera set_viewport_camera named while there was no window: a node
# path (/obj/cam1, a camera LOP) or a USD prim path.
chosen_camera = ""


# ---- In the Houdini the tools talk to --------------------------------------


def time_limit(what: str, seconds: float) -> str:
    """A time limit must not read like a crash: the work was fine, only long."""
    return (f"{what} reached its time limit of {seconds:.0f} s and was ended. This "
            "is not a crash and nothing is wrong with the scene: it is heavy. Start "
            "long renders with start_job, which has no time limit.")

def choose_camera(path: str) -> dict:
    """set_viewport_camera without a window: remember the camera for the
    captures that follow."""
    global chosen_camera
    if not _is_camera(path):
        raise ValueError(
            f"No camera at {path}. Give a camera object's path (/obj/cam1), a camera "
            "LOP's path, or the path of a camera prim on the displayed stage.")
    chosen_camera = path
    return {"success": True, "camera_path": path, "pane_name": None, "viewport_name": None,
            "note": "Houdini has no window here: the next captures look through this camera."}


def _display_stage():
    """The stage at /stage's display node, or None."""
    import hou
    stage_net = hou.node("/stage")
    node = stage_net.displayNode() if stage_net is not None else None
    try:
        return node.stage() if node is not None else None
    except Exception:
        return None                 # the display node has an error


def _stage_camera(path: str) -> str:
    """The camera prim `path` names on the displayed stage, or ""."""
    import hou
    from pxr import UsdGeom
    stage = _display_stage()
    lop = hou.node(path) if path else None
    if lop is not None and lop.parm("primpath") is not None:
        path = lop.evalParm("primpath")         # a camera LOP names its prim
    try:
        prim = stage.GetPrimAtPath(path) if stage is not None and path else None
    except Exception:
        return ""                   # not a prim path at all
    return path if prim and prim.IsA(UsdGeom.Camera) else ""


def _is_camera(path: str) -> bool:
    import hou
    node = hou.node(path)
    if isinstance(node, hou.ObjNode):
        return _kind(node) == "cam"
    return bool(_stage_camera(path))


def _hython() -> str:
    import hou
    name = "hython.exe" if os.name == "nt" else "hython"
    return os.path.join(hou.text.expandString("$HFS"), "bin", name)


def _kind(node) -> str:
    return node.type().name().split("::")[0]


def _objects():
    import hou
    for node in hou.node("/obj").allSubChildren(recurse_in_locked_nodes=False):
        if isinstance(node, hou.ObjNode):
            yield node


def _write_sop(path: str, work: str) -> list[dict] | None:
    """Every displayed object's display geometry, in world space, as one
    file. Returns the materials saved from outside /mat and /shop that the
    geometry uses; None when nothing with points is displayed."""
    import hou
    merged = hou.Geometry()
    carried: dict = {}
    for node in _objects():
        try:
            if not node.isObjectDisplayed() or _kind(node) in LIGHT_TYPES + HELPERS:
                continue
            sop = node.displayNode()
            geo = sop.geometry() if sop is not None else None
            if geo is None or not (geo.intrinsicValue("pointcount")
                                   or geo.intrinsicValue("primitivecount")):
                continue
            copy = geo.freeze()
            copy.transform(node.worldTransform())
            _keep_materials(node, sop, copy, carried, work)
        except Exception:
            continue                # nodes with an error
        merged.merge(copy)
    if not merged.intrinsicValue("pointcount"):
        return None
    merged.saveToFile(path)
    return [saved for saved in carried.values() if saved]


def _keep_materials(node, sop, geo, carried: dict, work: str) -> None:
    """Write on every primitive the material it is drawn with, as a path the
    child can find. A material set on the object is lost when its geometry is
    merged with the others, so it goes on the primitives that have none of
    their own. A material kept outside /mat and /shop (in the object, in an
    asset) is saved on its own and loaded into /mat under a new name."""
    import hou
    parm = node.parm("shop_materialpath")
    fallback = parm.eval() if parm is not None else ""
    count = geo.intrinsicValue("primitivecount")
    if not count:
        return
    if geo.findPrimAttrib("shop_materialpath") is None:
        if not fallback:
            return
        geo.addAttrib(hou.attribType.Prim, "shop_materialpath", "")
        values = [""] * count
    else:
        values = list(geo.primStringAttribValues("shop_materialpath"))
    renamed = {}
    for value in set(values):
        used = value or fallback
        material = (sop.node(used) or node.node(used)) if used else None
        renamed[value] = _carry(material, carried, work) if material is not None else ""
    geo.setPrimStringAttribValues("shop_materialpath", [renamed[value] for value in values])


def _carry(material, carried: dict, work: str) -> str:
    """Where the child will find this material."""
    path = material.path()
    if path.startswith(tuple(root + "/" for root in MATERIAL_NETWORKS)):
        return path                 # /mat and /shop are taken whole
    if path not in carried:
        name = f"captured_{len(carried)}"
        try:
            material.parent().saveItemsToFile([material], os.path.join(work, name + ".cpio"))
            carried[path] = {"file": name + ".cpio", "name": name,
                             "parms": _baked(material, True) + _asset_files(material)}
        except Exception:
            carried[path] = None    # drawn without its material
    saved = carried[path]
    return f"{MATERIAL_NETWORKS[0]}/{saved['name']}" if saved else ""


def _asset_files(material) -> list[dict]:
    """Textures an asset's material reads from the asset itself, by a path
    relative to where the material sits ("opdef:../..?lowres.jpg"): once the
    material is moved that path leads nowhere, so name the asset type."""
    fixes = []
    for node in (material,) + tuple(material.allSubChildren()):
        for parm in node.parms():
            try:
                raw = parm.unexpandedString()
                if not raw.startswith("opdef:.") or "?" not in raw:
                    continue
                target, section = raw[6:].split("?", 1)
                owner = node.node(target)
                fixes.append({"node": material.relativePathTo(node), "parm": parm.name(),
                              "value": f"opdef:{owner.type().nameWithCategory()}?{section}"})
            except Exception:
                continue            # not a string parameter, or no such node
    return fixes


def _baked(root, inside: bool) -> list[dict]:
    """The parameters driven by an expression or by keys, with the value they
    have now: what they read from (a control null, another node's channel) is
    not in the child, where they would evaluate to nothing."""
    nodes = (root,)
    if inside:
        nodes += tuple(root.allSubChildren(recurse_in_locked_nodes=False))
    baked = []
    for node in nodes:
        for parm in node.parms():
            try:
                value = parm.eval() if parm.keyframes() else None
            except Exception:
                continue
            if isinstance(value, (int, float, str)):
                baked.append({"node": root.relativePathTo(node), "parm": parm.name(),
                              "value": value})
    return baked


def _set_parms(root, parms) -> None:
    """In the child: put the saved values on a loaded node."""
    for fix in parms:
        try:
            parm = root.node(fix["node"]).parm(fix["parm"])
            parm.deleteAllKeyframes()
            parm.set(fix["value"])
        except Exception:
            continue                # locked, or gone: the picture is still worth having


def _camera_job(node) -> dict:
    return {"path": node.path(), "xform": node.worldTransform().asTuple(),
            "focal": node.evalParm("focal"), "aperture": node.evalParm("aperture"),
            "res": [node.evalParm("resx"), node.evalParm("resy")],
            "near": node.evalParm("near"), "far": node.evalParm("far"),
            "window": {name: node.evalParm(name) for name in
                       ("projection", "orthowidth", "winx", "winy", "winsizex", "winsizey")
                       if node.parm(name) is not None}}


def _obj_camera() -> dict | None:
    """The camera to look through: the one that was named, else the only one."""
    import hou
    named = hou.node(chosen_camera) if chosen_camera else None
    if named is not None and isinstance(named, hou.ObjNode) and _kind(named) == "cam":
        return _camera_job(named)
    cameras = [node for node in _objects() if _kind(node) == "cam"]
    return _camera_job(cameras[0]) if len(cameras) == 1 else None


def _write_lights(work: str) -> list[dict]:
    """The displayed, enabled light objects, each saved with its parameters,
    and where it is in the world (its parent is not saved with it)."""
    lights = []
    for node in _objects():
        try:
            enabled = node.parm("light_enable")
            if (_kind(node) not in LIGHT_TYPES or not node.isObjectDisplayed()
                    or (enabled is not None and not enabled.eval())):
                continue
            name = f"light{len(lights)}.cpio"
            node.parent().saveItemsToFile([node], os.path.join(work, name))
            lights.append({"file": name, "xform": node.worldTransform().asTuple(),
                           "parms": _baked(node, False)})
        except Exception:
            continue
    return lights


def _write_materials(work: str) -> list[dict]:
    import hou
    saved = []
    for index, path in enumerate(MATERIAL_NETWORKS):
        net = hou.node(path)
        if net is not None and net.children():
            name = f"materials{index}.cpio"
            try:
                net.saveItemsToFile(list(net.children()), os.path.join(work, name))
                saved.append({"file": name, "into": path})
            except Exception:
                pass
    return saved


def _write_lop(path: str) -> dict | None:
    """The stage at /stage's display node, flattened, and its camera. None
    when there is no stage with geometry a render would show (a stage of
    lights only, or with everything hidden, draws nothing)."""
    import hou
    from pxr import Usd, UsdGeom, UsdRender
    stage = _display_stage()
    time = Usd.TimeCode(hou.frame())
    if stage is None or not any(
            (prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer))
            and not _prim_not_rendered(prim, time) and not _is_fog(prim)
            for prim in stage.Traverse()):
        return None
    stage.Export(path)
    cameras = [str(prim.GetPath()) for prim in stage.Traverse() if prim.IsA(UsdGeom.Camera)]
    camera = _stage_camera(chosen_camera)
    if not camera:
        for prim in stage.Traverse():           # what the render would use
            if prim.IsA(UsdRender.Settings):
                targets = UsdRender.Settings(prim).GetCameraRel().GetTargets()
                if targets and str(targets[0]) in cameras:
                    camera = str(targets[0])
                    break
    if not camera and len(cameras) == 1:
        camera = cameras[0]
    return {"camera": camera}


def _obj_shows_geometry() -> bool:
    for node in _objects():
        try:
            if (node.isObjectDisplayed() and _kind(node) not in LIGHT_TYPES + HELPERS
                    and node.displayNode() is not None):
                return True
        except Exception:
            continue
    return False


def capture(output_path: str, look: bool = False) -> tuple[list[str], dict | None]:
    """Render what is displayed to `output_path` in a child hython. Returns
    what the picture shows (network, camera, lights, extras) and its measured
    numbers (see image_stats); raises RuntimeError when nothing is displayed
    or the render fails."""
    import hou
    folder = os.path.dirname(output_path) or tempfile.gettempdir()
    os.makedirs(folder, exist_ok=True)
    work = tempfile.mkdtemp(prefix="copilot_capture_", dir=folder)
    try:
        job = {"image": output_path, "frame": hou.frame(), "look": bool(look),
               "hip": hou.text.expandString("$HIP"), "job": hou.text.expandString("$JOB")}
        # A stage with geometry is what a render sees, so it is drawn even
        # when /obj shows geometry too (often the same, imported into it),
        # unless the camera that was named is an /obj camera.
        named = hou.node(chosen_camera) if chosen_camera else None
        obj_first = isinstance(named, hou.ObjNode)
        usd_file = os.path.join(work, "scene.usd")
        sop_file = os.path.join(work, "scene.bgeo.sc")
        nested = _write_sop(sop_file, work) if obj_first else None
        stage = _write_lop(usd_file) if nested is None else None
        if stage is not None:
            job.update(kind="lop", scene=usd_file, camera=stage["camera"])
            shows = ["the USD stage at /stage's display node"
                     + (" (the objects in /obj are not drawn on their own: only what "
                        "the stage imports is in the picture; name an /obj camera with "
                        "set_viewport_camera to draw /obj instead)"
                        if _obj_shows_geometry() else "")]
        else:
            if nested is None and not obj_first:
                nested = _write_sop(sop_file, work)
            if nested is None:
                raise RuntimeError(
                    "Nothing is displayed: no display node in /stage and no "
                    "object in /obj shows any geometry.")
            job.update(kind="sop", scene=sop_file, camera=_obj_camera(), nested=nested,
                       lights=_write_lights(work), materials=_write_materials(work))
            shows = ["the geometry objects displayed in /obj"
                     + (" (the camera that was named is an /obj camera, so the stage "
                        "is not drawn)" if obj_first and _display_stage() is not None else "")]
        job_file = os.path.join(work, "job.json")
        with open(job_file, "w", encoding="utf-8") as handle:
            json.dump(job, handle)
        if os.path.exists(output_path):
            os.remove(output_path)
        # A HOME variable moves Houdini's preference folder (see tests/headless.py).
        env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
        try:
            done = subprocess.run(
                [_hython(), os.path.abspath(__file__), job_file],
                # No stdin: a child that inherits the bridge's (a pipe in the
                # evals) waited on it until the timeout.
                env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                errors="replace", timeout=TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError(time_limit("The headless capture", TIMEOUT)) from None
        lines = done.stdout.splitlines()
        if done.returncode != 0 or not os.path.isfile(output_path):
            tail = (done.stdout + done.stderr).strip()[-400:]
            raise RuntimeError(f"The headless capture failed: {tail}")
        stats = None
        for line in lines:
            if line.startswith("stats "):
                try:
                    stats = json.loads(line[6:])
                except ValueError:
                    pass
        return shows + [line[8:] for line in lines if line.startswith("applied ")], stats
    finally:
        shutil.rmtree(work, ignore_errors=True)


def image_stats(file_path: str) -> dict | None:
    """Measured numbers for a capture, so exposure is read and not guessed:
    luminance percentiles and the clipped shares on a 0 to 1 display scale,
    and the mean colour. For a picture with transparency they cover only the
    pixels the scene covers, and `covered` is their share of the frame. None
    when the image cannot be read or nothing is in it."""
    try:
        import numpy
        from PIL import Image
        with Image.open(file_path) as img:
            img.thumbnail((480, 480))
            has_alpha = "A" in img.getbands()
            pixels = numpy.asarray(img.convert("RGBA"), dtype=numpy.float32) / 255.0
    except Exception:
        return None
    colour = pixels[..., :3].reshape(-1, 3)
    stats = {}
    if has_alpha:
        solid = pixels[..., 3].reshape(-1) > 0.5
        stats["covered"] = round(float(solid.mean()), 3)
        colour = colour[solid]
    if not len(colour):
        return stats or None
    luminance = colour @ numpy.array([0.2126, 0.7152, 0.0722], dtype=numpy.float32)
    low, median, high = (float(v) for v in numpy.percentile(luminance, (5, 50, 95)))
    stats.update({
        "luminance_p5_p50_p95": [round(low, 3), round(median, 3), round(high, 3)],
        "clipped_black": round(float((luminance <= 0.008).mean()), 3),
        # Any channel at the top: a surface blown to pure red is clipped too.
        "clipped_white": round(float((colour.max(axis=1) >= 0.992).mean()), 3),
        "mean_rgb": [round(float(v), 3) for v in colour.mean(axis=0)],
    })
    return stats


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


def _resolution(aspect: float) -> tuple[int, int]:
    """WIDTH on the long side, in the camera's own shape, within sane bounds."""
    aspect = min(max(aspect, 0.5), 3.0)
    if aspect >= 1:
        return WIDTH, max(2, int(round(WIDTH / aspect / 2)) * 2)
    return max(2, int(round(WIDTH * aspect / 2)) * 2), WIDTH


def _usd_to_scene(job: dict, work: str, applied: list) -> None:
    """Turn the captured stage into what the object render understands:
    polygons with a colour, its lights as object lights, its camera."""
    import hou
    from pxr import Usd, UsdGeom, UsdLux
    obj = hou.node("/obj")
    layer = hou.node("/stage").createNode("sublayer", "captured_stage")
    layer.parm("filepath1").set(job["scene"])
    stage = layer.stage()
    time = Usd.TimeCode(job["frame"])       # Houdini's USD time codes are frames

    loader = obj.createNode("geo", "stage_loader")
    packed = loader.createNode("lopimport")
    packed.parm("loppath").set(layer.path())
    # An instancer brings its instances; its prototypes are not scenery.
    packed.parm("primpattern").set("%type:Boundable - %descendants(%type:PointInstancer)")
    polygons = loader.createNode("unpackusd")
    polygons.setInput(0, packed)
    polygons.parm("output").set("polygons")
    polygons.parm("limititerations").set(0)     # down to polygons, instances included
    last = polygons
    for owner in ("point", "vertex"):           # a display colour, per face
        found = (polygons.geometry().findPointAttrib("Cd") if owner == "point"
                 else polygons.geometry().findVertexAttrib("Cd"))
        if found is not None:
            promote = loader.createNode("attribpromote")
            promote.setInput(0, last)
            promote.setParms({"inname": "Cd", "inclass": owner, "outclass": "primitive"})
            last = promote
    geo = last.geometry().freeze()
    drawable = {"Poly", "Sphere", "Tube", "Circle", "Mesh", "Volume", "VDB", "NURBCurve",
                "BezierCurve", "NURBMesh", "PolySoup"}
    has_path = geo.findPrimAttrib("path") is not None
    paths = geo.primStringAttribValues("path") if has_path else ()
    hidden = {path for path in set(paths) if _not_rendered(stage, path, time)}
    # A fog box is a cube here, and would hide the set.
    hidden |= {path for path in set(paths) - hidden if _is_fog(_usd_prim(stage, path))}
    if any(prim.IsA(UsdGeom.Gprim) and _is_fog(prim) for prim in stage.Traverse()):
        applied.append("NOT in the picture: fog and haze (a volume OpenGL does not draw)")
    if any(prim.GetTypeName() == "KarmaSkyDomeLight" for prim in stage.Traverse()):
        applied.append("the Karma physical sky as a plain fill light (its real colours and "
                       "level are worked out by Karma only)")
    doomed = [prim for index, prim in enumerate(geo.prims())
              if prim.intrinsicValue("typename") not in drawable
              or (has_path and paths[index] in hidden)]
    if doomed:                      # camera and light shapes are not scenery
        geo.deletePrims(doomed)
    if not geo.intrinsicValue("pointcount"):
        raise RuntimeError("The stage holds no visible geometry that can be drawn.")
    read, used = _colour_from_materials(stage, geo)
    if used:
        applied.append("stage materials as their base colour only, no texture or "
                       f"roughness ({read} of {used} gave a colour, the rest are grey)")
    scene = os.path.join(work, "stage.bgeo.sc")
    geo.saveToFile(scene)
    loader.destroy()

    lights, lost = [], []
    for prim in stage.Traverse():
        if not prim.HasAPI(UsdLux.LightAPI):
            continue
        if UsdGeom.Imageable(prim).ComputeVisibility(time) == UsdGeom.Tokens.invisible:
            continue
        light = _object_light(obj, prim, time)
        if light is not None:
            matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(time)
            light.setWorldTransform(hou.Matrix4([list(row) for row in matrix]))
            lights.append(light.path())
        else:
            lost.append(str(prim.GetTypeName()) or "mesh light")
    if lost:
        applied.append(f"NOT in the picture: {len(lost)} light(s) of a kind OpenGL cannot "
                       f"draw ({', '.join(sorted(set(lost)))})")
        job["lights_lost"] = len(lost)
    camera = None
    if job["camera"]:
        prim = stage.GetPrimAtPath(job["camera"])
        usd = UsdGeom.Camera(prim)
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(time)
        wide = usd.GetHorizontalApertureAttr().Get(time) or 20.955
        high = usd.GetVerticalApertureAttr().Get(time) or wide * 9 / 16
        clip = usd.GetClippingRangeAttr().Get(time) or (0.01, 10000.0)
        camera = {"path": job["camera"], "xform": [v for row in matrix for v in row],
                  "focal": usd.GetFocalLengthAttr().Get(time) or 50.0, "aperture": wide,
                  "res": [wide, high], "near": clip[0], "far": clip[1]}
        if usd.GetProjectionAttr().Get(time) == UsdGeom.Tokens.orthographic:
            # USD apertures are in tenths of a scene unit.
            camera["window"] = {"projection": 1, "orthowidth": wide / 10.0}
    job.update(scene=scene, camera=camera, stage_lights=lights)


def _usd_prim(stage, path: str):
    try:
        return stage.GetPrimAtPath(path) or None
    except Exception:
        return None                 # an instance's path is no prim path


def _not_rendered(stage, path: str, time) -> bool:
    prim = _usd_prim(stage, path)
    return prim is not None and _prim_not_rendered(prim, time)


def _is_fog(prim) -> bool:
    """A uniform volume, such as a Karma fog box: geometry that a render
    fills with haze and never shows as a surface."""
    from pxr import UsdGeom
    if prim is None:
        return False
    primvar = UsdGeom.PrimvarsAPI(prim).FindPrimvarWithInheritance("karma:object:volumeuniform")
    try:
        return bool(primvar and primvar.Get())
    except Exception:
        return False


def _prim_not_rendered(prim, time) -> bool:
    """Hidden, or a proxy or guide: a render leaves it out."""
    from pxr import UsdGeom
    shown = UsdGeom.Imageable(prim)
    return (shown.ComputeVisibility(time) == UsdGeom.Tokens.invisible
            or shown.ComputePurpose() in (UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide))


def _base_colour(material):
    """The plain base colour of a USD material, or None (texture-driven, or a
    shader this does not know)."""
    for context in ("mtlx", "kma", ""):
        shader = material.ComputeSurfaceSource(context)[0]
        for name in ("base_color", "diffuseColor", "basecolor", "diffuse_color"):
            socket = shader.GetInput(name) if shader else None
            value = socket.Get() if socket else None
            try:
                if value is not None and len(value) == 3:
                    return tuple(float(v) for v in value)
            except TypeError:
                continue            # a number or a file, not a colour
    return None


def _colour_from_materials(stage, geo) -> tuple[int, int]:
    """A stage material cannot be drawn here: give each primitive the base
    colour of the material bound to it. One with no material keeps the
    stage's display colour. Returns how many of the materials in use gave a
    colour, and how many are in use."""
    import hou
    from pxr import UsdShade
    if geo.findPrimAttrib("path") is None:
        return 0, 0
    paths = geo.primStringAttribValues("path")
    materials: dict[str, tuple | None] = {}
    by_prim: dict[str, tuple | None] = {}
    for path in set(paths):
        prim = _usd_prim(stage, path)
        material = (UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
                    if prim is not None else None)
        if not material:
            by_prim[path] = None
            continue
        key = str(material.GetPath())
        if key not in materials:
            materials[key] = _base_colour(material)
        by_prim[path] = materials[key]
    grey = (0.8, 0.8, 0.8)
    own = geo.findPrimAttrib("Cd")
    old = geo.primFloatAttribValues("Cd") if own is not None and own.size() == 3 else None
    if old is None:
        if own is not None:
            own.destroy()
        geo.addAttrib(hou.attribType.Prim, "Cd", grey)
    values = []
    for index, path in enumerate(paths):
        values.extend(by_prim[path] or (old[index * 3:index * 3 + 3] if old else grey))
    geo.setPrimFloatAttribValues("Cd", values)
    return sum(1 for colour in materials.values() if colour), len(materials)


def _object_light(obj, prim, time):
    """An object light that stands for one USD light, or None for a kind
    that has no counterpart (a geometry or portal light)."""
    from pxr import UsdLux
    api = UsdLux.LightAPI(prim)

    def value(attr, default):
        got = attr.Get(time) if attr else None
        return default if got is None else got

    if prim.GetTypeName() == "KarmaSkyDomeLight":
        # The physical sky's dome computes its colours in Karma. Stand in for
        # it with a sky-blue fill about two stops under its sun.
        from pxr import Gf, UsdGeom
        light = obj.createNode("envlight", prim.GetName())
        colour, level = SKY_ALONE, SKY_FILL
        for sun in prim.GetParent().GetChildren():
            power = value(UsdLux.LightAPI(sun).GetIntensityAttr(), 0.0)
            if (sun.GetTypeName() != "DistantLight" or not power or UsdGeom.Imageable(sun)
                    .ComputeVisibility(time) == UsdGeom.Tokens.invisible):
                continue
            shines = UsdGeom.Xformable(sun).ComputeLocalToWorldTransform(time).TransformDir(
                Gf.Vec3d(0, 0, -1)).GetNormalized()
            high = max(0.0, min(1.0, -shines[1] / 0.5))        # all blue from 30 degrees up
            colour = tuple(SKY_LOW[i] + (SKY_COLOUR[i] - SKY_LOW[i]) * high for i in range(3))
            level = power * SKY_FILL
        light.parmTuple("light_color").set(colour)
        light.parm("light_intensity").set(value(api.GetIntensityAttr(), 1.0) * level)
        light.parm("light_exposure").set(value(api.GetExposureAttr(), 0.0))
        return light
    if prim.GetTypeName().startswith("DomeLight"):  # DomeLight_1 is no DomeLight to IsA
        light = obj.createNode("envlight", prim.GetName())
        texture = value(prim.GetAttribute("inputs:texture:file"), None)
        if texture:
            light.parm("env_map").set(texture.resolvedPath or texture.path)
    else:
        shapes = ((UsdLux.DistantLight, "distant"), (UsdLux.RectLight, "grid"),
                  (UsdLux.DiskLight, "disk"), (UsdLux.SphereLight, "sphere"),
                  (UsdLux.CylinderLight, "tube"))
        shape = next((name for kind, name in shapes if prim.IsA(kind)), None)
        if shape is None:
            return None
        light = obj.createNode("hlight", prim.GetName())
        size = None
        if shape == "grid":
            rect = UsdLux.RectLight(prim)
            size = (value(rect.GetWidthAttr(), 1.0), value(rect.GetHeightAttr(), 1.0))
        elif shape == "disk":
            size = (2 * value(UsdLux.DiskLight(prim).GetRadiusAttr(), 0.5),) * 2
        elif shape == "sphere":
            sphere = UsdLux.SphereLight(prim)
            if value(sphere.GetTreatAsPointAttr(), False):
                shape = "point"
            else:
                size = (2 * value(sphere.GetRadiusAttr(), 0.5),) * 2
        elif shape == "tube":
            tube = UsdLux.CylinderLight(prim)
            size = (value(tube.GetLengthAttr(), 1.0), 2 * value(tube.GetRadiusAttr(), 0.5))
        light.parm("light_type").set(shape)
        if size:
            light.parmTuple("areasize").set(size)
        # USD lights are not normalised unless they say so; object lights are.
        light.parm("normalizearea").set(int(bool(value(api.GetNormalizeAttr(), False))))
        shaping = UsdLux.ShapingAPI(prim)
        cone = value(shaping.GetShapingConeAngleAttr(), 90.0)
        spot = shape != "distant" and cone < 90.0
        if spot:
            soft = value(shaping.GetShapingConeSoftnessAttr(), 0.0)
            light.parm("coneenable").set(1)
            light.parm("coneangle").set(2 * cone)       # USD gives the half angle
            light.parm("conedelta").set(max(2 * cone * soft, 0.5))
            light.parm("coneroll").set(0)               # USD cones do not dim towards the edge
        _for_opengl(light, spot)
    light.parm("light_intensity").set(
        value(api.GetIntensityAttr(), 1.0) * light.evalParm("light_intensity"))
    light.parm("light_exposure").set(value(api.GetExposureAttr(), 0.0))
    colour = tuple(value(api.GetColorAttr(), (1.0, 1.0, 1.0)))
    if value(api.GetEnableColorTemperatureAttr(), False):
        # A light set in kelvin: its colour is multiplied by that of the temperature.
        warmth = UsdLux.BlackbodyTemperatureAsRgb(value(api.GetColorTemperatureAttr(), 6500.0))
        colour = tuple(c * w for c, w in zip(colour, warmth))
    light.parmTuple("light_color").set(colour)
    return light


def _for_opengl(light, spot: bool = False) -> None:
    """Rewrite an area light so OpenGL shows about the power a render would.
    Its intensity is multiplied; set the light's own intensity after this.

    Measured on 22.0.368: OpenGL draws a sphere light some 15 times dimmer
    than the point light it nearly is, draws a tube light as nothing, a disk
    4.7 times dimmer than a grid, scales a light that is not normalised by
    far less than its area, and draws a cone on a point light only. So a
    sphere, a tube and any spot become a point light (the soft shadow edge
    is lost, the power is kept), and every light is drawn normalised with
    its area folded into the intensity."""
    kind = light.parm("light_type")
    shape = kind.evalAsString() if kind is not None else ""
    if shape not in ("grid", "disk", "sphere", "tube"):
        return
    wide, high = light.evalParmTuple("areasize")
    area = {"grid": wide * high, "disk": math.pi * wide * high / 4,
            "sphere": math.pi * wide * high, "tube": math.pi * wide * high}[shape]
    power = 1.0 if light.evalParm("normalizearea") else area
    if spot or shape in ("sphere", "tube"):
        if shape in ("grid", "disk"):
            power *= FLAT_ON_AXIS       # what the flat light gave straight ahead
        kind.set("point")
    elif shape == "disk":
        power *= DISK_SHORTFALL
    light.parm("normalizearea").set(1)
    light.parm("light_intensity").set(light.evalParm("light_intensity") * power)


def _build_scene(job: dict, rop, applied: list) -> None:
    import hou
    obj = hou.node("/obj")
    work = os.path.dirname(job["scene"])
    for saved in job.get("materials", ()):
        try:
            hou.node(saved["into"]).loadItemsFromFile(os.path.join(work, saved["file"]))
        except hou.Error:
            pass                    # the picture is still worth having
    mat = hou.node(MATERIAL_NETWORKS[0])
    for saved in job.get("nested", ()):
        try:
            before = set(mat.children())
            mat.loadItemsFromFile(os.path.join(work, saved["file"]))
            material = next(item for item in mat.children() if item not in before)
            material.setName(saved["name"])
            _set_parms(material, saved.get("parms", ()))
        except (hou.Error, StopIteration):
            pass
    geo = obj.createNode("geo", "captured")
    geo.createNode("file").parm("file").set(job["scene"])
    box = geo.displayNode().geometry().boundingBox()

    lights = list(job.get("stage_lights", ()))
    for saved in job.get("lights", ()):
        try:
            before = set(obj.children())
            obj.loadItemsFromFile(os.path.join(work, saved["file"]))
            node = next(item for item in obj.children() if item not in before)
            node.setInput(0, None)
            _set_parms(node, saved.get("parms", ()))
            node.setWorldTransform(hou.Matrix4(saved["xform"]))
            if _kind(node) == "hlight":
                _for_opengl(node)
            lights.append(node.path())
        except (hou.Error, StopIteration):
            continue

    camera = obj.createNode("cam", "capture_camera")
    shot = job.get("camera")
    if shot:
        camera.setWorldTransform(hou.Matrix4(shot["xform"]))
        camera.parm("focal").set(shot["focal"])
        camera.parm("aperture").set(shot["aperture"])
        camera.parm("near").set(shot["near"])
        camera.parm("far").set(shot["far"])
        for name, value in (shot.get("window") or {}).items():
            camera.parm(name).set(value)
        size = _resolution(shot["res"][0] / max(shot["res"][1], 1e-6))
        applied.append(f"camera {shot['path']}")
    else:
        size = (WIDTH, HEIGHT)
        position, rotate, distance = _frame_camera(
            box.minvec(), box.maxvec(), size[0] / size[1],
            camera.evalParm("aperture"), camera.evalParm("focal"))
        camera.parmTuple("t").set(position)
        camera.parmTuple("r").set(rotate)
        camera.parm("near").set(distance * 0.001)
        camera.parm("far").set(distance * 100)
        applied.append("a three-quarter view of everything displayed (the scene has no "
                       "camera, or several and none was named with set_viewport_camera)")
    if lights:
        applied.append(f"the scene's own lights ({len(lights)})")
    else:
        # Nothing lights the scene: a key from above the camera's left and a
        # soft environment fill.
        key = obj.createNode("hlight", "key")
        key.parm("light_type").set("distant")
        key.setWorldTransform(hou.hmath.buildRotate(-35, -40, 0) * camera.worldTransform())
        key.parm("light_intensity").set(KEY)
        fill = obj.createNode("envlight", "fill")
        fill.parm("light_intensity").set(FILL)
        applied.append("a default key and fill light ("
                       + ("none of the scene's lights can be drawn" if job.get("lights_lost")
                          else "the scene has no lights") + ")")
    camera.parmTuple("res").set(size)
    rop.parm("res1").set(size[0])
    rop.parm("res2").set(size[1])
    rop.parm("camera").set(camera.path())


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


def _child(job_file: str) -> None:
    import hou
    with open(job_file, encoding="utf-8") as handle:
        job = json.load(handle)
    work = os.path.dirname(job_file)
    image = job["image"]
    for name in ("hip", "job"):     # so $HIP/tex/wood.jpg in a material still resolves
        if job.get(name):
            hou.putenv(name.upper(), job[name])
    try:
        import PIL  # noqa: F401  (ships with Houdini)
        rendered = os.path.join(work, "render.png")
    except ImportError:
        rendered = image            # no background then, but still a picture
    hou.setFrame(job["frame"])
    applied: list = []
    if job["kind"] == "lop":
        _usd_to_scene(job, work, applied)
    rop = hou.node("/out").createNode("opengl", "capture")
    rop.parm("tres").set(1)
    rop.parm("aamode").set("aa4")
    rop.parm("picture").set(rendered.replace("\\", "/"))
    rop.parm("hqlighting").set(1)       # high-quality lighting with shadows,
    rop.parm("shadows").set(1)          # the ROP's defaults, set on purpose
    rop.parm("ambocclusion").set(1)     # contact shadows, at no visible cost
    applied.append("ambient occlusion")
    _build_scene(job, rop, applied)
    rop.render(frame_range=(job["frame"], job["frame"]))
    stats = image_stats(rendered)      # before the backdrop goes in
    if rendered != image:
        _flatten(rendered, image)
    for label in applied:
        print("applied " + label)
    if stats:
        print("stats " + json.dumps(stats))


if __name__ == "__main__":
    _child(sys.argv[1])
