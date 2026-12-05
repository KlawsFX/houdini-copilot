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

- Geometry: every displayed object in /obj, its display SOP in world space.
  When /obj shows nothing, the display node of /stage (flattened to a USD
  file, which the child turns into polygons).
- Camera: the one named with set_viewport_camera, else the scene's only
  camera (for a stage: the render settings' camera first). With none, or with
  several and none named, a three-quarter view that fits everything.
- Lights: the scene's own, displayed and enabled. With none, a default key
  and fill. Stage lights are rebuilt as object lights, because the OpenGL ROP
  draws a stage with its headlight whatever lights it holds.
- Materials: the nodes of /mat and /shop are copied, so paths into them
  still resolve. A stage material shows as its base colour only.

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
TIMEOUT = 90                    # seconds; tool calls give up at about 120
KEY, FILL = 1.0, 0.4            # the default lights' intensities
BACKGROUND = (90, 94, 100)      # empty pixels: dark objects stay visible on it
LIGHT_TYPES = ("hlight", "envlight", "light")
MATERIAL_NETWORKS = ("/mat", "/shop")

# The camera set_viewport_camera named while there was no window: a node
# path (/obj/cam1, a camera LOP) or a USD prim path.
chosen_camera = ""


# ---- In the Houdini the tools talk to --------------------------------------

def choose_camera(path: str) -> dict:
    """set_viewport_camera without a window: remember the camera for the
    captures that follow."""
    global chosen_camera
    chosen_camera = path
    return {"success": True, "camera_path": path, "pane_name": None, "viewport_name": None,
            "note": "Houdini has no window here: the next captures look through this camera."}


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
            if not node.isObjectDisplayed() or _kind(node) in LIGHT_TYPES + ("cam",):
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
                             "files": _asset_files(material)}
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


def _camera_job(node) -> dict:
    return {"path": node.path(), "xform": node.worldTransform().asTuple(),
            "focal": node.evalParm("focal"), "aperture": node.evalParm("aperture"),
            "res": [node.evalParm("resx"), node.evalParm("resy")],
            "near": node.evalParm("near"), "far": node.evalParm("far")}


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
            lights.append({"file": name, "xform": node.worldTransform().asTuple()})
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
    when there is no stage with anything in it."""
    import hou
    from pxr import UsdGeom, UsdRender
    stage_net = hou.node("/stage")
    node = stage_net.displayNode() if stage_net is not None else None
    stage = node.stage() if node is not None else None
    if stage is None or not any(True for _ in stage.Traverse()):
        return None
    stage.Export(path)
    cameras = [str(prim.GetPath()) for prim in stage.Traverse() if prim.IsA(UsdGeom.Camera)]
    named = chosen_camera
    lop = hou.node(named) if named else None
    if lop is not None and lop.parm("primpath") is not None:
        named = lop.evalParm("primpath")        # a camera LOP names its prim
    camera = named if named in cameras else ""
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


def capture(output_path: str, look: bool = False) -> list[str]:
    """Render what is displayed to `output_path` in a child hython. Returns
    what the picture shows (camera, lights, extras); raises RuntimeError when
    nothing is displayed or the render fails."""
    import hou
    folder = os.path.dirname(output_path) or tempfile.gettempdir()
    os.makedirs(folder, exist_ok=True)
    work = tempfile.mkdtemp(prefix="copilot_capture_", dir=folder)
    try:
        job = {"image": output_path, "frame": hou.frame(), "look": bool(look),
               "hip": hou.text.expandString("$HIP"), "job": hou.text.expandString("$JOB")}
        scene = os.path.join(work, "scene.bgeo.sc")
        nested = _write_sop(scene, work)
        if nested is not None:
            job.update(kind="sop", scene=scene, camera=_obj_camera(), nested=nested,
                       lights=_write_lights(work), materials=_write_materials(work))
        else:
            scene = os.path.join(work, "scene.usd")
            stage = _write_lop(scene)
            if stage is None:
                raise RuntimeError(
                    "Nothing is displayed: no object in /obj and no display "
                    "node in /stage shows any geometry.")
            job.update(kind="lop", scene=scene, camera=stage["camera"])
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


def _resolution(aspect: float) -> tuple[int, int]:
    """WIDTH on the long side, in the camera's own shape, within sane bounds."""
    aspect = min(max(aspect, 0.5), 3.0)
    if aspect >= 1:
        return WIDTH, max(2, int(round(WIDTH / aspect / 2)) * 2)
    return max(2, int(round(WIDTH * aspect / 2)) * 2), WIDTH


