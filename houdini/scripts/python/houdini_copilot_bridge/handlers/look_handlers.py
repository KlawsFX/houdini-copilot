"""setup_look_rig: the camera, light and ground a realistic shot starts from.

One call measures the subject and builds what a lighter and a camera
operator would set up first: a camera with a lens, height, f-stop and focus
distance that fit the subject's size, a sun and sky (or studio lights) placed
relative to that camera, a ground for the subject to stand on when nothing
holds it up, and on a stage render settings with depth of field and motion
blur on. The numbers come from look_rig; this file reads the scene and makes
nodes, in /stage (Solaris, Karma) or in /obj, whichever the scene is built in.

It reads before it writes: nothing is touched until the subject is found and
the shot is worked out. Every node it makes carries the TAG user data, so a
second call replaces the rig and nothing else, and the user's own lights,
cameras and render settings are left as they are and named in the reply.
"""

from __future__ import annotations

# Built-in
import math
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import headless_capture, look_rig
from houdini_copilot_bridge.dispatcher import register_handler

PREFIX = "look_"
TAG = "houdini_copilot_look_rig"
# Prims an earlier rig left on a stage the display node still carries.
RIG_PRIMS = ("/look/", "/lights/look_", "/cameras/look_")
# Distant light intensities. The Karma physical sky gives its own sun about
# 1.33 when it stands high, so an object-level sun is set to match. A night
# shot is exposed about two stops under a day one, not at the moon's true
# level, which would be a black frame.
SUN, MOON = 1.33, 0.33
# With its sun off, the physical sky alone lights the scene: opened up by
# this many stops, as a photographer does under cloud.
OVERCAST_STOPS = 1.75
SKY_BLUE, NIGHT_BLUE, CLOUD = (0.55, 0.7, 1.0), (0.1, 0.15, 0.3), (0.85, 0.9, 1.0)
KEY = 0.6                       # studio key intensity per square metre of distance
RESOLUTION = (1920, 1080)
FRAMES = 5                      # how many frames of a moving subject are measured
SIDES = (45.0, -45.0, 90.0, -90.0, 135.0, -135.0, 180.0)   # tried when the view is blocked


###### Boxes

def _box(points):
    return ([min(p[i] for p in points) for i in range(3)],
            [max(p[i] for p in points) for i in range(3)])


def _union(boxes):
    boxes = list(boxes)
    return ([min(b[0][i] for b in boxes) for i in range(3)],
            [max(b[1][i] for b in boxes) for i in range(3)])


def _all_flat(boxes) -> bool:
    return all(look_rig.is_flat(tuple(hi[i] - lo[i] for i in range(3))) for lo, hi in boxes)


def _scaled(box, factor: float):
    return [v * factor for v in box[0]], [v * factor for v in box[1]]


def _moved(points, matrix):
    """The world box of points (an n-by-3 array) under a 4x4 row-vector matrix."""
    import numpy
    m = numpy.array(matrix, dtype=numpy.float64).reshape(4, 4)
    world = numpy.asarray(points, dtype=numpy.float64) @ m[:3, :3] + m[3, :3]
    return world.min(axis=0).tolist(), world.max(axis=0).tolist()


