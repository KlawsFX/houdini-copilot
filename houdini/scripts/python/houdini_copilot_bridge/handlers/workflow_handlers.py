"""Higher-level composite workflow handlers for Houdini Copilot.

Provides tools that build entire node graphs in a single call --
complete simulation setups, material creation/assignment, SOP chain
building, and render configuration.
"""

from __future__ import annotations

# Built-in
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge.config import layout_if_enabled
from houdini_copilot_bridge import render_layers
from houdini_copilot_bridge.dispatcher import register_handler


###### Helpers

def _get_node(node_path: str) -> hou.Node:
    """Resolve a node path and raise a clear error if it does not exist."""
    node = hou.node(node_path)
    if node is None:
        raise ValueError(f"Node not found: {node_path}")
    return node


def _focus_network_editor(node: hou.Node) -> None:
    """Best-effort: layout the parent network, then pan the editor to *node*."""
    try:
        parent = node.parent()
        if parent is not None:
            layout_if_enabled(parent)
        for pane_tab in hou.ui.paneTabs():
            if pane_tab.type() == hou.paneTabType.NetworkEditor:
                if parent is not None:
                    pane_tab.cd(parent.path())
                pane_tab.setCurrentNode(node)
                pane_tab.homeToSelection()
                return
    except Exception:
        pass


def _ensure_obj_context() -> hou.Node:
    """Return the /obj context node."""
    obj = hou.node("/obj")
    if obj is None:
        raise ValueError("Cannot find /obj context")
    return obj


def _ensure_mat_context() -> hou.Node:
    """Return the /mat context node, creating it if necessary."""
    mat = hou.node("/mat")
    if mat is None:
        mat = hou.node("/").createNode("matnet", "mat")
        print("[workflow] Created /mat context")
    return mat


def _ensure_out_context() -> hou.Node:
    """Return the /out context node."""
    out = hou.node("/out")
    if out is None:
        raise ValueError("Cannot find /out context")
    return out


def _set_parm_safe(node: hou.Node, parm_name: str, value: Any) -> bool:
    """Set a parameter value if the parameter exists. Returns True on success."""
    parm = node.parm(parm_name)
    if parm is not None:
        try:
            parm.set(value)
            return True
        except Exception as e:
            print(f"[workflow] Warning: could not set {parm_name}={value} on {node.path()}: {e}")
            return False
    return False


###### workflow.setup_pyro_sim

def _init_smoke_source(pyrosource: "hou.Node") -> None:
    """Make a Pyro Source emit smoke: its Initialize > Source Smoke entry,
    which adds the density and temperature attributes the solver sources."""
    menu = pyrosource.parm("initialize")
    if menu is not None:
        try:
            menu.set("source")
            menu.pressButton()
        except Exception as e:
            print(f"[workflow] Warning: Source Smoke did not run: {e}")
    count = pyrosource.parm("attributes")
    if count is not None and count.eval() < 2:
        count.set(2)
        _set_parm_safe(pyrosource, "attribute1", "density")
        _set_parm_safe(pyrosource, "attribute2", "temperature")


def _create_filecache(geo: "hou.Node", name: str = "file_cache1") -> "hou.Node":
    try:
        return geo.createNode("filecache::2.0", name)
    except hou.OperationFailed:
        return geo.createNode("filecache", name)


def _source_bounds(source_path: str):
    """The bounding box of the source geometry, or None when it is missing."""
    node = hou.node(source_path)
    if node is None:
        return None
    try:
        if isinstance(node, hou.ObjNode):
            node = node.displayNode()
        geometry = node.geometry() if node is not None else None
        if geometry is None or not geometry.points():
            return None
        return geometry.boundingBox()
    except Exception:
        return None


def _setup_pyro_sim_sop(
    geo: "hou.Node",
    objmerge: "hou.Node",
    substeps: int,
    all_nodes: list[str],
) -> dict:
    """Build a SOP-level Pyro smoke simulation (Houdini 20+).

    pyrosource (Source Smoke) > volumerasterizeattributes > pyrosolver >
    filecache > pyrobakevolume. The solver sources volumes, so the points
    of the Pyro Source must be rasterized first; wired straight into the
    solver they emit nothing.

    Args:
        geo: Parent geometry node.
        objmerge: Object Merge SOP referencing the source geometry.
        substeps: Number of solver substeps.
        all_nodes: Accumulator list for created node paths.
    """
    print("[workflow] Creating Pyro Source SOP")
    pyrosource = geo.createNode("pyrosource", "pyro_source1")
    pyrosource.setInput(0, objmerge, 0)
    _init_smoke_source(pyrosource)
    all_nodes.append(pyrosource.path())

    print("[workflow] Creating Volume Rasterize Attributes SOP")
    rasterize = geo.createNode("volumerasterizeattributes", "rasterize1")
    rasterize.setInput(0, pyrosource, 0)
    _set_parm_safe(rasterize, "attributes", "density temperature")
    all_nodes.append(rasterize.path())

    print("[workflow] Creating Pyro Solver SOP")
    try:
        pyrosolver = geo.createNode("pyrosolver::3.0", "pyro_solver1")
    except hou.OperationFailed:
        pyrosolver = geo.createNode("pyrosolver", "pyro_solver1")
    pyrosolver.setInput(0, rasterize, 0)
    all_nodes.append(pyrosolver.path())
    _set_parm_safe(pyrosolver, "substeps", substeps)
    if pyrosolver.parm("divsize") is not None:
        _set_parm_safe(rasterize, "voxelsize", pyrosolver.evalParm("divsize"))

    print("[workflow] Creating File Cache SOP")
    filecache = _create_filecache(geo)
    filecache.setInput(0, pyrosolver, 0)
    all_nodes.append(filecache.path())

    # The look node gives the smoke its shading in the viewport and render.
    output = filecache
    look_path = None
    try:
        look = geo.createNode("pyrobakevolume", "pyro_look1")
        look.setInput(0, filecache, 0)
        all_nodes.append(look.path())
        look_path = look.path()
        output = look
    except hou.OperationFailed:
        print("[workflow] pyrobakevolume not available, displaying the cache")

    try:
        output.setDisplayFlag(True)
        output.setRenderFlag(True)
    except Exception:
        pass

    layout_if_enabled(geo)
    _focus_network_editor(output)
    print("[workflow] SOP-level Pyro setup complete")

    return {
        "success": True,
        "geo_path": geo.path(),
        "solver_path": pyrosolver.path(),
        "source_path": pyrosource.path(),
        "rasterize_path": rasterize.path(),
        "cache_path": filecache.path(),
        "look_path": look_path,
        "display_node": output.path(),
        "approach": "sop",
        "all_nodes": all_nodes,
    }


