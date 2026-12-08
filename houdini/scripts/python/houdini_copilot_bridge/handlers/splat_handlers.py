"""Import a 3D Gaussian splat .ply as an editable network.

Houdini 22 reads a splat with the File SOP, converts it with the Bake GSplats
SOP (opacity sigmoid, scale exp, quaternion, spherical harmonics), shows it in
the viewport, and Karma XPU renders it (SOP Import LOP makes a
ParticleField3DGaussianSplat prim). This handler builds that chain, stands the
scene up in metres with the ground at y = 0, and can bring in a collision mesh
placed by the same transform.

All functions run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import os
import re
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import splat_ply
from houdini_copilot_bridge.dispatcher import register_handler

SAMPLE = 200_000   # points read to find the ground and the middle


def _name(raw: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", str(raw).strip())
    if not name or name[0].isdigit():
        name = "splat_" + name
    return name


def _points(node: "hou.SopNode"):
    """Up to SAMPLE evenly spread positions of a node's points, as three lists."""
    geo = node.geometry()
    flat = geo.pointFloatAttribValues("P")
    count = len(flat) // 3
    step = max(1, count // SAMPLE)
    return flat[0:count * 3:3][::step], flat[1:count * 3:3][::step], flat[2:count * 3:3][::step]


def _box(node: "hou.SopNode") -> dict[str, Any]:
    box = node.geometry().boundingBox()
    return {"min": [round(v, 4) for v in box.minvec()],
            "max": [round(v, 4) for v in box.maxvec()],
            "size": [round(v, 4) for v in box.sizevec()]}


def _import_splat(*, file_path: str, node_name: str, collision_mesh_path: str = "",
                  scale: float = 1.0, up_axis: str = "y", ground_percentile: float = 1.0,
                  center: bool = True, to_stage: bool = False) -> dict[str, Any]:
    """Import a trained 3D Gaussian splat .ply as File SOP -> Bake GSplats ->
    Transform (up axis, scale in metres to a metre unit, ground at y = 0) ->
    Wrangle (scale of each splat) -> OUT_SPLAT, inside a new geometry object.

    file_path: .ply of a trained splat (x y z, opacity, scale_0..2, rot_0..3, f_dc_0..2).
    node_name: name of the geometry object to create under /obj.
    collision_mesh_path: optional mesh (.glb, .gltf, .obj, .ply, .bgeo) placed by the
        same transform, kept as OUT_COLLISION (templated, not rendered).
    scale: metres per splat unit; 1.0 when the unit is already metres.
    up_axis: which way is up in the file: "y", "-y" (COLMAP), "z" or "-z".
    ground_percentile: height percentile that becomes y = 0 (1 skips stray floaters).
    center: put the middle of the splat at x = z = 0.
    to_stage: also add a SOP Import LOP on /stage so Karma XPU can render it.
    """
    if not os.path.isfile(file_path):
        raise hou.OperationFailed(f"File not found: {file_path}")
    if not (scale > 0):
        raise hou.OperationFailed("scale must be above 0 (metres per splat unit)")
    try:
        header = splat_ply.read_ply_header(file_path)
        rotation = splat_ply.up_rotation(up_axis)
    except ValueError as error:
        raise hou.OperationFailed(str(error)) from error
    kind = splat_ply.describe_splat(header)
    if not kind["has_position"]:
        raise hou.OperationFailed("The .ply has no x, y, z vertex properties")
    if collision_mesh_path and not os.path.isfile(collision_mesh_path):
        raise hou.OperationFailed(f"Collision mesh not found: {collision_mesh_path}")
    name = _name(node_name)
    if hou.node(f"/obj/{name}") is not None:
        raise hou.OperationFailed(f"/obj/{name} already exists; give another node_name")

    warnings: list[str] = []
    if not kind["is_gsplat"]:
        warnings.append("The .ply is missing " + ", ".join(kind["missing"]) +
                        ": it is not a trained splat, so Houdini will draw plain points.")
    path = file_path.replace("\\", "/")

    with hou.undos.group("Copilot: import gaussian splat"):
        geo = hou.node("/obj").createNode("geo", name)
        for child in geo.children():
            child.destroy()
        reader = geo.createNode("file", "read_ply")
        reader.parm("file").set(path)
        bake = geo.createNode("bakegsplat", "bake_gsplats")
        bake.setInput(0, reader)
        move = geo.createNode("xform", "to_metres")
        move.setInput(0, bake)
        move.parm("rx").set(rotation)
        move.parm("scale").set(float(scale))
        fix = geo.createNode("attribwrangle", "scale_splats")
        fix.setInput(0, move)
        # The Transform SOP moves P and orient but leaves each splat's own size alone.
        fix.parm("snippet").set("v@scale *= ch('../to_metres/scale');")
        out = geo.createNode("null", "OUT_SPLAT")
        out.setInput(0, fix)
        out.setDisplayFlag(True)
        out.setRenderFlag(True)

        move.cook(force=True)
        if reader.errors() or bake.errors():
            errors = list(reader.errors()) + list(bake.errors())
            geo.destroy()
            raise hou.OperationFailed("Could not read the splat: " + "; ".join(errors))
        xs, ys, zs = _points(move)
        place = splat_ply.placement(xs, ys, zs, ground_percentile, center)
        move.parm("tx").set(place["shift"][0])
        move.parm("ty").set(place["shift"][1])
        move.parm("tz").set(place["shift"][2])
        out.cook(force=True)

        result: dict[str, Any] = {
            "geo": geo.path(), "output": out.path(),
            "points": len(out.geometry().points()), "format": header["format"],
            "box_m": _box(out), "ground_was_at": round(place["ground"], 4),
            "native": "File SOP -> Bake GSplats SOP -> Karma XPU (ParticleField3DGaussianSplat)",
            "spherical_harmonics": kind["sh_coefficients"] > 0,
        }
        warnings += splat_ply.size_notes(result["box_m"]["size"], scale != 1.0)

        if collision_mesh_path:
            mesh = geo.createNode("file", "read_collision")
            mesh.parm("file").set(collision_mesh_path.replace("\\", "/"))
            hold = geo.createNode("xform", "collision_to_metres")
            hold.setInput(0, mesh)
            for parm in ("rx", "scale", "tx", "ty", "tz"):
                hold.parm(parm).setExpression(
                    f"ch('../to_metres/{parm}')", hou.exprLanguage.Hscript)
            cout = geo.createNode("null", "OUT_COLLISION")
            cout.setInput(0, hold)
            cout.setTemplateFlag(True)
            cout.cook(force=True)
            if mesh.errors():
                warnings.append("Collision mesh did not read: " + "; ".join(mesh.errors()))
            else:
                result["collision"] = {
                    "output": cout.path(), "prims": len(cout.geometry().prims()),
                    "box_m": _box(cout),
                    "note": "Placed by the splat's transform, shown as a template. "
                            "Use it as the collider; it is not rendered with the splat."}

        geo.layoutChildren()

        if to_stage:
            stage = hou.node("/stage")
            if stage is None:
                warnings.append("No /stage network, so nothing was imported to Solaris.")
            else:
                lop = stage.createNode("sopimport", f"{name}_splat")
                lop.parm("soppath").set(out.path())
                result["stage_node"] = lop.path()
                result["stage_note"] = ("Render with Karma XPU; Karma CPU and Storm "
                                        "show only coloured points.")
    result["warnings"] = warnings
    return result


register_handler("splats.import_gaussian_splat", _import_splat)
