"""Poly Haven assets (polyhaven.com, CC0) built as real nodes.

polyhaven.search lists matching assets. polyhaven.import_asset downloads one
into a cache next to the hip file and builds it: an HDRI as a dome light, a
texture as a MaterialX material (Karma-ready, in a material library), a model
as a reference to its USD (or glTF) at its real size in metres. Everything
made is an ordinary node the user can edit; nothing is baked.

Network and file work is in houdini_copilot_bridge.polyhaven. All functions
run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import os
from pathlib import Path
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import polyhaven
from houdini_copilot_bridge.dispatcher import register_handler

# Colour spaces (the file colour space menu of mtlximage): colour maps are
# sRGB, everything that holds numbers is read as stored.
COLOUR, DATA = "srgb_texture", "Raw"


###### Helpers

def _fail(exc: Exception):
    raise hou.OperationFailed(str(exc)) from exc


def _cache_root() -> Path:
    saved = not hou.hipFile.isNewFile()
    home = os.environ.get("HOUDINI_COPILOT_HOME") or str(Path.home() / ".houdini_copilot")
    return polyhaven.cache_root(saved, hou.getenv("HIP") or "", home)


def _parm_path(path: Path) -> str:
    """A path for a parameter: under $HIP it stays portable."""
    text = str(path).replace("\\", "/")
    hip = (hou.getenv("HIP") or "").replace("\\", "/").rstrip("/")
    if hip and not hou.hipFile.isNewFile() and text.lower().startswith(hip.lower() + "/"):
        return "$HIP" + text[len(hip):]
    return text


def _where(target_path: str, category: str) -> tuple[hou.Node, hou.Node | None]:
    """The network to build in, and a node to wire after when the target is
    a node rather than a network. Defaults to /stage."""
    path = (target_path or "").strip() or "/stage"
    node = hou.node(path)
    if node is None:
        raise hou.OperationFailed(f"Node not found: {path}")
    want = {"Lop": hou.lopNodeTypeCategory(), "Object": hou.objNodeTypeCategory()}[category]
    if node.childTypeCategory() == want:
        # The scene as it stands: new LOPs join the chain after what is shown.
        shown = node.displayNode() if category == "Lop" and hasattr(node, "displayNode") else None
        return node, shown
    if node.type().category() == want and node.parent() is not None:
        return node.parent(), node
    raise hou.OperationFailed(
        f"{path} is not a {'stage' if category == 'Lop' else 'object'} network or a node in one; "
        f"give /{'stage' if category == 'Lop' else 'obj'} or a network inside it")


def _wire(node: hou.Node, after: hou.Node | None) -> None:
    if after is not None and node.inputConnectors():
        node.setInput(0, after)


def _show(node: hou.Node) -> None:
    """Make the last node of a new chain the one shown, as when a node is
    added at the end of a chain by hand."""
    node.setDisplayFlag(True)
    if hasattr(node, "setRenderFlag"):
        node.setRenderFlag(True)


def _set(node: hou.Node, name: str, value) -> None:
    parm = node.parm(name)
    if parm is None:
        raise hou.OperationFailed(f"{node.type().name()} has no parameter {name}")
    parm.set(value)


###### polyhaven.search

def _search(*, kind: str, query: str = "", categories: str = "", limit: int = 10, **_: Any) -> dict:
    try:
        return polyhaven.search(kind, query, categories, limit)
    except polyhaven.PolyHavenError as exc:
        _fail(exc)


register_handler("polyhaven.search", _search)


###### HDRI

def _import_hdri(asset_id: str, resolution: str, target_path: str, files: dict) -> dict:
    pick = polyhaven.hdri_file(files, resolution)
    folder = _cache_root() / "hdris" / asset_id
    path = polyhaven.download(pick["files"], folder)[0]
    texture = _parm_path(path)
    made = {"resolution": pick["resolution"], "file": str(path)}
    obj_side = (hou.node((target_path or "").strip() or "/stage") or hou.node("/stage")
                ).childTypeCategory() == hou.objNodeTypeCategory()
    if obj_side:
        net, _ = _where(target_path, "Object")
        light = net.createNode("envlight", f"ph_{asset_id}")
        _set(light, "env_map", texture)
        light.moveToGoodPosition()
        made.update(node=light.path(), kind="object environment light (envlight)",
                    texture_parm="env_map")
        return made
    net, after = _where(target_path, "Lop")
    dome = net.createNode("domelight", f"ph_{asset_id}")
    _wire(dome, after)
    _set(dome, "primpath", f"/lights/ph_{asset_id}")
    _set(dome, "xn__inputstexturefile_r3ah", texture)
    _set(dome, "xn__inputstextureformat_06ah", "latlong")
    dome.moveToGoodPosition()
    _show(dome)
    made.update(node=dome.path(), prim=f"/lights/ph_{asset_id}",
                kind="Karma dome light (domelight LOP)", texture_parm="xn__inputstexturefile_r3ah",
                notes=["Intensity is 1 and the HDRI is scene-linear: raise the exposure "
                       "(xn__inputsexposure_vya) or rotate it (ry) to place the sun. "
                       "Do not add a second sun if this one has it."])
    return made


###### Texture

def _image(lib: hou.Node, name: str, path: Path, signature: str, space: str) -> hou.Node:
    node = lib.createNode("mtlximage", name)
    _set(node, "file", _parm_path(path))
    _set(node, "signature", signature)          # default = float, color3, vector3
    _set(node, "filecolorspace", space)
    return node


def _displacement_scale(info: dict) -> float:
    """A starting depth in metres for the height map: 2% of the tile's
    smaller side, between 5 mm and 10 cm. A guess, reported as one."""
    dims = info.get("dimensions") or []
    side = min(dims) / 1000.0 if dims else 1.0
    return round(min(0.1, max(0.005, side * 0.02)), 4)


def _import_texture(asset_id: str, resolution: str, target_path: str, files: dict,
                    info: dict, assign_to: str, displacement_scale: float | None) -> dict:
    pick = polyhaven.texture_files(files, resolution)
    maps = pick["maps"]
    if "Diffuse" not in maps and "arm" not in maps:
        raise hou.OperationFailed(f"{asset_id} has no diffuse map to build a material from")
    folder = _cache_root() / "textures" / asset_id
    paths = {m: p for m, p in zip(maps, polyhaven.download(list(maps.values()), folder))}
    net, after = _where(target_path, "Lop")
    lib = net.createNode("materiallibrary", f"ph_{asset_id}")
    _wire(lib, after)
    surface = lib.createNode("mtlxstandard_surface", "surface")
    wired = []

    colour = None
    if "Diffuse" in paths:
        colour = _image(lib, "diffuse", paths["Diffuse"], "color3", COLOUR)
        wired.append("Diffuse -> base_color (sRGB)")
    if colour is not None and "AO" in paths:
        ao = _image(lib, "ao", paths["AO"], "default", DATA)
        mix = lib.createNode("mtlxmultiply", "diffuse_x_ao")
        _set(mix, "signature", "color3FA")
        mix.setNamedInput("in1", colour, "out")
        mix.setNamedInput("in2", ao, "out")
        colour = mix
        wired.append("AO multiplied into base_color")
    if colour is not None:
        surface.setNamedInput("base_color", colour, "out")

    packed = None
    if ("Rough" not in paths or ("Metal" not in paths and "arm" in paths)) and "arm" in paths:
        arm = _image(lib, "arm", paths["arm"], "color3", DATA)    # r AO, g roughness, b metal
        packed = lib.createNode("mtlxseparate3c", "arm_split")
        packed.setNamedInput("in", arm, "out")
    if "Rough" in paths:
        rough = _image(lib, "roughness", paths["Rough"], "default", DATA)
        surface.setNamedInput("specular_roughness", rough, "out")
        wired.append("Rough -> specular_roughness (raw)")
    elif packed is not None:
        surface.setNamedInput("specular_roughness", packed, "outg")
        wired.append("arm green -> specular_roughness (raw)")
    if "Metal" in paths:
        metal = _image(lib, "metalness", paths["Metal"], "default", DATA)
        surface.setNamedInput("metalness", metal, "out")
        wired.append("Metal -> metalness (raw)")

    if "nor_gl" in paths:
        # OpenGL normals (+Y up), the convention mtlxnormalmap reads.
        normal = _image(lib, "normal", paths["nor_gl"], "vector3", DATA)
        nmap = lib.createNode("mtlxnormalmap", "normalmap")
        nmap.setNamedInput("in", normal, "out")
        surface.setNamedInput("normal", nmap, "out")
        wired.append("nor_gl -> mtlxnormalmap -> normal (raw, OpenGL +Y)")

    collect = lib.createNode("collect", asset_id)
    collect.setNextInput(surface)
    scale = None
    if "Displacement" in paths:
        height = _image(lib, "height", paths["Displacement"], "default", DATA)
        disp = lib.createNode("mtlxdisplacement", "displace")
        disp.setNamedInput("displacement", height, "out")
        scale = displacement_scale if displacement_scale else _displacement_scale(info)
        _set(disp, "scale", scale)
        collect.setNextInput(disp)
        wired.append(f"Displacement -> mtlxdisplacement, scale {scale} m (raw)")

    mat_path = f"/materials/{asset_id}"
    _set(lib, "materials", 1)
    _set(lib, "matnode1", asset_id)
    _set(lib, "matpath1", mat_path)
    lib.layoutChildren()
    lib.moveToGoodPosition()
    if not assign_to:
        _show(lib)
    made = {"resolution": pick["resolution"], "node": lib.path(), "material": mat_path,
            "kind": "MaterialX material in a material library (materiallibrary LOP)",
            "wired": wired, "maps_downloaded": sorted(paths),
            "folder": str(folder)}
    dims = info.get("dimensions")
    if dims:
        made["tile_size_m"] = [round(d / 1000.0, 3) for d in dims]
        made["notes"] = ["The photographed surface covers tile_size_m: scale the UVs so a "
                         "texel keeps its real size, or the tile repeats too big or small."]
    if scale is not None:
        made.setdefault("notes", []).append(
            "The displacement depth is a starting guess; set it from the real relief "
            "(scale on displace) and use Displacement Style True Displacement in Karma.")
    if assign_to:
        assign = net.createNode("assignmaterial", f"ph_{asset_id}_assign")
        assign.setInput(0, lib)
        _set(assign, "nummaterials", 1)
        _set(assign, "primpattern1", assign_to)
        _set(assign, "matspecpath1", mat_path)
        assign.moveToGoodPosition()
        _show(assign)
        made.update(assign_node=assign.path(), assigned_to=assign_to,
                    node=assign.path(), library_node=lib.path())
    return made


###### Model

def _stage_axes(stage) -> tuple[str, float]:
    from pxr import UsdGeom
    return UsdGeom.GetStageUpAxis(stage), UsdGeom.GetStageMetersPerUnit(stage)


def _import_model(asset_id: str, resolution: str, target_path: str, files: dict) -> dict:
    from pxr import Usd, UsdGeom
    pick = polyhaven.model_files(files, resolution)
    folder = _cache_root() / "models" / asset_id
    downloaded = polyhaven.download(pick["files"], folder, key="rel")
    main = downloaded[0]
    net, after = _where(target_path, "Lop")
    ref = net.createNode("reference", f"ph_{asset_id}")
    _wire(ref, after)
    prim = f"/{asset_id}"
    _set(ref, "primpath1", prim)
    _set(ref, "filepath1", _parm_path(main))
    ref.moveToGoodPosition()
    ref.cook(force=True)
    if ref.errors():
        raise hou.OperationFailed(f"{ref.path()} did not load {main.name}: {ref.errors()[0]}")

    # The asset's own axes against the stage's: Poly Haven's USD is Z up in
    # metres, a stage is Y up in whatever its units are.
    layer = Usd.Stage.Open(str(main))
    asset_up, asset_mpu = _stage_axes(layer)
    stage_up, stage_mpu = _stage_axes(ref.stage())
    last = ref
    notes = []
    turn = -90.0 if (asset_up, stage_up) == ("Z", "Y") else 90.0 if (asset_up, stage_up) == ("Y", "Z") else 0.0
    size = asset_mpu / stage_mpu if stage_mpu else 1.0
    if turn or abs(size - 1.0) > 1e-9:
        fix = net.createNode("xform", f"ph_{asset_id}_orient")
        fix.setInput(0, ref)
        _set(fix, "primpattern", prim)
        if turn:
            _set(fix, "rx", turn)
            notes.append(f"The asset is {asset_up} up and the stage is {stage_up} up: turned {turn:g} "
                         "degrees about x (xform LOP).")
        if abs(size - 1.0) > 1e-9:
            _set(fix, "scale", size)
            notes.append(f"The asset is in {asset_mpu} m per unit and the stage in {stage_mpu}: "
                         f"scaled by {size:g}.")
        fix.moveToGoodPosition()
        last = fix
    _show(last)
    last.cook(force=True)
    stage = last.stage()
    root = stage.GetPrimAtPath(prim)
    made = {"resolution": pick["resolution"], "format": pick["format"], "node": last.path(),
            "reference_node": ref.path(), "prim": prim, "file": str(main),
            "kind": f"reference LOP to the {pick['format'].upper()}",
            "folder": str(folder), "stage_meters_per_unit": stage_mpu}
    if root and root.IsValid():
        box = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]
                                ).ComputeWorldBound(root).ComputeAlignedRange()
        if not box.IsEmpty():
            lo, hi = box.GetMin(), box.GetMax()
            made["size_m"] = [round((hi[i] - lo[i]) * stage_mpu, 3) for i in range(3)]
            made["bottom_y_m"] = round(lo[1] * stage_mpu, 4)
    if notes:
        made["notes"] = notes
    return made


###### polyhaven.import_asset

def _import(*, asset_id: str, kind: str = "", resolution: str = "2k", target_path: str = "",
            assign_to: str = "", displacement_scale: float | None = None, **_: Any) -> dict:
    try:
        asset_id = polyhaven.valid_id(asset_id)
        meta = polyhaven.info(asset_id)
        real = {0: "hdris", 1: "textures", 2: "models"}.get(meta.get("type"))
        if real is None:
            raise polyhaven.PolyHavenError(f"{asset_id} is of an unknown kind ({meta.get('type')})")
        if kind and polyhaven.kind_of(kind) != real:
            raise polyhaven.PolyHavenError(f"{asset_id} is a {real[:-1]}, not a {polyhaven.kind_of(kind)[:-1]}")
        files = polyhaven.files(asset_id)
        with hou.undos.group(f"Copilot: Poly Haven {asset_id}"):
            if real == "hdris":
                made = _import_hdri(asset_id, resolution, target_path, files)
            elif real == "textures":
                made = _import_texture(asset_id, resolution, target_path, files, meta,
                                       assign_to, displacement_scale)
            else:
                made = _import_model(asset_id, resolution, target_path, files)
    except polyhaven.PolyHavenError as exc:
        _fail(exc)
    asked = str(resolution).lower()
    if made["resolution"] != asked:
        made.setdefault("notes", []).append(
            f"{asked} is not offered for {asset_id}: built at {made['resolution']}.")
    return {"asset_id": asset_id, "name": meta.get("name", asset_id), "kind": real[:-1],
            "build": made, "license": "CC0, free to use with no credit (polyhaven.com)",
            "authors": list((meta.get("authors") or {}).keys())}


register_handler("polyhaven.import_asset", _import)