def _setup_pyro_sim_dop(
    geo: "hou.Node",
    objmerge: "hou.Node",
    substeps: int,
    all_nodes: list[str],
) -> dict:
    """Build a DOP-level Pyro simulation (fallback for older Houdini).

    Uses a DOP Network with smokeobject, sourcevolume, pyrosolver,
    and gasresizefluiddynamic.

    Args:
        geo: Parent geometry node.
        objmerge: Object Merge SOP referencing the source geometry.
        substeps: Number of DOP substeps.
        all_nodes: Accumulator list for created node paths.
    """
    # -- DOP Network
    print("[workflow] Creating DOP Network inside geo")
    dopnet = geo.createNode("dopnet", "dopnet1")
    all_nodes.append(dopnet.path())
    _set_parm_safe(dopnet, "substep", substeps)

    # -- Smoke Object
    print("[workflow] Creating smokeobject DOP")
    try:
        smokeobj = dopnet.createNode("smokeobject", "smokeobject1")
    except hou.OperationFailed:
        smokeobj = dopnet.createNode("smokeconfigureobject", "smokeobject1")
    all_nodes.append(smokeobj.path())

    # -- Source Volume
    print("[workflow] Creating source volume DOP")
    source_vol = None
    try:
        source_vol = dopnet.createNode("sourcevolume", "source_volume1")
        all_nodes.append(source_vol.path())
        # Point the source volume at the Object Merge SOP
        for parm_name in ("sop_path", "soppath", "geometry"):
            if _set_parm_safe(source_vol, parm_name, objmerge.path()):
                print(f"[workflow] Set source volume {parm_name} = {objmerge.path()}")
                break
    except hou.OperationFailed:
        print("[workflow] Warning: sourcevolume not available, skipping")

    # -- Pyro Solver
    print("[workflow] Creating pyrosolver DOP")
    try:
        pyrosolver = dopnet.createNode("pyrosolver::2.0", "pyrosolver1")
    except hou.OperationFailed:
        pyrosolver = dopnet.createNode("pyrosolver", "pyrosolver1")
    all_nodes.append(pyrosolver.path())

    # -- Resize Container
    print("[workflow] Creating resize container DOP")
    resize = None
    try:
        resize = dopnet.createNode("gasresizefluiddynamic", "resize_container1")
        all_nodes.append(resize.path())
    except hou.OperationFailed:
        print("[workflow] Warning: gasresizefluiddynamic not available, skipping")

    # -- Merge DOP to combine smoke object and source volume
    print("[workflow] Creating merge DOP and wiring solver chain")
    try:
        merge_dop = dopnet.createNode("merge", "merge1")
        merge_dop.setInput(0, smokeobj, 0)
        if source_vol is not None:
            merge_dop.setInput(1, source_vol, 0)
        pyrosolver.setInput(0, merge_dop, 0)
        all_nodes.append(merge_dop.path())
    except Exception as e:
        print(f"[workflow] Warning: merge DOP failed, wiring directly: {e}")
        pyrosolver.setInput(0, smokeobj, 0)

    if resize is not None:
        try:
            resize.setInput(0, pyrosolver, 0)
        except Exception as e:
            print(f"[workflow] Warning: could not wire resize container: {e}")

    # -- DOP Import SOP
    print("[workflow] Creating DOP Import SOP")
    dopimport = geo.createNode("dopimport", "dop_import1")
    _set_parm_safe(dopimport, "doppath", dopnet.path())
    all_nodes.append(dopimport.path())

    # -- File Cache
    print("[workflow] Creating File Cache SOP")
    try:
        filecache = geo.createNode("filecache::2.0", "file_cache1")
    except hou.OperationFailed:
        filecache = geo.createNode("filecache", "file_cache1")
    filecache.setInput(0, dopimport, 0)
    all_nodes.append(filecache.path())

    try:
        filecache.setDisplayFlag(True)
        filecache.setRenderFlag(True)
    except Exception:
        pass

    layout_if_enabled(geo)
    layout_if_enabled(dopnet)
    _focus_network_editor(filecache)
    print("[workflow] DOP-level Pyro setup complete")

    return {
        "success": True,
        "geo_path": geo.path(),
        "dop_path": dopnet.path(),
        "cache_path": filecache.path(),
        "approach": "dop",
        "all_nodes": all_nodes,
    }


# Pyro setups that ship with Houdini as tool recipes: the same networks the
# Pyro FX shelf builds, with sources, a tuned solver and a Pyro Bake Volume
# for the look. Each name is the last part of `sidefx::recipe::pyro::<name>`.
PYRO_PRESETS = (
    "aerialbarrage", "aerialexplosion", "aerialgroundbarrage", "billowysmoke",
    "bonfire", "bullethits", "candleflame", "debrisdust", "dryice",
    "dustfireball", "fireball", "fireballwithtrails", "gpugroundexplosion",
    "gputorch", "groundexplosion", "groundexplosiona", "groundexplosionb",
    "groundshockwave", "muzzleflash", "shockwavefireball", "smokelessflame",
    "spreadingfire", "staggeredgroundshockwaves", "stylizedfire",
    "synchronizedgroundshockwaves", "thrusterexhaust", "wispysmokea",
    "wispysmokeb",
)
_PYRO_SOURCE_TYPES = ("pyroburstsource", "pyrosource", "pyrosourcespread",
                      "pyrotrailpath", "pyrotrailsource")