def _geo_box(geo, matrix):
    """The world box of a geometry: of its points when it is plain polygons,
    else of its own box's corners (which a rotation makes too big)."""
    try:
        import numpy
        if geo.intrinsicValue("primitivecount") == geo.countPrimType(hou.primType.Polygon):
            points = numpy.frombuffer(geo.pointFloatAttribValuesAsString("P"),
                                      dtype=numpy.float32).reshape(-1, 3)
            return _moved(points, matrix.asTuple())
    except Exception:
        pass
    box = geo.boundingBox()
    lo, hi = box.minvec(), box.maxvec()
    return _box([tuple(hou.Vector3(x, y, z) * matrix) for x in (lo[0], hi[0])
                 for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


def _frames() -> list[float]:
    """Frames spread over the playbar range."""
    try:
        first, last = (hou.hscriptExpression("$RFSTART"), hou.hscriptExpression("$RFEND"))
    except Exception:
        first = last = hou.frame()
    if last <= first:
        return [hou.frame()]
    return [first + (last - first) * i / (FRAMES - 1.0) for i in range(FRAMES)]


def _over_time(now, boxes_at) -> tuple[Any, list | None]:
    """The subject's box over the frame range, and that range when the
    subject leaves the box it has now. boxes_at(frame) -> box."""
    frames = _frames()
    if len(frames) < 2:
        return now, None
    try:
        whole = _union([now] + [boxes_at(frame) for frame in frames])
    except Exception:
        return now, None
    size = max(max(now[1][i] - now[0][i] for i in range(3)), 1e-6)
    grown = max((whole[1][i] - whole[0][i]) - (now[1][i] - now[0][i]) for i in range(3))
    if grown <= 0.1 * size:
        return now, None
    return whole, [round(frames[0], 2), round(frames[-1], 2)]


###### Rays

class _Caster:
    """Rays against what the scene shows. Positions and distances are in
    metres. The subject's own surfaces are passed through, unless it is its
    own ground (a terrain), and so is what a render does not show."""

    def __init__(self, unit: float):
        self.unit = unit
        self.parts = []
        self.through_subject = True

    def add(self, geo, matrix, is_subject) -> None:
        """is_subject(prim number): True, False, or None for a prim to ignore."""
        self.parts.append((geo, matrix, matrix.inverted(), is_subject))

    def hits(self, origin, direction, first: bool = True) -> list[float]:
        """How far along the direction the ray meets the scene, nearest first."""
        start = hou.Vector3(origin) * (1.0 / self.unit)
        step = hou.Vector3(direction).normalized()
        found = []
        for geo, matrix, inverse, is_subject in self.parts:
            at = start * inverse
            along = (start + step) * inverse - at
            if along.length() < 1e-12:
                continue
            # Past each surface by a hair, in the object's own units.
            gap = along.length() * max(1e-3, 1e-5 * start.length())
            for _ in range(64):
                where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
                try:
                    prim = geo.intersect(at, along, where, normal, uvw, min_hit=gap)
                except hou.Error:
                    break
                if prim < 0:
                    break
                kind = is_subject(prim)
                if kind is False or (kind is True and not self.through_subject):
                    found.append(((where * matrix) - start).length() * self.unit)
                    if first:
                        break
                at = where
        return sorted(found)

    def below(self, x: float, z: float, top: float) -> list[float]:
        """The heights of the surfaces under (x, z), from `top` down."""
        return [top - distance for distance in self.hits((x, top, z), (0.0, -1.0, 0.0), False)]

    def free(self, origin, direction) -> float | None:
        """How far the way is clear from origin along direction."""
        found = self.hits(origin, direction)
        return found[0] if found else None

    def blocked(self, origin, target) -> bool:
        offset = hou.Vector3(target) - hou.Vector3(origin)
        clear = self.free(origin, offset)
        return clear is not None and clear < offset.length() * 0.98


def _polygons(geo):
    """The geometry with packed pieces opened, so rays meet them."""
    try:
        if geo.intrinsicValue("primitivecount") != geo.countPrimType(hou.primType.Polygon):
            opened = hou.Geometry()
            hou.sopNodeTypeCategory().nodeVerb("unpack").execute(opened, [geo])
            return opened
    except Exception:
        pass
    return geo


###### Reading /obj

def _is_rig(node) -> bool:
    return node.userData(TAG) is not None


def _scenery(node) -> bool:
    return not _is_rig(node) and headless_capture._kind(node) not in (
        headless_capture.LIGHT_TYPES + headless_capture.HELPERS)


def _shown_geometry(node):
    try:
        geo = node.displayNode().geometry()
        return geo if geo.intrinsicValue("pointcount") else None
    except Exception:
        return None


def _obj_subject(path: str) -> list:
    """(object, SOP) pairs a subject path stands for: one object, one SOP,
    or every geometry object under a subnet."""
    node = hou.node(path)
    if node is None:
        raise ValueError(f"No node at {path}: give the subject as an object or SOP path.")
    if isinstance(node, hou.SopNode):
        owner = node
        while owner is not None and not isinstance(owner, hou.ObjNode):
            owner = owner.parent()
        if owner is None or not node.geometry().intrinsicValue("pointcount"):
            raise ValueError(f"{path} has no geometry to frame.")
        return [(owner, node)]
    found = [(child, child.displayNode()) for child in (node,) + tuple(node.allSubChildren())
             if isinstance(child, hou.ObjNode) and _scenery(child)
             and _shown_geometry(child) is not None]
    if not found:
        raise ValueError(f"{path} has no geometry to frame.")
    return found


def _read_obj(subject: str) -> dict | None:
    unit = 1.0 / (hou.scaleFromMKS("m1") or 1.0)
    shown = {}
    for node in headless_capture._objects():
        if node.isObjectDisplayed() and _scenery(node):
            geo = _shown_geometry(node)
            if geo is not None:
                shown[node.path()] = (node, geo)
    notes = []
    if subject:
        pairs = [pair for path in subject.replace(",", " ").split() for pair in _obj_subject(path)]
        hidden = sorted({node.path() for node, _ in pairs if not node.isObjectDisplayed()})
        if hidden:
            notes.append("The subject is hidden and will not render: " + ", ".join(hidden) + ".")
        guessed = False
    elif not shown:
        return None
    else:
        boxes = {path: _geo_box(geo, node.worldTransform()) for path, (node, geo) in shown.items()}
        names = look_rig.guess_subject(boxes)
        pairs = [(shown[name][0], shown[name][0].displayNode()) for name in names]
        guessed = True
    if not shown and not pairs:
        return None

    def box_at(frame=None):
        if frame is None:
            return _union(_geo_box(sop.geometry(), node.worldTransform()) for node, sop in pairs)
        return _union(_geo_box(sop.geometryAtFrame(frame),
                               node.worldTransformAtTime(hou.frameToTime(frame)))
                      for node, sop in pairs)

    now, moving = box_at(), None
    if any(node.isTimeDependent() or sop.isTimeDependent() for node, sop in pairs):
        now, moving = _over_time(now, box_at)
    mine = {node.path() for node, _ in pairs}
    flat = _all_flat(_geo_box(sop.geometry(), node.worldTransform()) for node, sop in pairs)
    caster = _Caster(unit)
    for path, (node, geo) in shown.items():
        caster.add(_polygons(geo), node.worldTransform(), lambda prim, kind=path in mine: kind)
    everything = [_geo_box(geo, node.worldTransform()) for node, geo in shown.values()] + [now]
    others = [node for node in headless_capture._objects() if not _is_rig(node)]
    return {
        "context": "obj", "unit": unit, "notes": notes, "guessed": guessed, "moving": moving,
        "flat": flat,
        "subject": _scaled(now, unit), "scene": _scaled(_union(everything), unit),
        "subject_names": sorted(mine), "caster": caster,
        "lights": sorted(node.path() for node in others if node.isObjectDisplayed()
                         and headless_capture._kind(node) in headless_capture.LIGHT_TYPES),
        "cameras": sorted(node.path() for node in others
                          if headless_capture._kind(node) == "cam"),
        "settings": [],
    }


###### Reading a stage

def _stage_base(stage_net):
    """The node the rig goes after: the display node, or the node an earlier
    rig was built after."""
    node = stage_net.displayNode()
    while node is not None and _is_rig(node):
        node = node.inputs()[0] if node.inputs() else None
    return node


def _read_stage(base, subject: str) -> dict | None:
    from pxr import Usd, UsdGeom, UsdLux, UsdRender
    stage = base.stage()
    time = Usd.TimeCode(hou.frame())
    # A rig further up the chain, under nodes added since: its prims are not the scene's.
    old_rig = any(_is_rig(node) for node in base.parent().children())

    def from_rig(path: str) -> bool:
        return old_rig and (path + "/").startswith(RIG_PRIMS)

    def prim_box(prim, at, bounds, transforms):
        if prim.IsA(UsdGeom.PointBased):
            points = UsdGeom.PointBased(prim).GetPointsAttr().Get(at)
            if points is not None and len(points):
                return _moved(points, transforms.GetLocalToWorldTransform(prim))
        box = bounds.ComputeWorldBound(prim).ComputeAlignedRange()
        return None if box.IsEmpty() else (list(box.GetMin()), list(box.GetMax()))

    def caches(at):
        return (UsdGeom.BBoxCache(at, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]),
                UsdGeom.XformCache(at))

    bounds, transforms = caches(time)
    drawn, boxes, ignored = {}, {}, set()
    for prim in stage.Traverse():
        if not (prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer)):
            continue
        path = str(prim.GetPath())
        if (from_rig(path) or headless_capture._prim_not_rendered(prim, time)
                or headless_capture._is_fog(prim)):
            ignored.add(path)
            continue
        box = prim_box(prim, time, bounds, transforms)
        if box is not None:
            drawn[path], boxes[path] = prim, box
    if not boxes:
        return None
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y:
        raise ValueError(
            "The stage is Z-up, and the look rig only builds for Y-up stages: a camera and "
            "a sun placed for Y-up would point the wrong way. Build the camera and lights "
            "by hand here, or bring the scene in Y-up.")
    unit = UsdGeom.GetStageMetersPerUnit(stage) or 1.0

    notes = []
    if subject:
        roots = subject.replace(",", " ").split()
        names = []
        for root in roots:
            under = [path for path in boxes if path == root or path.startswith(root + "/")]
            if not root.startswith("/") or not stage.GetPrimAtPath(root) or not under:
                raise ValueError(f"No geometry at the prim path {root} on the displayed stage.")
            names += under
        guessed = False
    else:
        roots = names = look_rig.guess_subject(boxes)
        guessed = True

    def box_at(frame):
        at = Usd.TimeCode(frame)
        cache = caches(at)
        found = [prim_box(drawn[name], at, *cache) for name in names]
        return _union(box for box in found if box is not None)

    now = _union(boxes[name] for name in names)
    now, moving = _over_time(now, box_at)
    if base.isTimeDependent() and moving is None:
        notes.append("The stage's nodes are animated: the rig fits frame "
                     f"{hou.frame():g} only.")

    caster = _Caster(unit)
    with hou.undos.disabler():
        loader = hou.node("/obj").createNode("geo", PREFIX + "probe")
        try:
            packed = loader.createNode("lopimport")
            _set(packed, {"loppath": base.path(),
                          "primpattern": "%type:Boundable - %descendants(%type:PointInstancer)"})
            polygons = loader.createNode("unpackusd")
            polygons.setInput(0, packed)
            _set(polygons, {"output": "polygons", "limititerations": 0})
            geo = polygons.geometry().freeze()
            paths = geo.primStringAttribValues("path") if geo.findPrimAttrib("path") else ()
            kinds: dict[str, Any] = {}

            def is_subject(prim: int):
                path = paths[prim] if prim < len(paths) else ""
                if path not in kinds:
                    inside = lambda root: path == root or path.startswith(root + "/")  # noqa: E731
                    kinds[path] = None if any(inside(root) for root in ignored) else any(
                        inside(root) for root in roots)
                return kinds[path]

            caster.add(geo, hou.hmath.identityTransform(), is_subject)
        except Exception:
            notes.append("The stage could not be turned into polygons to look for the ground "
                         "and for what blocks the view: both went unchecked.")
        finally:
            loader.destroy()

    def paths_of(test) -> list[str]:
        return sorted(str(prim.GetPath()) for prim in stage.Traverse()
                      if test(prim) and not from_rig(str(prim.GetPath())))

    return {
        "context": "solaris", "unit": unit, "notes": notes, "guessed": guessed,
        "moving": moving, "base": base, "flat": _all_flat(boxes[name] for name in names),
        "subject": _scaled(now, unit), "scene": _scaled(_union(boxes.values()), unit),
        "subject_names": sorted(roots), "caster": caster,
        "lights": paths_of(lambda prim: prim.HasAPI(UsdLux.LightAPI)
                           and UsdGeom.Imageable(prim).ComputeVisibility(time)
                           != UsdGeom.Tokens.invisible),
        "cameras": paths_of(lambda prim: prim.IsA(UsdGeom.Camera)),
        "settings": paths_of(lambda prim: prim.IsA(UsdRender.Settings)),
    }


