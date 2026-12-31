"""Shared pieces of the ready-made film setups: nodes, controls, stand-in
geometry and a small Solaris shot (materials, camera, lights, Karma).

Every setup builds ordinary nodes that keep working without the plugin: the
code of a Python or wrangle node is inside the .hip file, and its controls are
parameters on that node.
"""

from __future__ import annotations

import math
import os

import hou

METALS = {  # base colour, linear Rec.709
    "silver": (0.91, 0.92, 0.92),
    "gold": (1.0, 0.77, 0.34),
    "copper": (0.93, 0.62, 0.52),
    "steel": (0.56, 0.57, 0.58),
    "gunmetal": (0.25, 0.25, 0.27),
}


def scene_folder(sub: str) -> str:
    """A folder beside the scene for files a setup needs; the Houdini temp
    folder while the scene has never been saved."""
    if hou.hipFile.isNewFile():
        base = os.path.join(hou.expandString("$HOUDINI_TEMP_DIR"), "copilot_setups")
    else:
        base = hou.expandString("$HIP")
    folder = os.path.join(base, sub).replace("\\", "/")
    os.makedirs(folder, exist_ok=True)
    return folder


def set_values(node, values: dict) -> None:
    for name, value in values.items():
        target = (node.parmTuple(name) if isinstance(value, (tuple, list))
                  else node.parm(name))
        if target is None:
            raise hou.OperationFailed(f"{node.type().name()} has no parameter {name}")
        target.set(value)


def vary(shader, parm: str, low: float, high: float, size: float) -> None:
    """Drive a MaterialX input with soft noise of about *size* metres, so a
    surface is not uniformly smooth."""
    net = shader.parent()
    noise = net.createNode("mtlxfractal3d", f"{shader.name()}_{parm}_noise")
    scaled = net.createNode("mtlxposition", f"{shader.name()}_{parm}_p")
    mul = net.createNode("mtlxmultiply", f"{shader.name()}_{parm}_scale")
    mul.parm("signature").set("vector3FA")
    mul.setNamedInput("in1", scaled, 0)
    mul.parm("in2").set(1.0 / max(size, 1e-3))
    noise.setNamedInput("position", mul, 0)
    ranged = net.createNode("mtlxrange", f"{shader.name()}_{parm}_range")
    ranged.setNamedInput("in", noise, 0)
    set_values(ranged, {"inlow": -0.6, "inhigh": 0.6, "outlow": low, "outhigh": high,
                        "doclamp": 1})
    shader.setNamedInput(parm, ranged, 0)


def add(parent, kind: str, name: str, *inputs, **values):
    """A node wired to *inputs* (None skips one) with *values* set."""
    node = parent.createNode(kind, name)
    for index, source in enumerate(inputs):
        if source is not None:
            node.setInput(index, source)
    set_values(node, values)
    return node


def new_geo(name: str):
    node = hou.node("/obj").createNode("geo", name)
    for child in node.children():
        child.destroy()
    return node


def controls(node, folder: str, spec: list) -> None:
    """Add parameters to *node*. spec rows are (name, label, default, low, high):
    a float, int, bool or str default picks the kind of parameter."""
    group = node.parmTemplateGroup()
    box = hou.FolderParmTemplate(f"{folder.lower().replace(' ', '_')}_folder", folder)
    for name, label, default, low, high in spec:
        if isinstance(default, bool):
            template = hou.ToggleParmTemplate(name, label, default_value=default)
        elif isinstance(default, int):
            template = hou.IntParmTemplate(name, label, 1, default_value=(default,),
                                           min=low, max=high)
        elif isinstance(default, float):
            template = hou.FloatParmTemplate(name, label, 1, default_value=(default,),
                                             min=low, max=high)
        else:
            template = hou.StringParmTemplate(name, label, 1, default_value=(str(default),))
        box.addParmTemplate(template)
    group.append(box)
    node.setParmTemplateGroup(group)


def python_sop(geo, name: str, code: str, *inputs, spec: list | None = None):
    node = geo.createNode("python", name)
    for index, source in enumerate(inputs):
        if source is not None:
            node.setInput(index, source)
    if spec:
        controls(node, "Controls", spec)
    node.parm("python").set(code)
    return node


def wrangle(geo, name: str, code: str, *inputs, over: str = "points",
            spec: list | None = None):
    node = geo.createNode("attribwrangle", name)
    for index, source in enumerate(inputs):
        if source is not None:
            node.setInput(index, source)
    node.parm("class").set({"detail": 0, "primitives": 1, "points": 2,
                            "vertices": 3}[over])
    if spec:
        controls(node, "Controls", spec)
    node.parm("snippet").set(code)
    return node


def source(geo, path: str, name: str, stand_in: str, **values):
    """The user's object, or a stand-in so the setup runs on a fresh scene."""
    if path:
        found = hou.node(path)
        if found is None:
            raise hou.OperationFailed(f"No node at {path}")
        if isinstance(found, hou.ObjNode):
            found = found.displayNode()
        merge = geo.createNode("object_merge", name)
        merge.parm("objpath1").set(found.path())
        merge.parm("xformtype").set("local")
        return merge
    return add(geo, stand_in, name, **values)