def _base_type(node: "hou.Node") -> str:
    return node.type().name().split("::")[0]


def _pyro_preset_key(preset: str) -> str:
    """'Ground Explosion', 'ground_explosion' and 'groundexplosion' are one."""
    return "".join(ch for ch in str(preset).lower() if ch.isalnum())


def _setup_pyro_preset(preset: str, name: str) -> dict:
    """Build one of Houdini's own Pyro setups in a new geo container."""
    key = _pyro_preset_key(preset)
    if key not in PYRO_PRESETS:
        raise ValueError(
            f"Unknown pyro preset '{preset}'. Presets: " + ", ".join(PYRO_PRESETS))
    apply_recipe = getattr(getattr(hou, "data", None), "applyToolRecipe", None)
    if apply_recipe is None:
        raise ValueError(
            "This Houdini has no tool recipes, so pyro presets are not "
            "available. Build the setup from the pyro playbook instead.")

    geo = _ensure_obj_context().createNode("geo", name)
    for child in geo.children():
        child.destroy()
    has_ui = hou.isUIAvailable()
    mode = hou.updateModeSetting()
    try:
        apply_recipe("sidefx::recipe::pyro::" + key, parent=geo, prompt=False,
                     frame=False, skip_notes=True)
    except AttributeError:
        # Without a window the recipe fails after it has built the nodes,
        # when it looks for a network editor to place them in.
        if has_ui:
            geo.destroy()
            raise
    except Exception:
        geo.destroy()
        raise
    finally:
        # A recipe that stops half way leaves Houdini in Manual update mode.
        hou.setUpdateMode(mode)

    children = geo.children()
    if not children:
        geo.destroy()
        raise ValueError(
            f"The pyro preset '{key}' is not installed in this Houdini. "
            "Build the setup from the pyro playbook instead.")

    solvers = [c for c in children if _base_type(c) == "pyrosolver"]
    looks = [c for c in children if _base_type(c) == "pyrobakevolume"]
    sources = [c for c in children if _base_type(c) in _PYRO_SOURCE_TYPES]

    # Show the look, not the bare solver: fire and smoke colour come from it.
    display = geo.displayNode()
    if len(looks) == 1 and (display is None or _base_type(display) == "pyrosolver"):
        try:
            looks[0].setDisplayFlag(True)
            looks[0].setRenderFlag(True)
            display = looks[0]
        except Exception:
            pass

    def solver_info(node: "hou.Node") -> dict:
        info: dict = {"path": node.path()}
        for parm in ("divsize", "startframe", "substeps", "clampsize"):
            if node.parm(parm) is not None:
                info[parm] = node.evalParm(parm)
        size = node.parmTuple("maxsize")
        if size is not None:
            info["maxsize"] = [round(v, 3) for v in size.eval()]
        return info

    layout_if_enabled(geo)
    if display is not None:
        _focus_network_editor(display)
    print(f"[workflow] Pyro preset '{key}' built in {geo.path()}")

    return {
        "success": True,
        "preset": key,
        "geo_path": geo.path(),
        "solvers": [solver_info(s) for s in solvers],
        "look_nodes": [n.path() for n in looks],
        "source_nodes": [{"path": n.path(), "type": _base_type(n)} for n in sources],
        "display_node": display.path() if display is not None else None,
        "all_nodes": [geo.path()] + [c.path() for c in children],
        "network_description": (
            "This is Houdini's own tuned setup: sources, solver and look are "
            "wired and it simulates as it is. Shape it to the request by "
            "changing parameters on the source and solver nodes (count, "
            "placement, size and timing of the bursts, container, voxel "
            "size, soot, buoyancy) rather than rebuilding it. Judge and "
            "capture it at the display node, where the Pyro Bake Volume "
            "shows fire and smoke colour."),
    }


def _setup_pyro_sim(
    source_geo: str = "/obj/geo1/sphere1",
    container: str = "box",
    res_scale: float = 1.0,
    substeps: int = 1,
    name: str = "pyro_sim",
    preset: str = "",
    **_: Any,
) -> dict:
    """Build a complete Pyro smoke/fire simulation network.

    With a `preset`, builds that stock Houdini setup (see PYRO_PRESETS) and
    ignores `source_geo`.

    Tries the modern SOP-level approach first (Houdini 20+, using
    pyrosource + pyrosolver SOPs).  Falls back to the classic DOP
    approach (smokeobject + sourcevolume + pyrosolver DOPs) for
    older Houdini versions.

    Args:
        source_geo: Path to the source geometry SOP to drive the simulation.
        container: Container type hint (reserved for future use).
        res_scale: Resolution scale multiplier for the simulation.
        substeps: Number of DOP substeps or solver substeps.
        name: Name for the top-level geometry node.
    """
    if str(preset or "").strip():
        return _setup_pyro_preset(preset, name)

    obj = _ensure_obj_context()
    all_nodes: list[str] = []

    # -- Create top-level geo container
    print(f"[workflow] Creating geo node '{name}' under /obj")
    geo = obj.createNode("geo", name)
    for child in geo.children():
        child.destroy()
    all_nodes.append(geo.path())

    # -- Object Merge for source geometry
    print(f"[workflow] Creating Object Merge for source: {source_geo}")
    objmerge = geo.createNode("object_merge", "source_geo")
    _set_parm_safe(objmerge, "objpath1", source_geo)
    _set_parm_safe(objmerge, "xformtype", "local")
    all_nodes.append(objmerge.path())

    if hou.node(source_geo) is not None:
        print(f"[workflow] Source geometry found at {source_geo}")
    else:
        print(f"[workflow] Warning: source geometry '{source_geo}' not found, Object Merge created but path may need updating")

    # -- Try modern SOP-level Pyro first, fall back to DOP approach
    try:
        print("[workflow] Attempting SOP-level Pyro workflow (Houdini 20+)")
        result = _setup_pyro_sim_sop(geo, objmerge, substeps, all_nodes)
        print(f"[workflow] Pyro simulation '{name}' setup complete (SOP approach)")
    except hou.OperationFailed:
        print("[workflow] SOP-level Pyro not available, falling back to DOP approach")
        # Clean up any partially-created SOP nodes (keep geo and objmerge)
        for child in geo.children():
            if child != objmerge:
                try:
                    if child.type().name() not in ("object_merge",):
                        child.destroy()
                except Exception:
                    pass

        result = _setup_pyro_sim_dop(geo, objmerge, substeps, all_nodes)
        print(f"[workflow] Pyro simulation '{name}' setup complete (DOP approach)")

    # Augment the result with source wiring info so the AI client
    # understands the network and does not try to re-wire things.
    source_found = hou.node(source_geo) is not None
    result["objmerge_path"] = objmerge.path()
    result["source_geo"] = source_geo
    result["source_geo_found"] = source_found
    result["network_description"] = (
        f"The Pyro network is fully wired and ready to simulate. "
        f"Source geometry is referenced via the Object Merge SOP at "
        f"{objmerge.path()} (parameter 'objpath1' = '{source_geo}'). "
        + (
            "The source geometry was found and connected successfully. "
            if source_found
            else f"WARNING: source geometry '{source_geo}' was NOT found. "
            f"Update the 'objpath1' parameter on {objmerge.path()} to "
            f"point to a valid SOP path. "
        )
        + "No additional wiring is needed."
    )
    return result


