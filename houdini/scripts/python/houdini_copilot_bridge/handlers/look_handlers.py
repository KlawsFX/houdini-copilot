"""setup_look_rig: the camera, light and ground a realistic shot starts from.

One call measures the subject and builds what a lighter and a camera
operator would set up first: a camera with a lens, height, f-stop and focus
distance that fit the subject's size, a sun and sky (or studio lights) placed
relative to that camera, a ground for the subject to stand on when the scene
has none, and render settings with depth of field and motion blur on. The
numbers come from look_rig; this file only reads the scene and makes nodes,
in /stage (Solaris, Karma) or in /obj, whichever the scene is built in.

Every node it makes is named look_*, so a second call replaces the rig.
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


###### Reading the scene

def _box(points):
    return ([min(p[i] for p in points) for i in range(3)],
            [max(p[i] for p in points) for i in range(3)])


def _obj_boxes(subject: str):
    """World boxes of the subject and of everything displayed in /obj."""
    def corners(obj_node, geo):
        box, matrix = geo.boundingBox(), obj_node.worldTransform()
        lo, hi = box.minvec(), box.maxvec()
        return [tuple(hou.Vector3(x, y, z) * matrix) for x in (lo[0], hi[0])
                for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]

    scene = []
    for node in headless_capture._objects():
        if (node.name().startswith(PREFIX) or not node.isObjectDisplayed()
                or headless_capture._kind(node)
                in headless_capture.LIGHT_TYPES + headless_capture.HELPERS):
            continue
        try:
            geo = node.displayNode().geometry()
            if geo.intrinsicValue("pointcount"):
                scene += corners(node, geo)
        except Exception:
            continue
    if not scene:
        return None, None
    if not subject:
        return _box(scene), _box(scene)
    chosen = []
    for path in subject.replace(",", " ").split():
        node = hou.node(path)
        if node is None:
            raise ValueError(f"No node at {path}: give the subject as an object or SOP path.")
        owner = node
        while owner is not None and not isinstance(owner, hou.ObjNode):
            owner = owner.parent()
        sop = node if isinstance(node, hou.SopNode) else (
            node.displayNode() if isinstance(node, hou.ObjNode) else None)
        geo = sop.geometry() if sop is not None else None
        if owner is None or geo is None or not geo.intrinsicValue("pointcount"):
            raise ValueError(f"{path} has no geometry to frame.")
        chosen += corners(owner, geo)
    return _box(chosen), _box(scene)


def _stage_boxes(stage, subject: str):
    """World boxes of the subject prims and of everything a render shows."""
    from pxr import Usd, UsdGeom
    time = Usd.TimeCode(hou.frame())
    cache = UsdGeom.BBoxCache(time, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])

    def corners(prim):
        box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        if box.IsEmpty():
            return []
        lo, hi = box.GetMin(), box.GetMax()
        return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]

    scene = []
    for prim in stage.Traverse():
        if ((prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer))
                and not headless_capture._prim_not_rendered(prim, time)
                and not headless_capture._is_fog(prim)):
            scene += corners(prim)
    if not scene:
        return None, None
    if not subject:
        return _box(scene), _box(scene)
    chosen = []
    for path in subject.replace(",", " ").split():
        prim = stage.GetPrimAtPath(path) if path.startswith("/") else None
        found = corners(prim) if prim else []
        if not found:
            raise ValueError(f"No geometry at the prim path {path} on the displayed stage.")
        chosen += found
    return _box(chosen), _box(scene)


def _hits_below(geo, matrix, x: float, z: float, top: float) -> list[float]:
    """The heights at which a line straight down through (x, z) meets the
    geometry, in world space."""
    inverse = matrix.inverted()
    origin = hou.Vector3(x, top, z) * inverse
    down = (hou.Vector3(x, top - 1.0, z) * inverse) - origin
    heights, start = [], 0.0
    for _ in range(16):
        where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
        if geo.intersect(origin, down, where, normal, uvw, min_hit=start) < 0:
            break
        heights.append((where * matrix)[1])
        start = (where - origin).length() / max(down.length(), 1e-9) + 1e-4
    return heights


def _obj_ground(x: float, z: float, top: float) -> list[float]:
    heights = []
    for node in headless_capture._objects():
        if (node.name().startswith(PREFIX) or not node.isObjectDisplayed()
                or headless_capture._kind(node)
                in headless_capture.LIGHT_TYPES + headless_capture.HELPERS):
            continue
        try:
            heights += _hits_below(node.displayNode().geometry(), node.worldTransform(), x, z, top)
        except Exception:
            continue
    return heights


def _stage_ground(base, x: float, z: float, top: float) -> list[float]:
    """The same for a stage, through a scratch object that turns it into
    polygons and is removed again."""
    loader = hou.node("/obj").createNode("geo", PREFIX + "probe")
    try:
        packed = loader.createNode("lopimport")
        _set(packed, {"loppath": base.path(),
                      "primpattern": "%type:Boundable - %descendants(%type:PointInstancer)"})
        polygons = loader.createNode("unpackusd")
        polygons.setInput(0, packed)
        _set(polygons, {"output": "polygons", "limititerations": 0})
        return _hits_below(polygons.geometry(), hou.hmath.identityTransform(), x, z, top)
    except Exception:
        return []
    finally:
        loader.destroy()


###### Making nodes

def _set(node, values: dict) -> None:
    for name, value in values.items():
        target = node.parmTuple(name) if isinstance(value, (tuple, list)) else node.parm(name)
        if target is None:
            raise hou.OperationFailed(f"{node.type().name()} has no parameter {name}")
        target.set(value)


def _clear(parent) -> None:
    for node in parent.children():
        if node.name().startswith(PREFIX):
            node.destroy()


def _stage_base(stage_net):
    """The node the rig goes after: the display node, or the node an earlier
    rig was built after."""
    node = stage_net.displayNode()
    while node is not None and node.name().startswith(PREFIX):
        node = node.inputs()[0] if node.inputs() else None
    return node


def _ground_size(camera: dict) -> float:
    return max(camera["radius"] * 40.0, camera["distance"] * 6.0, 4.0)


def _obj_rig(camera: dict, lighting: str, ground_y: float | None) -> list:
    obj = hou.node("/obj")
    made = []

    def add(kind, name, values):
        node = obj.createNode(kind, PREFIX + name)
        _set(node, values)
        node.moveToGoodPosition()
        made.append(node)
        return node

    if ground_y is not None:
        ground = add("geo", "ground", {"ty": ground_y})
        size = _ground_size(camera)
        _set(ground.createNode("grid", "ground"), {"size": (size, size), "rows": 2, "cols": 2})
        _set(ground, {"tx": camera["target"][0], "tz": camera["target"][2]})
    add("cam", "cam", {
        "t": camera["position"], "r": camera["rotate"], "focal": camera["focal"],
        "aperture": camera["sensor"], "res": RESOLUTION, "fstop": camera["fstop"],
        "focus": camera["focus"], "near": camera["near"], "far": camera["far"],
        "shutter": 0.5})
    recipe = look_rig.LIGHTING[lighting]
    if lighting == "studio":
        for light in look_rig.studio_lights(camera):
            add("hlight", light["name"], {
                "light_type": "grid", "areasize": (light["size"], light["size"]),
                "t": light["position"], "r": light["rotate"],
                "light_intensity": KEY * light["distance"] ** 2,
                "light_exposure": light["stops"]})
        add("envlight", "ambient", {"light_intensity": 0.05})
    elif lighting == "overcast":
        add("envlight", "sky", {"light_intensity": 1.0, "light_color": CLOUD})
    else:
        night = lighting == "night"
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        power = MOON if night else SUN
        add("hlight", "moon" if night else "sun", {
            "light_type": "distant", "r": look_rig.aim(tuple(-v for v in towards)),
            "light_intensity": power,
            "light_color": (0.6, 0.7, 1.0) if night else look_rig.sun_colour(recipe["altitude"])})
        add("envlight", "sky", {"light_intensity": power / 2.0 ** recipe["fill_stops"],
                                "light_color": NIGHT_BLUE if night else SKY_BLUE})
    return made


def _stage_rig(base, camera: dict, lighting: str, ground_y: float | None, haze: bool) -> list:
    stage_net = base.parent()
    made = []

    def add(kind, name, values):
        node = stage_net.createNode(kind, PREFIX + name)
        node.setInput(0, made[-1] if made else base)
        _set(node, values)
        node.moveToGoodPosition()
        made.append(node)
        return node

    if ground_y is not None:
        size = _ground_size(camera)
        thick = size * 0.002
        add("cube", "ground", {
            "primpath": "/look/ground", "size": 1.0, "s": (size, thick, size),
            "t": (camera["target"][0], ground_y - thick / 2.0, camera["target"][2])})
    add("camera", "cam", {
        "primpath": "/cameras/look_cam", "t": camera["position"], "r": camera["rotate"],
        "focalLength": camera["focal"], "horizontalAperture": camera["sensor"],
        "aspectratiox": 16.0, "aspectratioy": 9.0,
        "fStop": camera["fstop"], "focusDistance": camera["focus"],
        "clippingRange1": camera["near"], "clippingRange2": camera["far"],
        "xn__shutteropen_0ta": -0.25, "xn__shutterclose_nva": 0.25})
    recipe = look_rig.LIGHTING[lighting]
    intensity, exposure = "xn__inputsintensity_i0a", "xn__inputsexposure_vya"
    warmth = {"xn__inputsenableColorTemperature_omb": 1}
    if lighting == "studio":
        for light in look_rig.studio_lights(camera):
            add("light", light["name"], {
                "primpath": "/lights/look_" + light["name"], "lighttype": "UsdLuxRectLight",
                "xn__inputswidth_zta": light["size"], "xn__inputsheight_mva": light["size"],
                "xn__inputsnormalize_i0a": 1, "t": light["position"], "r": light["rotate"],
                intensity: KEY * light["distance"] ** 2, exposure: light["stops"]})
        add("domelight", "ambient", {"primpath": "/lights/look_ambient", intensity: 0.05})
    elif lighting == "night":
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        add("distantlight", "moon", {
            "primpath": "/lights/look_moon", intensity: MOON,
            "r": look_rig.aim(tuple(-v for v in towards)),
            "xn__inputscolorTemperature_wcb": 9000.0, **warmth})
        add("domelight", "sky", {
            "primpath": "/lights/look_sky", intensity: MOON / 2.0 ** recipe["fill_stops"],
            "xn__inputscolorTemperature_wcb": 12000.0, **warmth})
    else:
        sky = {"primpath": "/lights/look_sky"}
        if lighting == "overcast":
            sky.update(enablesun=0, exposure=OVERCAST_STOPS)
            camera["exposure_stops"] = OVERCAST_STOPS
        else:
            sky.update(solar_altitude=recipe["altitude"], solar_azimuth=camera["sun_azimuth"])
        node = add("karmaphysicalsky", "sky", sky)
        if lighting != "overcast":
            # The sky dims its sun as it sinks, as the real one does, and a
            # photographer opens up to match: expose the low sun like a high one.
            from pxr import UsdLux
            suns = [UsdLux.LightAPI(prim).GetIntensityAttr().Get()
                    for prim in node.stage().Traverse() if prim.GetTypeName() == "DistantLight"
                    and str(prim.GetPath()).startswith("/lights/look_sky")]
            if suns and suns[0] and suns[0] < SUN:
                camera["exposure_stops"] = round(math.log2(SUN / suns[0]), 2)
                node.parm("exposure").set(camera["exposure_stops"])
    if haze:
        reach = max(camera["distance"], camera["radius"]) * 6.0
        add("karmafogbox", "haze", {
            "primpath": "/look/haze", "density": look_rig.haze_density(camera["distance"]),
            "phase": 0.5, "scale": reach, "t": camera["target"]})
    add("karmarendersettings", "render", {
        "camera": "/cameras/look_cam", "resolutionx": RESOLUTION[0],
        "enabledof": 1, "enablemblur": 1})
    made[-1].setDisplayFlag(True)
    return made


###### workflow.setup_look_rig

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
        subject: What the shot is about: object or SOP paths in /obj, or prim
            paths on the stage. Empty frames everything displayed.
        shot: "auto" (by the subject's size) or one of look_rig.SHOTS.
        lighting: "auto" (by the shot) or one of look_rig.LIGHTING.
        view_from: The side the camera stands on, in degrees around the
            subject from its front (+Z), positive towards +X.
        sun_side: "left" or "right" of the camera.
        ground: "auto" adds a ground only when the scene has none under the
            subject; "yes" and "no" decide it.
        context: "auto", "solaris" or "obj".
    """
    if shot != "auto" and shot not in look_rig.SHOTS:
        raise ValueError(f"Unknown shot '{shot}'. One of: auto, {', '.join(look_rig.SHOTS)}.")
    if lighting != "auto" and lighting not in look_rig.LIGHTING:
        raise ValueError(
            f"Unknown lighting '{lighting}'. One of: auto, {', '.join(look_rig.LIGHTING)}.")
    if ground not in ("auto", "yes", "no") or context not in ("auto", "solaris", "obj"):
        raise ValueError("ground is auto, yes or no; context is auto, solaris or obj.")

    stage_net = hou.node("/stage")
    base = _stage_base(stage_net) if stage_net is not None else None
    stage = None
    if base is not None and context != "obj":
        base.setDisplayFlag(True)           # an earlier rig steps aside
        _clear(stage_net)
        stage = base.stage()
    subject_box = scene_box = None
    if stage is not None:
        subject_box, scene_box = _stage_boxes(stage, subject)
    solaris = subject_box is not None
    if not solaris:
        if context == "solaris":
            raise ValueError("The stage at /stage's display node holds no geometry to light.")
        _clear(hou.node("/obj"))
        subject_box, scene_box = _obj_boxes(subject)
        if subject_box is None:
            raise ValueError("Nothing is displayed in /stage or /obj to build a look rig for.")

    lo, hi = subject_box
    size = tuple(hi[i] - lo[i] for i in range(3))
    chosen_shot = look_rig.pick_shot(size) if shot == "auto" else shot
    chosen_light = look_rig.SHOTS[chosen_shot]["lighting"] if lighting == "auto" else lighting
    camera = look_rig.place_camera(lo, hi, chosen_shot, view_from)
    if look_rig.SHOTS[chosen_shot]["height"][0] == "eye":
        # A person stands on the ground where the camera is, which on a slope
        # is not the subject's lowest point. Of the surfaces under the camera,
        # the ground is the one nearest that lowest point (not a canopy above).
        stood_on = lo[1]
        for _ in range(6):
            x, _, z = camera["position"]
            top = scene_box[1][1] + 1.0
            heights = _stage_ground(base, x, z, top) if solaris else _obj_ground(x, z, top)
            if not heights:
                break
            height = min(heights, key=lambda y: abs(y - lo[1]))
            if abs(height - stood_on) < 0.01:
                break
            stood_on = height
            camera = look_rig.place_camera(lo, hi, chosen_shot, view_from, ground_y=height)
    recipe = look_rig.LIGHTING[chosen_light]
    if recipe["angle"] is not None:
        camera["sun_azimuth"] = look_rig.sun_azimuth(
            camera["bearing"], recipe["angle"], mirrored=sun_side == "right")
    add_ground = ground == "yes" or (
        ground == "auto" and look_rig.needs_ground(lo, hi, scene_box[0], scene_box[1]))
    ground_y = lo[1] if add_ground else None

    if solaris:
        nodes = _stage_rig(base, camera, chosen_light, ground_y, recipe["haze"])
        camera_path = "/cameras/look_cam"
    else:
        nodes = _obj_rig(camera, chosen_light, ground_y)
        camera_path = "/obj/" + PREFIX + "cam"
    # Captures look through the new camera from here on.
    if hou.isUIAvailable():
        if not solaris:
            try:
                from houdini_copilot_bridge.handlers import viewport_handlers
                viewport_handlers.set_viewport_camera(camera_path)
            except Exception:
                pass                        # no scene viewer open
    else:
        headless_capture.chosen_camera = camera_path

    def rounded(values, digits=3):
        return [round(float(v), digits) for v in values]

    result: dict[str, Any] = {
        "context": "solaris" if solaris else "obj",
        "shot": chosen_shot,
        "lighting": chosen_light,
        "subject_size_m": rounded(size),
        "camera": {
            "path": camera_path,
            "position": rounded(camera["position"]),
            "looks_at": rounded(camera["target"]),
            "focal_mm": camera["focal"], "sensor_mm": camera["sensor"],
            "fstop": camera["fstop"],
            "focus_distance_m": round(camera["focus"], 3),
            "height_above_ground_m": round(camera["height_above_ground"], 3),
            "subject_fills_frame": round(camera["fills"], 2),
            "sharp_from_to_m": [round(camera["sharp_from"], 3),
                                "infinity" if math.isinf(camera["sharp_to"])
                                else round(camera["sharp_to"], 3)],
            "shutter": "180 degrees (half a frame)",
        },
        "ground_added": add_ground,
        "nodes": [node.path() for node in nodes],
    }
    if recipe["angle"] is not None:
        result["key_light"] = {
            "kind": "moon" if chosen_light == "night" else "sun",
            "altitude_deg": recipe["altitude"],
            "angle_from_camera_deg": recipe["angle"],
            "solar_azimuth": round(camera["sun_azimuth"], 1),
            "sky_fill_stops_under": recipe["fill_stops"],
        }
        if camera.get("exposure_stops"):
            result["key_light"]["sky_exposure_stops"] = camera["exposure_stops"]
    elif chosen_light == "studio":
        result["key_light"] = {"kind": "soft rectangle", "angle_from_camera_deg": 45,
                               "fill_stops_under": 1.5, "rim": "behind, opposite the key"}
    else:
        result["key_light"] = {"kind": "overcast sky, no sun"}
        if camera.get("exposure_stops"):
            result["key_light"]["sky_exposure_stops"] = camera["exposure_stops"]
    if solaris:
        result["display_node"] = nodes[-1].path()
        result["haze"] = recipe["haze"]
    result["note"] = (
        "A starting point measured from the subject, not a finished look. Capture with "
        "look on, then change what the shot needs on these nodes (sun height and side, "
        "exposure in stops, lens, camera side); calling this again replaces the rig.")
    return result


register_handler("workflow.setup_look_rig", _setup_look_rig)