def _usd_to_scene(job: dict, work: str) -> None:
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
    packed.parm("primpattern").set("%type:Boundable")
    polygons = loader.createNode("unpackusd")
    polygons.setInput(0, packed)
    polygons.parm("output").set("polygons")
    geo = polygons.geometry().freeze()
    drawable = {"Poly", "Sphere", "Tube", "Circle", "Mesh", "Volume", "VDB", "NURBCurve",
                "BezierCurve", "NURBMesh", "PolySoup"}
    doomed = [prim for prim in geo.prims() if prim.intrinsicValue("typename") not in drawable]
    if doomed:                      # camera and light shapes are not scenery
        geo.deletePrims(doomed)
    _colour_from_materials(stage, geo)
    scene = os.path.join(work, "stage.bgeo.sc")
    geo.saveToFile(scene)
    loader.destroy()

    lights = []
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
    job.update(scene=scene, camera=camera, stage_lights=lights)


def _colour_from_materials(stage, geo) -> None:
    """A stage material cannot be drawn here: give each primitive the base
    colour of the material bound to it, unless the stage gave it a colour."""
    import hou
    from pxr import UsdShade
    if geo.findPrimAttrib("path") is None or not geo.intrinsicValue("primitivecount"):
        return
    if geo.findPrimAttrib("Cd") or geo.findPointAttrib("Cd") or geo.findVertexAttrib("Cd"):
        return                              # the stage's own display colour
    colours: dict[str, tuple] = {}

    def base_colour(path: str) -> tuple:
        if path not in colours:
            colours[path] = (0.8, 0.8, 0.8)
            prim = stage.GetPrimAtPath(path)
            material = (UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
                        if prim else None)
            shaders = ([material.ComputeSurfaceSource(context)[0]
                        for context in ("mtlx", "kma", "")] if material else [])
            for shader in shaders:
                for name in ("base_color", "diffuseColor", "basecolor", "diffuse_color"):
                    socket = shader.GetInput(name) if shader else None
                    value = socket.Get() if socket else None
                    if value is not None and len(value) == 3:
                        colours[path] = tuple(float(v) for v in value)
                        return colours[path]
        return colours[path]

    paths = geo.primStringAttribValues("path")
    geo.addAttrib(hou.attribType.Prim, "Cd", (0.8, 0.8, 0.8))
    geo.setPrimFloatAttribValues("Cd", [v for path in paths for v in base_colour(path)])


def _object_light(obj, prim, time):
    """An object light that stands for one USD light, or None for a kind
    that has no counterpart (a geometry or portal light)."""
    from pxr import UsdLux
    api = UsdLux.LightAPI(prim)

    def value(attr, default):
        got = attr.Get(time) if attr else None
        return default if got is None else got

    if prim.IsA(UsdLux.DomeLight):
        light = obj.createNode("envlight", prim.GetName())
        texture = UsdLux.DomeLight(prim).GetTextureFileAttr().Get(time)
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
    light.parm("light_intensity").set(value(api.GetIntensityAttr(), 1.0))
    light.parm("light_exposure").set(value(api.GetExposureAttr(), 0.0))
    light.parmTuple("light_color").set(tuple(value(api.GetColorAttr(), (1.0, 1.0, 1.0))))
    return light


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
            for fix in saved.get("files", ()):
                material.node(fix["node"]).parm(fix["parm"]).set(fix["value"])
        except (hou.Error, StopIteration, AttributeError):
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
            node.setWorldTransform(hou.Matrix4(saved["xform"]))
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
        applied.append("a default key and fill light (the scene has no lights)")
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
        _usd_to_scene(job, work)
        applied.append("stage materials as their base colour only")
    rop = hou.node("/out").createNode("opengl", "capture")
    rop.parm("tres").set(1)
    rop.parm("aamode").set("aa4")
    rop.parm("picture").set(rendered.replace("\\", "/"))
    rop.parm("hqlighting").set(1)       # high-quality lighting with shadows,
    rop.parm("shadows").set(1)          # the ROP's defaults, set on purpose
    if job["look"]:
        rop.parm("ambocclusion").set(1)
        applied.append("ambient occlusion")
    _build_scene(job, rop, applied)
    rop.render(frame_range=(job["frame"], job["frame"]))
    if rendered != image:
        _flatten(rendered, image)
    for label in applied:
        print("applied " + label)


if __name__ == "__main__":
    _child(sys.argv[1])