def finish_geo(geo, last):
    last.setDisplayFlag(True)
    last.setRenderFlag(True)
    geo.layoutChildren()


# ------------------------------------------------------------------ Solaris
INTENSITY, EXPOSURE = "xn__inputsintensity_i0a", "xn__inputsexposure_vya"
WIDTH, HEIGHT = "xn__inputswidth_zta", "xn__inputsheight_mva"


class Shot:
    """A chain of LOPs in /stage: geometry, materials, camera, lights, Karma."""

    def __init__(self, name: str):
        self.net = hou.node("/stage")
        self.name = name
        self.last = None
        self.made: list = []
        self.library = None
        self.origin, self.unit = (0.0, 0.0, 0.0), 1.0

    def node(self, kind: str, name: str, **values):
        node = self.net.createNode(kind, f"{self.name}_{name}")
        if self.last is not None:
            node.setInput(0, self.last)
        set_values(node, values)
        self.last = node
        self.made.append(node)
        return node

    def geometry(self, sop, prim: str):
        return self.node("sopimport", prim, soppath=sop.path(),
                         enable_pathprefix=1, pathprefix=f"/{self.name}/{prim}",
                         asreference=0)

    def material(self, name: str, prims: str, kind: str = "mtlxstandard_surface", **inputs):
        """A shader (MaterialX standard surface) named *name* on *prims*."""
        if self.library is None:
            self.library = self.node("materiallibrary", "materials",
                                     matpathprefix=f"/{self.name}/mtl/")
            self.assigns = []
        shader = self.library.createNode(kind, name)
        shader.setGenericFlag(hou.nodeFlag.Material, True)     # not on for every kind
        set_values(shader, inputs)
        self.assigns.append((prims, f"/{self.name}/mtl/{name}"))
        return shader

    def assign(self) -> None:
        if self.library is None:
            return
        self.library.layoutChildren()
        node = self.node("assignmaterial", "assign", nummaterials=len(self.assigns))
        for index, (prims, path) in enumerate(self.assigns, 1):
            set_values(node, {f"primpattern{index}": prims, f"matspecpath{index}": path})

    def camera(self, position, rotate=(0.0, 0.0, 0.0), focal: float = 50.0, **values):
        return self.node("camera", "cam", primpath=f"/cameras/{self.name}_cam",
                         t=tuple(position), r=tuple(rotate), focalLength=focal,
                         horizontalAperture=36.0, aspectratiox=16.0, aspectratioy=9.0,
                         clippingRange1=0.01, clippingRange2=10000.0, **values)

    def around(self, origin, unit: float) -> None:
        """Lights are placed for a 1 m object standing at 0: move and scale
        them to the user's own (a radiance keeps its look at any scale)."""
        self.origin, self.unit = tuple(float(v) for v in origin), max(float(unit), 1e-3)

    def area_light(self, name: str, position, target, width: float, height: float,
                   radiance: float, color=(1.0, 1.0, 1.0)):
        """A rect light whose surface is *radiance* bright: a mirror shows that
        value, whatever the light's size."""
        position = tuple(o + p * self.unit for o, p in zip(self.origin, position))
        width, height = width * self.unit, height * self.unit
        node = self.node("light::2.0", name, primpath=f"/lights/{self.name}_{name}",
                         lighttype="UsdLuxRectLight", t=tuple(position),
                         r=aim(position, target))
        set_values(node, {WIDTH: width, HEIGHT: height, EXPOSURE: 0.0,
                          INTENSITY: radiance, "xn__inputsnormalize_i0a": 0})
        set_values(node, {"xn__inputscolor_zta": tuple(color)})
        return node

    def dome(self, intensity: float):
        node = self.node("domelight::3.0", "dome", primpath=f"/lights/{self.name}_dome")
        set_values(node, {INTENSITY: intensity})
        return node

    def karma(self, width: int = 1920, height: int = 1080, samples: int = 64):
        node = self.node("karma", "karma", camera=f"/cameras/{self.name}_cam",
                         resolutionx=width, resolutiony=height, engine="xpu")
        node.parm("samplesperpixel").set(samples)
        node.parm("picture").set(f"$HIP/render/{self.name}.$F4.exr")
        return node

    def finish(self) -> dict:
        self.last.setDisplayFlag(True)
        self.net.layoutChildren(items=self.made)
        return {"stage_nodes": [n.path() for n in self.made],
                "render_node": self.last.path()}


def aim(position, target) -> tuple:
    """Rotation (degrees, XYZ) that turns a light's or camera's -Z to *target*."""
    x, y, z = (t - p for p, t in zip(position, target))
    pitch = math.degrees(math.atan2(y, math.hypot(x, z)))
    yaw = math.degrees(math.atan2(-x, -z))
    return (pitch, yaw, 0.0)