###### workflow.setup_rbd_sim

def _setup_rbd_sim(
    geo_path: str = "/obj/geo1",
    ground: bool = True,
    pieces_type: str = "voronoi",
    name: str = "rbd_sim",
    **_: Any,
) -> dict:
    """Build a complete RBD (rigid body dynamics) simulation network.

    Creates a geometry node with a DOP Network, RBD solver, optional
    voronoi fracture, optional ground plane, and a File Cache output.

    Args:
        geo_path: Path to the source geometry object.
        ground: If True, add a ground plane to the simulation.
        pieces_type: Fracture method -- "voronoi" adds a Voronoi Fracture SOP.
        name: Name for the top-level geometry node.
    """
    obj = _ensure_obj_context()
    all_nodes: list[str] = []

    # -- Step 1: Create geo container
    print(f"[workflow] Creating geo node '{name}' under /obj")
    geo = obj.createNode("geo", name)
    for child in geo.children():
        child.destroy()
    all_nodes.append(geo.path())

    # -- Step 2: Object Merge source
    print(f"[workflow] Creating Object Merge for source: {geo_path}")
    objmerge = geo.createNode("object_merge", "source_geo")
    _set_parm_safe(objmerge, "objpath1", geo_path)
    all_nodes.append(objmerge.path())
    last_sop = objmerge

    # -- Step 3: Optional fracture. rbdmaterialfracture is the modern
    # one-input choice whose outputs (geometry/constraints/proxy) feed the
    # Bullet solver directly. Plain voronoifracture REQUIRES cell points
    # on its second input — wiring it alone leaves an uncookable network.
    fracture = None
    if pieces_type == "voronoi":
        try:
            print("[workflow] Creating RBD Material Fracture SOP")
            fracture = geo.createNode("rbdmaterialfracture", "fracture1")
            fracture.setInput(0, last_sop, 0)
            all_nodes.append(fracture.path())
            last_sop = fracture
        except hou.OperationFailed:
            print("[workflow] rbdmaterialfracture unavailable, using scatter + voronoifracture")
            scatter = geo.createNode("scatter", "cell_points")
            scatter.setInput(0, last_sop, 0)
            _set_parm_safe(scatter, "npts", 30)
            voronoi = geo.createNode("voronoifracture", "voronoi_fracture1")
            voronoi.setInput(0, last_sop, 0)
            voronoi.setInput(1, scatter, 0)
            all_nodes.extend([scatter.path(), voronoi.path()])
            last_sop = voronoi

    # -- Step 4: Solver. Prefer the SOP-level Bullet solver (Houdini
    # 18.5+): it simulates its input directly, applies gravity, and has a
    # built-in ground plane — no DOP wiring to get wrong.
    solver_path = None
    try:
        solver = geo.createNode("rbdbulletsolver", "rbd_solver1")
    except hou.OperationFailed:
        solver = None

    if solver is not None:
        print("[workflow] Creating SOP-level RBD Bullet Solver")
        solver.setInput(0, last_sop, 0)
        if fracture is not None and fracture.type().name().startswith(
            "rbdmaterialfracture"
        ):
            # Outputs line up 1:1 with the solver's first three inputs.
            solver.setInput(1, fracture, 1)
            solver.setInput(2, fracture, 2)
        _set_parm_safe(solver, "useground", 1 if ground else 0)
        all_nodes.append(solver.path())
        solver_path = solver.path()
        last_sop = solver
    else:
        # Legacy DOP fallback: the packed object must point at the SOP
        # geometry, and object + ground must merge into the solver chain.
        print("[workflow] Creating DOP Network (SOP solver unavailable)")
        dopnet = geo.createNode("dopnet", "dopnet1")
        all_nodes.append(dopnet.path())
        solver_path = dopnet.path()

        rbdobj = dopnet.createNode("rbdpackedobject", "rbdobject1")
        for parm_name in ("soppath", "sop_path"):
            if _set_parm_safe(rbdobj, parm_name, last_sop.path()):
                break
        all_nodes.append(rbdobj.path())

        rbdsolver = dopnet.createNode("rbdsolver", "rbdsolver1")
        all_nodes.append(rbdsolver.path())

        merge_dop = dopnet.createNode("merge", "merge1")
        merge_dop.setInput(0, rbdobj, 0)
        if ground:
            groundplane = dopnet.createNode("groundplane", "groundplane1")
            merge_dop.setInput(1, groundplane, 0)
            all_nodes.append(groundplane.path())
        rbdsolver.setInput(0, merge_dop, 0)
        gravity = dopnet.createNode("gravity", "gravity1")
        gravity.setInput(0, rbdsolver, 0)
        gravity.setDisplayFlag(True)
        all_nodes.append(gravity.path())

        dopimport = geo.createNode("dopimport", "dop_import1")
        _set_parm_safe(dopimport, "doppath", dopnet.path())
        dopimport.setInput(0, last_sop, 0)
        all_nodes.append(dopimport.path())
        last_sop = dopimport

    # -- Step 5: File Cache
    print("[workflow] Creating File Cache SOP")
    try:
        filecache = geo.createNode("filecache", "file_cache1")
    except hou.OperationFailed:
        filecache = geo.createNode("filecache::2.0", "file_cache1")
    filecache.setInput(0, last_sop, 0)
    all_nodes.append(filecache.path())

    try:
        filecache.setDisplayFlag(True)
        filecache.setRenderFlag(True)
    except Exception:
        pass

    # -- Step 6: Layout
    print("[workflow] Laying out nodes")
    layout_if_enabled(geo)
    _focus_network_editor(filecache)

    print(f"[workflow] RBD simulation '{name}' setup complete")

    return {
        "success": True,
        "geo_path": geo.path(),
        "solver_path": solver_path,
        "cache_path": filecache.path(),
        "all_nodes": all_nodes,
    }