###### Making nodes

def _set(node, values: dict) -> None:
    for name, value in values.items():
        target = node.parmTuple(name) if isinstance(value, (tuple, list)) else node.parm(name)
        if target is None:
            raise hou.OperationFailed(f"{node.type().name()} has no parameter {name}")
        target.set(value)


def _clear_rigs() -> None:
    """Remove what an earlier call made, in both contexts, and nothing else."""
    stage_net = hou.node("/stage")
    if stage_net is not None:
        doomed = [node for node in stage_net.children() if _is_rig(node)]
        if doomed:
            base = _stage_base(stage_net)
            if base is not None:
                base.setDisplayFlag(True)
            for node in doomed:             # nodes added after the rig keep their input
                before = node
                while before is not None and _is_rig(before):
                    before = before.inputs()[0] if before.inputs() else None
                for link in node.outputConnections():
                    if not _is_rig(link.outputNode()):
                        link.outputNode().setInput(link.inputIndex(), before)
            for node in doomed:
                node.destroy()
    for node in hou.node("/obj").children():
        if _is_rig(node):
            node.destroy()


def _ground_size(camera: dict) -> float:
    return max(camera["radius"] * 40.0, camera["distance"] * 6.0, 4.0)


def _times(values, factor: float):
    return tuple(v * factor for v in values)


