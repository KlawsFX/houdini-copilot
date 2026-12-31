"""Measure the light at a place in the Solaris scene, with a white matte ball.

The ball is rendered small with CPU Karma, as the shot camera sees it, and the
temporary nodes are removed again. The number is what a white surface there
would show: the light to give smoke or a layer that was rendered apart.
"""

from __future__ import annotations

import array
import math
import os
import subprocess

import hou

from . import common

ROOT = "/copilot_probe"


def _read_pfm(path: str):
    """(width, height, floats) of a colour PFM; rows run bottom-up."""
    with open(path, "rb") as handle:
        if handle.readline().strip() != b"PF":
            raise hou.OperationFailed("The probe picture could not be read.")
        width, height = (int(v) for v in handle.readline().split())
        order = float(handle.readline())
        values = array.array("f", handle.read())
    if order > 0:
        values.byteswap()
    return width, height, values


def _eye(stage, camera: str, position, radius: float):
    """A point just in front of the ball, toward the shot camera."""
    from pxr import Usd, UsdGeom

    if camera:
        prim = stage.GetPrimAtPath(camera)
        if not prim:
            raise hou.OperationFailed(f"No camera at {camera} in the stage.")
    else:
        prim = next((p for p in stage.Traverse() if p.IsA(UsdGeom.Camera)), None)
    toward = hou.Vector3(0, 0, 1)
    if prim:
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(
            Usd.TimeCode(hou.frame()))
        away = hou.Vector3(*matrix.ExtractTranslation()) - hou.Vector3(*position)
        if away.length() > 1e-6:
            toward = away.normalized()
    return tuple(hou.Vector3(*position) + toward * radius * 3.0), str(prim.GetPath()) if prim else ""


def build(position: tuple = (0.0, 1.0, 0.0), radius: float = 0.15, stage_node: str = "",
          hide: str = "", camera: str = "", samples: int = 32) -> dict:
    source = hou.node(stage_node) if stage_node else hou.node("/stage").displayNode()
    if source is None:
        raise hou.OperationFailed("No Solaris scene to measure: give stage_node, "
                                  "the LOP node whose light you want.")
    stage = source.stage()
    eye, seen_from = _eye(stage, camera, position, radius)
    folder = common.scene_folder("probe")
    exr, usd, pfm = (folder + f"/probe.{kind}" for kind in ("exr", "usda", "pfm"))
    for path in (exr, usd, pfm):
        if os.path.isfile(path):
            os.remove(path)

    net = source.parent()
    made = []

    def node(kind: str, name: str, **values):
        new = net.createNode(kind, name)
        new.setInput(0, made[-1] if made else source)
        common.set_values(new, values)
        made.append(new)
        return new

    try:
        if hide:
            node("prune", "copilot_probe_hide", num_rules=1, primpattern1=hide)
        node("sphere", "copilot_probe_ball", primpath=ROOT + "/ball",
             radius=float(radius), t=tuple(position))
        library = node("materiallibrary", "copilot_probe_white", matpathprefix=ROOT + "/mtl/")
        shader = library.createNode("mtlxstandard_surface", "white")
        common.set_values(shader, {"base": 1.0, "base_color": (1.0, 1.0, 1.0),
                                   "specular": 0.0})
        assign = node("assignmaterial", "copilot_probe_assign", nummaterials=1)
        common.set_values(assign, {"primpattern1": ROOT + "/ball",
                                   "matspecpath1": ROOT + "/mtl/white"})
        # 2r of ball across 2.1r of film at 3r away; nearer things are clipped off.
        node("camera", "copilot_probe_cam", primpath=ROOT + "/cam", t=eye,
             r=common.aim(eye, position), focalLength=36.0 * 3.0 / 2.1,
             horizontalAperture=36.0, aspectratiox=1.0, aspectratioy=1.0,
             clippingRange1=float(radius) * 1.8, clippingRange2=100000.0)
        settings = node("karma", "copilot_probe_render", camera=ROOT + "/cam",
                        resolutionx=64, resolutiony=64, engine="cpu")
        common.set_values(settings, {"samplesperpixel": int(samples), "picture": exr,
                                     "outputcheckpoint": 0})
        settings.stage().Export(usd)
        bin_dir = os.path.join(hou.expandString("$HFS"), "bin")
        done = subprocess.run(
            [os.path.join(bin_dir, "husk"), "--renderer", "BRAY_HdKarma", "--camera",
             ROOT + "/cam", "--res", "64", "64", "--frame", str(hou.intFrame()),
             "--headlight", "none", "-o", exr, usd],
            capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        if done.returncode or not os.path.isfile(exr):
            raise hou.OperationFailed("The probe render failed: " + done.stderr[-400:])
        subprocess.run([os.path.join(bin_dir, "hoiiotool"), exr, "--ch", "R,G,B",
                        "-d", "float", "-o", pfm], check=True, stdin=subprocess.DEVNULL)
    finally:
        for new in reversed(made):
            new.destroy()

    width, height, values = _read_pfm(pfm)
    sides = {"all": [], "left": [], "right": [], "top": [], "bottom": []}
    for y in range(height):
        for x in range(width):
            dx, dy = (x + 0.5) / width - 0.5, (y + 0.5) / height - 0.5
            if math.hypot(dx, dy) > 0.45:
                continue
            pixel = values[(y * width + x) * 3:(y * width + x) * 3 + 3]
            sides["all"].append(pixel)
            sides["right" if dx > 0 else "left"].append(pixel)
            sides["top" if dy > 0 else "bottom"].append(pixel)
    mean = {key: [sum(p[c] for p in pixels) / len(pixels) for c in range(3)]
            for key, pixels in sides.items()}
    light = mean.pop("all")
    luminance = 0.2126 * light[0] + 0.7152 * light[1] + 0.0722 * light[2]
    if not luminance > 1e-6:
        raise hou.OperationFailed(
            "Nothing lights this point: the white ball rendered black. Check the "
            "position, what hide prunes, and that the scene has lights.")
    peak = max(light) or 1.0
    by_side = {key: round(0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2], 5)
               for key, v in mean.items()}
    return {"light": [round(v, 5) for v in light],
            "irradiance": [round(v * math.pi, 5) for v in light],
            "luminance": round(luminance, 5),
            "colour": [round(v / peak, 3) for v in light],
            "sides": by_side,
            "brightest_side": max(by_side, key=by_side.get),
            "seen_from": seen_from or "+Z (no camera in the stage)",
            "picture": exr,
            "check": "light is what a white matte surface there shows, linear Rec.709"}