###### workflow.setup_flip_sim

def _setup_flip_sim(
    source_geo: str = "/obj/geo1/sphere1",
    domain: str = "box",
    particle_sep: float = 0.05,
    name: str = "flip_sim",
    **_: Any,
) -> dict:
    """Build a complete SOP-level FLIP fluid simulation network.

    object_merge > flipcontainer > flipboundary (the source) > flipsolver >
    filecache. The container is sized around the source with its floor at
    the ground, so the fluid falls and is caught.

    Args:
        source_geo: Path to the geometry that emits fluid.
        domain: Domain type hint (reserved for future use).
        particle_sep: Particle separation distance for the FLIP sim.
        name: Name for the top-level geometry node.
    """
    obj = _ensure_obj_context()
    sop_types = hou.sopNodeTypeCategory().nodeTypes()
    missing = [t for t in ("flipcontainer", "flipboundary", "flipsolver")
               if t not in sop_types]
    if missing:
        raise ValueError(
            "This Houdini has no SOP-level FLIP nodes (" + ", ".join(missing)
            + "), so setup_flip_sim cannot build a working setup here.")
    all_nodes: list[str] = []

    print(f"[workflow] Creating geo node '{name}' under /obj")
    geo = obj.createNode("geo", name)
    for child in geo.children():
        child.destroy()
    all_nodes.append(geo.path())

    print(f"[workflow] Creating Object Merge for source: {source_geo}")
    objmerge = geo.createNode("object_merge", "source_geo")
    _set_parm_safe(objmerge, "objpath1", source_geo)
    _set_parm_safe(objmerge, "xformtype", "local")
    all_nodes.append(objmerge.path())

    print("[workflow] Creating FLIP Container SOP")
    container = geo.createNode("flipcontainer", "flip_container1")
    _set_parm_safe(container, "particlesep", particle_sep)
    all_nodes.append(container.path())

    # Size the tank around the source: room to spread sideways, floor at
    # the ground (or below the source if it starts under it).
    bounds = _source_bounds(source_geo)
    source_found = bounds is not None
    floor = 0.0
    if source_found:
        size = bounds.sizevec()
        center = bounds.center()
        floor = min(0.0, bounds.minvec()[1])
        top = bounds.maxvec()[1] + max(size[1], 1.0)
        tank = (max(4.0, size[0] * 4.0), top - floor, max(4.0, size[2] * 4.0))
        try:
            container.parmTuple("size").set(tank)
            container.parmTuple("t").set(
                (center[0], floor + tank[1] / 2.0, center[2]))
        except Exception as e:
            print(f"[workflow] Warning: could not size the container: {e}")
    else:
        print(f"[workflow] Warning: source geometry '{source_geo}' not found")

    print("[workflow] Creating FLIP Boundary SOP (source)")
    source = geo.createNode("flipboundary", "flip_source1")
    for index in range(3):
        source.setInput(index, container, index)
    source.setInput(3, objmerge, 0)
    _set_parm_safe(source, "type", "source")
    all_nodes.append(source.path())

    print("[workflow] Creating FLIP Solver SOP")
    solver = geo.createNode("flipsolver", "flip_solver1")
    for index in range(3):
        solver.setInput(index, source, index)
    # The container's own walls sit a little outside its size, so the floor
    # is the solver's ground plane.
    if _set_parm_safe(solver, "useground", "ground"):
        _set_parm_safe(solver, "ground_posy", floor)
    all_nodes.append(solver.path())

    print("[workflow] Creating File Cache SOP")
    filecache = _create_filecache(geo)
    filecache.setInput(0, solver, 0)
    all_nodes.append(filecache.path())

    try:
        filecache.setDisplayFlag(True)
        filecache.setRenderFlag(True)
    except Exception:
        pass

    layout_if_enabled(geo)
    _focus_network_editor(filecache)
    print(f"[workflow] FLIP simulation '{name}' setup complete")

    return {
        "success": True,
        "geo_path": geo.path(),
        "solver_path": solver.path(),
        "container_path": container.path(),
        "source_path": source.path(),
        "objmerge_path": objmerge.path(),
        "cache_path": filecache.path(),
        "source_geo": source_geo,
        "source_geo_found": source_found,
        "particle_sep": particle_sep,
        "container_size": [round(v, 3) for v in container.parmTuple("size").eval()],
        "all_nodes": all_nodes,
        "network_description": (
            "A SOP-level FLIP setup: the Object Merge feeds input 4 of the "
            "FLIP Boundary, which emits fluid from that shape every frame "
            "into the FLIP Container; the FLIP Solver simulates it. The "
            "container walls and the solver's ground plane hold the fluid. "
            "Particle Separation "
            "(particlesep) on the container sets resolution and cost. The "
            "output is points plus surface and vel volumes; add a "
            "particlefluidsurface after the cache to mesh it."
            + ("" if source_found else
               f" WARNING: source geometry '{source_geo}' was NOT found. "
               f"Set 'objpath1' on {objmerge.path()} and size the container.")),
    }