def _obj_rig(plan: dict, made: list, lights: list) -> None:
    obj = hou.node("/obj")
    camera, lighting, per_metre = plan["camera"], plan["lighting"], 1.0 / plan["unit"]

    def add(kind, name, values):
        node = obj.createNode(kind, PREFIX + name)
        node.setUserData(TAG, "1")
        made.append(node)
        _set(node, values)
        node.moveToGoodPosition()
        return node

    def light(node_type, name, values, **told):
        node = add(node_type, name, values)
        lights.append({"node": node.path(), "intensity": round(values["light_intensity"], 4),
                       "exposure_stops": values.get("light_exposure", 0.0), **told})

    if plan["ground_y"] is not None:
        size = _ground_size(camera) * per_metre
        ground = add("geo", "ground", {"t": (camera["target"][0] * per_metre,
                                             plan["ground_y"] * per_metre,
                                             camera["target"][2] * per_metre)})
        _set(ground.createNode("grid", "ground"), {"size": (size, size), "rows": 2, "cols": 2})
    add("cam", "cam", {
        "t": _times(camera["position"], per_metre), "r": camera["rotate"],
        "focal": camera["focal"], "aperture": camera["sensor"], "res": RESOLUTION,
        "fstop": camera["fstop"], "focus": camera["focus"] * per_metre,
        "near": camera["near"] * per_metre, "far": camera["far"] * per_metre, "shutter": 0.5})
    if lighting is None:
        return
    recipe = look_rig.LIGHTING[lighting]
    if lighting == "studio":
        for lamp in plan["studio"]:
            side = lamp["size"] * per_metre
            light("hlight", lamp["name"], {
                "light_type": "grid", "areasize": (side, side),
                "t": _times(lamp["position"], per_metre), "r": lamp["rotate"],
                "light_intensity": KEY * (lamp["distance"] * per_metre) ** 2,
                "light_exposure": lamp["stops"]},
                kind=lamp["name"], size_m=round(lamp["size"], 3),
                distance_m=round(lamp["distance"], 3))
        light("envlight", "ambient", {"light_intensity": 0.05}, kind="ambient")
    elif lighting == "overcast":
        light("envlight", "sky", {"light_intensity": 1.0, "light_color": CLOUD}, kind="sky")
    else:
        night = lighting == "night"
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        power = MOON if night else SUN
        light("hlight", "moon" if night else "sun", {
            "light_type": "distant", "r": look_rig.aim(tuple(-v for v in towards)),
            "light_intensity": power,
            "light_color": (0.6, 0.7, 1.0) if night else look_rig.sun_colour(recipe["altitude"])},
            kind="moon" if night else "sun")
        light("envlight", "sky", {"light_intensity": power / 2.0 ** recipe["fill_stops"],
                                  "light_color": NIGHT_BLUE if night else SKY_BLUE}, kind="sky")