###### workflow.setup_vellum_sim

def _setup_vellum_sim(
    geo_path: str = "/obj/geo1",
    sim_type: str = "cloth",
    substeps: int = 5,
    name: str = "vellum_sim",
    **_: Any,
) -> dict:
    """Build a complete Vellum simulation network.

    object_merge > Vellum Constraints for the type > vellumsolver (with a
    ground plane) > filecache.

    - cloth: Vellum Constraints set to Cloth.
    - hair: Vellum Constraints set to Hair (the source must be curves).
    - softbody: Cloth constraints plus Struts, which hold the volume.
    - grain: Vellum Configure Grain, filling the source shape with grains.

    Args:
        geo_path: Path to the source geometry object.
        sim_type: Simulation type -- "cloth", "hair", "grain", or "softbody".
        substeps: Number of solver substeps.
        name: Name for the top-level geometry node.
    """
    obj = _ensure_obj_context()
    all_nodes: list[str] = []

    valid_types = ("cloth", "hair", "grain", "softbody")
    if sim_type not in valid_types:
        raise ValueError(f"Invalid sim_type '{sim_type}'. Must be one of: {valid_types}")

    print(f"[workflow] Creating geo node '{name}' under /obj")
    geo = obj.createNode("geo", name)
    for child in geo.children():
        child.destroy()
    all_nodes.append(geo.path())

    print(f"[workflow] Creating Object Merge for source: {geo_path}")
    objmerge = geo.createNode("object_merge", "source_geo")
    _set_parm_safe(objmerge, "objpath1", geo_path)
    _set_parm_safe(objmerge, "xformtype", "local")
    all_nodes.append(objmerge.path())

    source_found = hou.node(geo_path) is not None
    if not source_found:
        print(f"[workflow] Warning: source geometry '{geo_path}' not found -- Object Merge created but path may need updating")

    def constraints(node_name: str, kind: str, upstream: "hou.Node",
                    first: bool) -> "hou.Node":
        node = geo.createNode("vellumconstraints", node_name)
        node.setInput(0, upstream, 0)
        if not first:
            node.setInput(1, upstream, 1)
        if not _set_parm_safe(node, "constrainttype", kind):
            raise ValueError(
                f"Vellum Constraints has no '{kind}' type in this Houdini.")
        all_nodes.append(node.path())
        return node

    print(f"[workflow] Creating Vellum constraints ({sim_type})")
    try:
        if sim_type == "grain":
            vellum_configure = geo.createNode(
                "vellumconstraints_grain", "vellum_grain1")
            vellum_configure.setInput(0, objmerge, 0)
            # Fill the shape with grains instead of using its surface points.
            _set_parm_safe(vellum_configure, "createpoints", 1)
            all_nodes.append(vellum_configure.path())
            last = vellum_configure
        elif sim_type == "softbody":
            vellum_configure = constraints("vellum_cloth1", "cloth", objmerge, True)
            last = constraints("vellum_struts1", "struts", vellum_configure, False)
        else:
            vellum_configure = constraints(
                f"vellum_{sim_type}1", sim_type, objmerge, True)
            last = vellum_configure
    except hou.OperationFailed as e:
        geo.destroy()
        raise ValueError(f"Could not create the Vellum {sim_type} setup: {e}")

    print("[workflow] Creating Vellum Solver SOP")
    try:
        vellum_solver = geo.createNode("vellumsolver", "vellum_solver1")
    except hou.OperationFailed:
        vellum_solver = geo.createNode("vellumsolver::2.0", "vellum_solver1")
    vellum_solver.setInput(0, last, 0)
    vellum_solver.setInput(1, last, 1)
    all_nodes.append(vellum_solver.path())
    _set_parm_safe(vellum_solver, "substeps", substeps)
    # Without a floor everything falls for ever.
    ground = _set_parm_safe(vellum_solver, "useground", 1)

    print("[workflow] Creating File Cache SOP")
    filecache = _create_filecache(geo)
    filecache.setInput(0, vellum_solver, 0)
    all_nodes.append(filecache.path())

    try:
        filecache.setDisplayFlag(True)
        filecache.setRenderFlag(True)
    except Exception:
        pass

    layout_if_enabled(geo)
    _focus_network_editor(filecache)
    print(f"[workflow] Vellum simulation '{name}' ({sim_type}) setup complete")

    return {
        "success": True,
        "geo_path": geo.path(),
        "solver_path": vellum_solver.path(),
        "configure_path": vellum_configure.path(),
        "constraints_path": last.path(),
        "objmerge_path": objmerge.path(),
        "cache_path": filecache.path(),
        "sim_type": sim_type,
        "ground_plane": ground,
        "source_geo_found": source_found,
        "all_nodes": all_nodes,
    }


###### workflow.create_material

def _create_material(
    name: str = "material1",
    mat_type: str = "principled",
    base_color: list = None,
    roughness: float = 0.5,
    metallic: float = 0.0,
    opacity: float = 1.0,
    **_: Any,
) -> dict:
    """Create a material/shader in the /mat context.

    Supports principled shader and MaterialX standard surface.

    Args:
        name: Name for the material subnet/node.
        mat_type: Material type -- "principled" or "materialx".
        base_color: Optional [R, G, B] base color (0.0-1.0 each).
        roughness: Surface roughness (0.0 = mirror, 1.0 = diffuse).
        metallic: Metallic factor (0.0 = dielectric, 1.0 = metal).
        opacity: Opacity (0.0 = transparent, 1.0 = opaque).
    """
    mat = _ensure_mat_context()

    if mat_type == "principled":
        # -- Principled Shader
        print(f"[workflow] Creating principled shader '{name}' in /mat")
        try:
            shader = mat.createNode("principledshader", name)
        except hou.OperationFailed:
            shader = mat.createNode("principledshader::2.0", name)

        if base_color is not None and len(base_color) >= 3:
            print(f"[workflow] Setting base color to {base_color}")
            _set_parm_safe(shader, "basecolorr", base_color[0])
            _set_parm_safe(shader, "basecolorg", base_color[1])
            _set_parm_safe(shader, "basecolorb", base_color[2])

        print(f"[workflow] Setting roughness={roughness}, metallic={metallic}, opacity={opacity}")
        _set_parm_safe(shader, "rough", roughness)
        _set_parm_safe(shader, "metallic", metallic)
        _set_parm_safe(shader, "opac", opacity)

        shader_path = shader.path()

    elif mat_type == "materialx":
        # -- MaterialX Standard Surface
        print(f"[workflow] Creating MaterialX standard surface '{name}' in /mat")
        try:
            shader = mat.createNode("mtlxstandard_surface", name)
        except hou.OperationFailed:
            try:
                shader = mat.createNode("mtlxsurface", name)
            except hou.OperationFailed:
                # Fallback: create a subnet with materialx nodes
                shader = mat.createNode("subnet", name)
                print("[workflow] Warning: MaterialX node types not directly available, created subnet")

        if base_color is not None and len(base_color) >= 3:
            print(f"[workflow] Setting base color to {base_color}")
            _set_parm_safe(shader, "base_colorr", base_color[0])
            _set_parm_safe(shader, "base_colorg", base_color[1])
            _set_parm_safe(shader, "base_colorb", base_color[2])

        print(f"[workflow] Setting roughness={roughness}, metallic={metallic}, opacity={opacity}")
        _set_parm_safe(shader, "specular_roughness", roughness)
        _set_parm_safe(shader, "metalness", metallic)
        _set_parm_safe(shader, "opacity", opacity)

        shader_path = shader.path()

    else:
        raise ValueError(f"Unknown mat_type '{mat_type}'. Must be 'principled' or 'materialx'.")

    layout_if_enabled(mat)
    _focus_network_editor(shader)

    print(f"[workflow] Material '{name}' created at {shader_path}")

    return {
        "success": True,
        "material_path": shader_path,
        "shader_node_path": shader_path,
        "type": mat_type,
    }


###### workflow.assign_material

def _assign_material(
    geo_path: str,
    material_path: str,
    **_: Any,
) -> dict:
    """Assign a material to a geometry node.

    Creates a Material SOP at the end of the SOP chain inside the
    geometry node, sets the material path, and enables the display flag.

    Args:
        geo_path: Path to the geometry Object node (e.g. "/obj/geo1").
        material_path: Path to the material to assign (e.g. "/mat/material1").
    """
    print(f"[workflow] Assigning material '{material_path}' to '{geo_path}'")

    geo = _get_node(geo_path)

    # Determine the SOP-level parent -- if geo_path points to an Object-level
    # node we work inside it; if it already points to a SOP network, use it.
    category = geo.type().category().name()
    if category == "Object":
        sop_parent = geo
    elif category == "Sop":
        sop_parent = geo.parent()
    else:
        sop_parent = geo

    # Find the last displayed SOP
    print("[workflow] Finding last displayed SOP")
    last_displayed = None
    for child in sop_parent.children():
        try:
            if child.isDisplayFlagSet():
                last_displayed = child
        except Exception:
            pass

    # If no display flag found, pick the last child
    if last_displayed is None:
        children = list(sop_parent.children())
        if children:
            last_displayed = children[-1]

    # -- Create Material SOP
    print("[workflow] Creating Material SOP")
    mat_sop = sop_parent.createNode("material", "material1")

    # Wire after last displayed SOP
    if last_displayed is not None:
        print(f"[workflow] Wiring Material SOP after {last_displayed.path()}")
        mat_sop.setInput(0, last_displayed, 0)

    # Set material path
    print(f"[workflow] Setting shop_materialpath1 to {material_path}")
    _set_parm_safe(mat_sop, "shop_materialpath1", material_path)

    # Set display and render flags
    try:
        mat_sop.setDisplayFlag(True)
        mat_sop.setRenderFlag(True)
    except Exception:
        pass

    layout_if_enabled(sop_parent)
    _focus_network_editor(mat_sop)

    print(f"[workflow] Material assigned: {mat_sop.path()} -> {material_path}")

    return {
        "success": True,
        "material_sop_path": mat_sop.path(),
        "material_path": material_path,
    }


###### workflow.build_sop_chain