def _stage_rig(plan: dict, made: list, lights: list) -> None:
    base = plan["base"]
    stage_net = base.parent()
    camera, lighting, per_metre = plan["camera"], plan["lighting"], 1.0 / plan["unit"]
    intensity, exposure = "xn__inputsintensity_i0a", "xn__inputsexposure_vya"
    warmth = {"xn__inputsenableColorTemperature_omb": 1}

    def add(kind, name, values):
        node = stage_net.createNode(kind, PREFIX + name)
        node.setUserData(TAG, "1")
        node.setInput(0, made[-1] if made else base)
        made.append(node)
        _set(node, values)
        node.moveToGoodPosition()
        return node

    def light(node_type, name, values, **told):
        node = add(node_type, name, values)
        lights.append({"node": node.path(), "prim": values["primpath"],
                       "intensity": round(values.get(intensity, 1.0), 4),
                       "exposure_stops": values.get(exposure, 0.0), **told})
        return node

    if plan["ground_y"] is not None:
        size = _ground_size(camera) * per_metre
        thick = size * 0.002
        add("cube", "ground", {
            "primpath": "/look/ground", "size": 1.0, "s": (size, thick, size),
            "t": (camera["target"][0] * per_metre, plan["ground_y"] * per_metre - thick / 2.0,
                  camera["target"][2] * per_metre)})
    add("camera", "cam", {
        "primpath": "/cameras/look_cam", "t": _times(camera["position"], per_metre),
        "r": camera["rotate"],
        "focalLength": camera["focal"], "horizontalAperture": camera["sensor"],
        "aspectratiox": 16.0, "aspectratioy": 9.0,
        "fStop": camera["fstop"], "focusDistance": camera["focus"] * per_metre,
        "clippingRange1": camera["near"] * per_metre, "clippingRange2": camera["far"] * per_metre,
        "xn__shutteropen_0ta": -0.25, "xn__shutterclose_nva": 0.25})
    recipe = look_rig.LIGHTING[lighting] if lighting else None
    if lighting == "studio":
        for lamp in plan["studio"]:
            side = lamp["size"] * per_metre
            light("light", lamp["name"], {
                "primpath": "/lights/look_" + lamp["name"], "lighttype": "UsdLuxRectLight",
                "xn__inputswidth_zta": side, "xn__inputsheight_mva": side,
                "xn__inputsnormalize_i0a": 1, "t": _times(lamp["position"], per_metre),
                "r": lamp["rotate"],
                intensity: KEY * (lamp["distance"] * per_metre) ** 2, exposure: lamp["stops"]},
                kind=lamp["name"], size_m=round(lamp["size"], 3),
                distance_m=round(lamp["distance"], 3))
        light("domelight", "ambient", {"primpath": "/lights/look_ambient", intensity: 0.05},
              kind="ambient")
    elif lighting == "night":
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        light("distantlight", "moon", {
            "primpath": "/lights/look_moon", intensity: MOON,
            "r": look_rig.aim(tuple(-v for v in towards)),
            "xn__inputscolorTemperature_wcb": 9000.0, **warmth}, kind="moon")
        light("domelight", "sky", {
            "primpath": "/lights/look_sky", intensity: MOON / 2.0 ** recipe["fill_stops"],
            "xn__inputscolorTemperature_wcb": 12000.0, **warmth}, kind="sky")
    elif lighting is not None:
        sky = {"primpath": "/lights/look_sky"}
        stops = 0.0
        if lighting == "overcast":
            stops = OVERCAST_STOPS
            sky.update(enablesun=0, exposure=stops)
        else:
            sky.update(solar_altitude=recipe["altitude"], solar_azimuth=camera["sun_azimuth"])
        node = light("karmaphysicalsky", "sky", sky,
                     kind="physical sky" + ("" if lighting == "overcast" else " and its sun"))
        if lighting != "overcast":
            # The sky dims its sun as it sinks, as the real one does, and a
            # photographer opens up to match: expose the low sun like a high one.
            from pxr import UsdLux
            suns = [UsdLux.LightAPI(prim).GetIntensityAttr().Get()
                    for prim in node.stage().Traverse() if prim.GetTypeName() == "DistantLight"
                    and str(prim.GetPath()).startswith("/lights/look_sky")]
            if suns and suns[0]:
                lights[-1]["intensity"] = round(suns[0], 4)
                if suns[0] < SUN:
                    stops = round(math.log2(SUN / suns[0]), 2)
                    node.parm("exposure").set(stops)
        lights[-1]["exposure_stops"] = stops
    if plan["haze"]:
        lo, hi = _union([plan["scene"], (camera["position"], camera["position"])])
        add("karmafogbox", "haze", {
            "primpath": "/look/haze", "phase": 0.5,
            # Per metre, so per scene unit it is thinner on a stage in centimetres.
            "density": plan["haze"] * plan["unit"],
            "scale": max(hi[i] - lo[i] for i in range(3)) * 1.2 * per_metre,
            "t": tuple((lo[i] + hi[i]) / 2.0 * per_metre for i in range(3))})
    if not plan["settings"]:
        add("karmarendersettings", "render", {
            "camera": "/cameras/look_cam", "resolutionx": RESOLUTION[0],
            "enabledof": 1, "enablemblur": 1})
    made[-1].setDisplayFlag(True)


###### workflow.setup_look_rig

def _plan(read: dict, shot: str, lighting: str, view_from: float, sun_side: str,
          ground: str) -> dict:
    """Work the shot out from what was read. Touches nothing."""
    lo, hi = read["subject"]
    size = tuple(hi[i] - lo[i] for i in range(3))
    caster: _Caster = read["caster"]
    notes = read["notes"]
    # A terrain is its own ground. A row of houses is as wide and low, and is not.
    terrain = look_rig.is_terrain(size) and read["flat"]
    caster.through_subject = not terrain

    # What the subject stands on: look down from inside it, at five places.
    middle = lo[1] + 0.5 * size[1]
    spots = [(lo[0] + size[0] * a, lo[2] + size[2] * b)
             for a, b in ((0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))]
    gaps = []
    for x, z in spots:
        under = caster.below(x, z, middle)
        gaps.append(lo[1] - max(under) if under else None)
    standing = "ground" if terrain else look_rig.stands_on(gaps, size[1], lo[1])
    airborne = standing == "air"
    add_ground = ground == "yes" or (ground == "auto" and standing == "nothing")
    ground_y = None
    if add_ground:
        # A hair under a floor that is already there, so the two do not flicker.
        ground_y = lo[1] - (max(1e-3, 1e-3 * size[1]) if standing == "ground" else 0.0)

    top = read["scene"][1][1] + 1.0

    def ground_at(x: float, z: float):
        heights = caster.below(x, z, top)
        if ground_y is not None:
            heights.append(ground_y)
        if not heights:
            return None
        # A terrain is stood on; otherwise the ground is the surface nearest
        # the subject's base, not a roof or a canopy over the camera.
        return max(heights) if terrain else min(heights, key=lambda y: abs(y - lo[1]))

    chosen_shot = look_rig.pick_shot(size) if shot == "auto" else shot

    def place(side: float, **more):
        return look_rig.place_camera(lo, hi, chosen_shot, side, scene=read["scene"],
                                     ground_at=None if airborne else ground_at,
                                     airborne=airborne, **more)

    def blocked(camera: dict) -> int:
        flo, fhi, _ = look_rig.framed_box(lo, hi, chosen_shot)
        points = look_rig.sight_points(flo, fhi)
        hidden = [caster.blocked(camera["position"], point) for point in points]
        return len(points) if hidden[0] else sum(hidden)

    camera = place(view_from)
    enclosed = False
    if not terrain and blocked(camera) * 2 >= 9:
        for turn in SIDES:
            other = place(view_from + turn)
            if blocked(other) * 2 < 9:
                camera = other
                notes.append(f"The view from {view_from:g} degrees was blocked by other "
                             f"geometry: the camera stands at {view_from + turn:g} instead.")
                break
        else:
            # Walls on every side: the camera goes inside them, on the side
            # with the most room, with as wide a lens as it takes.
            enclosed = True
            centre = camera["target"]
            room = {}
            for turn in (0.0,) + SIDES:
                side = math.radians(view_from + turn)
                clear = caster.free(centre, (math.sin(side), 0.0, math.cos(side)))
                room[view_from + turn] = float("inf") if clear is None else clear
            best = max(room, key=room.get)
            camera = place(best, max_distance=room[best] * 0.85)
            notes.append(
                "The subject is enclosed (a room): the camera stands inside, "
                f"{camera['distance']:.2f} m from it with a {camera['focal']:g} mm lens"
                + (", and that is too near to hold all of it" if camera["cut"] else "")
                + ". A sun and sky outside reach it only through openings: light an "
                "interior through its windows or with its own lamps.")

    chosen_light = look_rig.SHOTS[chosen_shot]["lighting"] if lighting == "auto" else lighting
    if enclosed and lighting == "auto":
        chosen_light = "studio"
    if read["lights"] and lighting == "auto":
        chosen_light = None                 # the scene is lit already: add no second key
    recipe = look_rig.LIGHTING[chosen_light] if chosen_light else None
    if recipe and recipe["angle"] is not None:
        camera["sun_azimuth"] = look_rig.sun_azimuth(
            camera["bearing"], recipe["angle"], mirrored=sun_side == "right")
    studio = []
    if chosen_light == "studio":
        for lamp in look_rig.studio_lights(camera):
            clear = caster.free(camera["target"], lamp["towards"])
            if clear is not None and clear < lamp["distance"] / 0.85:
                lamp = look_rig.move_light(lamp, clear * 0.85)    # inside the walls
            studio.append(lamp)
    return {
        "context": read["context"], "unit": read["unit"], "base": read.get("base"),
        "camera": camera, "shot": chosen_shot, "lighting": chosen_light, "size": size,
        "ground_y": ground_y, "standing": standing, "enclosed": enclosed, "studio": studio,
        "scene": read["scene"], "settings": read["settings"],
        "haze": look_rig.haze_density(camera["distance"])
        if recipe and recipe["haze"] and read["context"] == "solaris" else 0.0,
    }