def _build_sop_chain(
    parent_path: str = "/obj/geo1",
    steps: list = None,
    **_: Any,
) -> dict:
    """Build a sequential chain of SOPs inside a network.

    Each step dict specifies a node type and optional name/params.
    Nodes are wired sequentially (output 0 -> input 0).

    Args:
        parent_path: Path to the parent SOP network.
        steps: List of step dicts, each with keys:
               - "type" (str): Node type to create (required).
               - "name" (str): Optional node name.
               - "params" (dict): Optional parameter values to set.
    """
    if steps is None or len(steps) == 0:
        raise ValueError("steps list is required and must not be empty")

    parent = _get_node(parent_path)
    created_nodes: list[dict] = []
    prev_node = None

    for i, step in enumerate(steps):
        node_type = step.get("type")
        if node_type is None:
            raise ValueError(f"Step {i} is missing required 'type' key")

        node_name = step.get("name")
        params = step.get("params", {})

        print(f"[workflow] Step {i + 1}/{len(steps)}: Creating '{node_type}'" +
              (f" (name='{node_name}')" if node_name else ""))

        try:
            node = parent.createNode(node_type, node_name=node_name)
        except hou.OperationFailed as e:
            raise ValueError(
                f"Failed to create node of type '{node_type}' at step {i + 1}: {e}"
            )

        # Wire to previous node
        if prev_node is not None:
            try:
                node.setInput(0, prev_node, 0)
            except Exception as e:
                print(f"[workflow] Warning: could not wire step {i + 1} to previous node: {e}")

        # Set parameters
        if params:
            print(f"[workflow] Setting {len(params)} parameter(s) on {node.path()}")
            for parm_name, parm_value in params.items():
                _set_parm_safe(node, parm_name, parm_value)

        created_nodes.append({
            "path": node.path(),
            "type": node.type().name(),
            "name": node.name(),
        })
        prev_node = node

    # Set display flag on last node
    if prev_node is not None:
        try:
            prev_node.setDisplayFlag(True)
            prev_node.setRenderFlag(True)
            print(f"[workflow] Display flag set on {prev_node.path()}")
        except Exception:
            pass

    # Layout
    print("[workflow] Laying out nodes")
    layout_if_enabled(parent)
    if prev_node is not None:
        _focus_network_editor(prev_node)

    print(f"[workflow] SOP chain built: {len(created_nodes)} node(s)")

    return {
        "success": True,
        "nodes": created_nodes,
        "displayed": prev_node.path() if prev_node else None,
    }


###### workflow.setup_render

def _setup_render(
    renderer: str = "karma",
    camera: str = None,
    output_path: str = "$HIP/render/output.$F4.exr",
    resolution: list = None,
    samples: int = 64,
    name: str = "render1",
    **_: Any,
) -> dict:
    """Set up a complete render configuration.

    Creates a camera (if none specified), a ROP node in /out, and
    configures output path, resolution, and sample count.

    Args:
        renderer: Renderer to use -- "karma" or "mantra".
        camera: Path to an existing camera. If None, creates one in /obj.
        output_path: Output image file path (supports Houdini variables).
        resolution: [width, height] resolution (default: [1920, 1080]).
        samples: Number of render samples.
        name: Name for the ROP node.
    """
    if resolution is None:
        resolution = [1920, 1080]

    obj = _ensure_obj_context()
    out = _ensure_out_context()
    all_nodes: list[str] = []

    # -- Step 1: Camera
    if camera is None:
        print("[workflow] Creating camera at /obj")
        cam = obj.createNode("cam", "render_cam")
        camera = cam.path()
        all_nodes.append(camera)

        # Set reasonable defaults
        _set_parm_safe(cam, "resx", resolution[0])
        _set_parm_safe(cam, "resy", resolution[1])
        print(f"[workflow] Camera created at {camera}")
    else:
        print(f"[workflow] Using existing camera: {camera}")
        if hou.node(camera) is None:
            print(f"[workflow] Warning: camera '{camera}' not found -- ROP will reference it anyway")

    # -- Step 2: ROP node
    if renderer == "karma":
        print(f"[workflow] Creating Karma ROP '{name}' in /out")
        try:
            rop = out.createNode("karma", name)
        except hou.OperationFailed:
            try:
                rop = out.createNode("karma::2.0", name)
            except hou.OperationFailed:
                rop = out.createNode("usdrender_rop", name)
                print("[workflow] Warning: karma ROP not available, using usdrender_rop")
    elif renderer == "mantra":
        print(f"[workflow] Creating Mantra ROP '{name}' in /out")
        try:
            rop = out.createNode("ifd", name)
        except hou.OperationFailed:
            rop = out.createNode("mantra", name)
    else:
        raise ValueError(f"Unknown renderer '{renderer}'. Must be 'karma' or 'mantra'.")

    render_layers.add(rop)
    all_nodes.append(rop.path())

    # -- Step 3: Configure output path
    print(f"[workflow] Setting output path: {output_path}")
    # Try common parameter names for different ROP types
    output_set = False
    for parm_name in ("picture", "vm_picture", "outputimage", "ar_picture"):
        if _set_parm_safe(rop, parm_name, output_path):
            output_set = True
            break
    if not output_set:
        print("[workflow] Warning: could not find output path parameter on ROP")

    # -- Step 4: Configure resolution
    print(f"[workflow] Setting resolution: {resolution[0]}x{resolution[1]}")
    # Resolution can be on the ROP or on the camera
    _set_parm_safe(rop, "resx", resolution[0])
    _set_parm_safe(rop, "resy", resolution[1])
    _set_parm_safe(rop, "res_overridex", resolution[0])
    _set_parm_safe(rop, "res_overridey", resolution[1])

    # -- Step 5: Configure samples
    print(f"[workflow] Setting samples: {samples}")
    for parm_name in ("vm_samples", "samples", "samplesperpixel", "vm_samplesx", "karma_samples"):
        _set_parm_safe(rop, parm_name, samples)

    # -- Step 6: Set camera path
    print(f"[workflow] Setting camera: {camera}")
    for parm_name in ("camera", "cam", "viewcamera"):
        if _set_parm_safe(rop, parm_name, camera):
            break

    # Layout
    layout_if_enabled(out)
    _focus_network_editor(rop)

    print(f"[workflow] Render setup '{name}' complete ({renderer})")

    return {
        "success": True,
        "rop_path": rop.path(),
        "camera_path": camera,
        "output_path": output_path,
        "renderer": renderer,
        "resolution": resolution,
        "samples": samples,
        "all_nodes": all_nodes,
    }


###### Registration

register_handler("workflow.setup_pyro_sim", _setup_pyro_sim)
register_handler("workflow.setup_rbd_sim", _setup_rbd_sim)
register_handler("workflow.setup_flip_sim", _setup_flip_sim)
register_handler("workflow.setup_vellum_sim", _setup_vellum_sim)
register_handler("workflow.create_material", _create_material)
register_handler("workflow.assign_material", _assign_material)
register_handler("workflow.build_sop_chain", _build_sop_chain)
register_handler("workflow.setup_render", _setup_render)