def _setup_look_rig(
    *,
    subject: str = "",
    shot: str = "auto",
    lighting: str = "auto",
    view_from: float = 25.0,
    sun_side: str = "left",
    ground: str = "auto",
    context: str = "auto",
    **_: Any,
) -> dict[str, Any]:
    """Build the camera, light and ground a realistic shot starts from.

    Args:
        subject: What the shot is about: object, subnet or SOP paths in /obj,
            or prim paths on the stage. Name it. Empty takes whatever stands
            on the ground, which is a guess.
        shot: "auto" (by the subject's size) or one of look_rig.SHOTS.
        lighting: "auto" (by the shot, or none when the scene has lights) or
            one of look_rig.LIGHTING, which adds lights whatever is there.
        view_from: The side the camera stands on, in degrees around the
            subject from its front (+Z), positive towards +X.
        sun_side: "left" or "right" of the camera.
        ground: "auto" adds a ground only when nothing holds the subject up;
            "yes" and "no" decide it.
        context: "auto", "solaris" or "obj".
    """
    if shot != "auto" and shot not in look_rig.SHOTS:
        raise ValueError(f"Unknown shot '{shot}'. One of: auto, {', '.join(look_rig.SHOTS)}.")
    if lighting != "auto" and lighting not in look_rig.LIGHTING:
        raise ValueError(
            f"Unknown lighting '{lighting}'. One of: auto, {', '.join(look_rig.LIGHTING)}.")
    if ground not in ("auto", "yes", "no") or context not in ("auto", "solaris", "obj"):
        raise ValueError("ground is auto, yes or no; context is auto, solaris or obj.")
    if sun_side not in ("left", "right"):
        raise ValueError("sun_side is left or right.")
    try:
        view_from = float(view_from)
    except (TypeError, ValueError):
        raise ValueError("view_from is a number of degrees around the subject from its "
                         "front (+Z), positive towards +X.") from None

    # Read and work everything out first: a call that fails changes nothing.
    stage_net = hou.node("/stage")
    base = _stage_base(stage_net) if stage_net is not None else None
    named = subject.replace(",", " ").split()
    if context == "auto" and named and all(
            path.startswith("/obj/") or isinstance(hou.node(path), (hou.ObjNode, hou.SopNode))
            for path in named):
        context = "obj"                     # the subject says which scene is meant
    read = _read_stage(base, subject) if base is not None and context != "obj" else None
    if read is None:
        if context == "solaris":
            raise ValueError("The stage at /stage's display node holds no geometry to light.")
        read = _read_obj(subject)
        if read is None:
            raise ValueError("Nothing is displayed in /stage or /obj to build a look rig for.")
    plan = _plan(read, shot, lighting, view_from, sun_side, ground)
    solaris = plan["context"] == "solaris"
    camera = plan["camera"]
    if plan["standing"] == "air":
        camera["height_above_ground"] = None

    made: list = []
    lights: list = []
    with hou.undos.group("Copilot: look rig"):
        _clear_rigs()
        try:
            (_stage_rig if solaris else _obj_rig)(plan, made, lights)
        except Exception:
            for node in reversed(made):
                try:
                    node.destroy()
                except hou.Error:
                    pass
            if solaris:
                plan["base"].setDisplayFlag(True)
            headless_capture.chosen_camera = ""
            raise
    camera_path = "/cameras/look_cam" if solaris else next(
        node.path() for node in made if node.type().name().split("::")[0] == "cam")
    # Captures look through the new camera from here on.
    if hou.isUIAvailable():
        try:
            if solaris:
                viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
                viewer.curViewport().setCamera(camera_path)
            else:
                from houdini_copilot_bridge.handlers import viewport_handlers
                viewport_handlers.set_viewport_camera(camera_path)
        except Exception:
            pass                            # no scene viewer open
    else:
        headless_capture.chosen_camera = camera_path

    def rounded(values, digits=3):
        return [round(float(v), digits) for v in values]

    per_metre = 1.0 / plan["unit"]
    height = camera["height_above_ground"]
    result: dict[str, Any] = {
        "context": plan["context"],
        "shot": plan["shot"],
        "lighting": plan["lighting"] or "none added: the scene's own lights are kept",
        "subject": read["subject_names"],
        "subject_size_m": rounded(plan["size"]),
        "subject_stands_on": {"ground": "a surface in the scene", "air": "nothing: it is in the air",
                              "nothing": "nothing: it is at the world's floor"}[plan["standing"]],
        "camera": {
            "path": camera_path,
            "position": rounded(_times(camera["position"], per_metre)),
            "looks_at": rounded(_times(camera["target"], per_metre)),
            "frames": camera["framing"],
            "focal_mm": camera["focal"], "sensor_mm": camera["sensor"],
            "fstop": camera["fstop"],
            "focus_distance_m": round(camera["focus"], 3),
            "distance_to_subject_m": round(camera["distance"], 3),
            # Measured down to the surface under the camera; null when there is none.
            "height_above_ground_m": None if height is None else round(height, 3),
            "subject_fills_frame": round(camera["fills"], 2),
            "sharp_from_to_m": [round(camera["sharp_from"], 3),
                                "infinity" if math.isinf(camera["sharp_to"])
                                else round(camera["sharp_to"], 3)],
            "clip_near_far_m": [round(camera["near"], 4), round(camera["far"], 1)],
            "shutter": "180 degrees (half a frame)",
        },
        "ground_added": plan["ground_y"] is not None,
        "lights": lights,
        "nodes": [node.path() for node in made],
    }
    if plan["unit"] != 1.0:
        result["scene_units"] = (f"1 unit is {plan['unit']:g} m: positions are in scene units, "
                                 "every _m field in metres")
    if plan["ground_y"] is not None:
        result["ground_size_m"] = round(_ground_size(camera), 2)
    recipe = look_rig.LIGHTING[plan["lighting"]] if plan["lighting"] else None
    if recipe and recipe["angle"] is not None:
        result["key_light"] = {
            "kind": "moon" if plan["lighting"] == "night" else "sun",
            "altitude_deg": recipe["altitude"],
            "angle_from_camera_deg": recipe["angle"],
            "solar_azimuth": round(camera["sun_azimuth"], 1),
        }
        if not solaris or plan["lighting"] == "night":
            result["key_light"]["sky_fill_stops_under"] = recipe["fill_stops"]
    elif plan["lighting"] == "studio":
        result["key_light"] = {"kind": "soft rectangle", "angle_from_camera_deg": 45,
                               "fill_stops_under": 1.5, "rim": "behind, opposite the key"}
    elif plan["lighting"] == "overcast":
        result["key_light"] = {"kind": "overcast sky, no sun"}
    if solaris:
        result["display_node"] = made[-1].path()
        result["haze_density_per_m"] = round(plan["haze"], 6) if plan["haze"] else 0
        result["depth_of_field_and_motion_blur"] = (
            "left to the scene's own render settings" if read["settings"]
            else "on, in look_render")
    else:
        result["depth_of_field_and_motion_blur"] = (
            "f-stop, focus and shutter are set on the camera; turn both on in the render node")

    notes = list(read["notes"])
    if read["guessed"]:
        notes.append("No subject was named, so it was guessed as: "
                     + ", ".join(read["subject_names"][:8])
                     + (" and more" if len(read["subject_names"]) > 8 else "")
                     + ". Name the subject to be sure the shot is about the right thing.")
    if read["moving"]:
        notes.append(f"The subject moves over frames {read['moving'][0]:g} to "
                     f"{read['moving'][1]:g}: the camera is still and holds its whole path. "
                     "To follow it instead, give the camera a look-at and animate the focus.")
    if read["lights"]:
        notes.append(
            ("The scene already has lights, so none were added: " if plan["lighting"] is None
             else "The scene already had lights and the rig's were ADDED to them, which lights "
                  "it twice; turn off the ones that are not wanted: ")
            + ", ".join(read["lights"][:8]) + ".")
    if read["cameras"]:
        notes.append("The scene's own cameras are untouched: " + ", ".join(read["cameras"][:8])
                     + ".")
    if read["settings"]:
        notes.append("The stage has render settings (" + ", ".join(read["settings"][:4])
                     + "), left as they are: set their camera to /cameras/look_cam to render "
                     "through the rig's camera.")
    if plan["standing"] == "air" and plan["ground_y"] is None:
        notes.append("The subject hangs in the air: no ground was added, and the camera is "
                     "level with it rather than at eye height.")
    if recipe and recipe["haze"] and not solaris:
        notes.append("No haze in /obj: add a uniform volume, or build on a stage.")
    if height is None and plan["standing"] != "air":
        notes.append("There is no ground under the camera.")
    notes.append(
        "A starting point measured from the subject, not a finished look: the subject is "
        "centred, so reframe for composition. Capture with look on, then change what the shot "
        "needs on these nodes (sun height and side, exposure in stops, lens, camera side); "
        "calling this again replaces the rig.")
    result["note"] = " ".join(notes)
    return result


register_handler("workflow.setup_look_rig", _setup_look_rig)
