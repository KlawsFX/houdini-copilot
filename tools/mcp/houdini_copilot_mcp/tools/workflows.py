"""MCP tool wrappers for higher-level composite workflow operations.

Each tool delegates to the corresponding handler running inside Houdini
via the HTTP bridge.  These tools build entire node graphs in a single
call -- complete simulation setups, material creation/assignment, SOP
chain building, and render configuration.
"""

from __future__ import annotations

# Built-in
from typing import Any, Optional

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def setup_pyro_sim(
    ctx: Context,
    source_geo: str = "/obj/geo1/sphere1",
    container: str = "box",
    res_scale: float = 1.0,
    substeps: int = 1,
    name: str = "pyro_sim",
    preset: str = "",
) -> dict:
    """Build a Pyro smoke/fire simulation network in one call.

    For explosions, fireballs, shockwaves, fires and smoke, pass `preset`: it
    builds Houdini's own tuned setup (sources, solver, and a Pyro Bake Volume
    that gives fire and smoke their colour) in a new geo, ready to simulate.
    Pick the preset nearest the request or reference, then change parameters
    on its nodes; do not hand-wire these effects from bare nodes. Presets:
    groundexplosion, groundexplosiona, groundexplosionb, gpugroundexplosion,
    aerialexplosion, aerialbarrage, aerialgroundbarrage, fireball,
    fireballwithtrails, dustfireball, shockwavefireball, groundshockwave,
    staggeredgroundshockwaves, synchronizedgroundshockwaves, muzzleflash,
    bullethits, debrisdust, bonfire, candleflame, smokelessflame,
    spreadingfire, stylizedfire, gputorch, thrusterexhaust, billowysmoke,
    wispysmokea, wispysmokeb, dryice.

    Without a preset, builds a plain pyrosource + pyrosolver chain that emits
    smoke from `source_geo`.

    Args:
        source_geo: Source SOP path (ignored with a preset).
        container: Container type.
        res_scale: Resolution scale multiplier.
        substeps: Solver substeps (ignored with a preset).
        name: Top-level geo node name.
        preset: Stock setup to build, from the list above.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.setup_pyro_sim",
        {
            "source_geo": source_geo,
            "container": container,
            "res_scale": res_scale,
            "substeps": substeps,
            "name": name,
            "preset": preset,
        },
    )


@mcp.tool()
async def setup_rbd_sim(
    ctx: Context,
    geo_path: str = "/obj/geo1",
    ground: bool = True,
    pieces_type: str = "voronoi",
    name: str = "rbd_sim",
) -> dict:
    """Build an RBD rigid-body simulation network with fracture and solver.

    Preferred over manual DOP wiring — builds the entire RBD network in one call.
    For source geometry, build SOP chains with native nodes (voronoifracture,
    booleanfracture, rbdmaterialfracture) instead of VEX.

    Args:
        geo_path: Source geometry object path.
        ground: Add a ground plane.
        pieces_type: Fracture method ("voronoi").
        name: Top-level geo node name.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.setup_rbd_sim",
        {
            "geo_path": geo_path,
            "ground": ground,
            "pieces_type": pieces_type,
            "name": name,
        },
    )


@mcp.tool()
async def setup_flip_sim(
    ctx: Context,
    source_geo: str = "/obj/geo1/sphere1",
    domain: str = "box",
    particle_sep: float = 0.05,
    name: str = "flip_sim",
) -> dict:
    """Build a FLIP fluid simulation network from source geometry.

    Builds the SOP-level chain in one call: flipcontainer sized around the
    source, flipboundary emitting fluid from it every frame, flipsolver with
    a ground plane, and an unwritten filecache. Preferred over wiring it by
    hand. For a fixed blob instead of a pour, swap the flipboundary for a
    flipsource.

    Args:
        source_geo: Source SOP path (a closed shape).
        domain: Domain type.
        particle_sep: Particle separation distance.
        name: Top-level geo node name.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.setup_flip_sim",
        {
            "source_geo": source_geo,
            "domain": domain,
            "particle_sep": particle_sep,
            "name": name,
        },
    )


@mcp.tool()
async def setup_vellum_sim(
    ctx: Context,
    geo_path: str = "/obj/geo1",
    sim_type: str = "cloth",
    substeps: int = 5,
    name: str = "vellum_sim",
) -> dict:
    """Build a Vellum simulation network with configure node and solver.

    Builds the SOP-level chain in one call: Vellum Constraints for the type
    (cloth; hair, which needs curves; softbody as cloth plus struts; grain,
    which fills the shape with grains), a Vellum Solver with a ground plane,
    and an unwritten filecache. Preferred over wiring it by hand.

    Args:
        geo_path: Source geometry object path.
        sim_type: Simulation type ("cloth", "hair", "grain", "softbody").
        substeps: Solver substeps.
        name: Top-level geo node name.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.setup_vellum_sim",
        {
            "geo_path": geo_path,
            "sim_type": sim_type,
            "substeps": substeps,
            "name": name,
        },
    )


@mcp.tool()
async def create_material(
    ctx: Context,
    name: str = "material1",
    mat_type: str = "principled",
    base_color: Optional[list[float]] = None,
    roughness: float = 0.5,
    metallic: float = 0.0,
    opacity: float = 1.0,
) -> dict:
    """Create a material in /mat with configurable surface properties.

    Args:
        name: Material node name.
        mat_type: Material type ("principled", "materialx").
        base_color: [R, G, B] base color, 0-1 per channel.
        roughness: Surface roughness, 0-1.
        metallic: Metallic factor, 0-1.
        opacity: Opacity, 0-1.
    """
    bridge = _get_bridge(ctx)
    params: dict = {
        "name": name,
        "mat_type": mat_type,
        "roughness": roughness,
        "metallic": metallic,
        "opacity": opacity,
    }
    if base_color is not None:
        params["base_color"] = base_color
    return await bridge.execute("workflow.create_material", params)


@mcp.tool()
async def assign_material(
    ctx: Context,
    geo_path: str,
    material_path: str,
) -> dict:
    """Assign a material to a geometry node via a Material SOP.

    Args:
        geo_path: Target geometry node path.
        material_path: Material to assign.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.assign_material",
        {
            "geo_path": geo_path,
            "material_path": material_path,
        },
    )


@mcp.tool()
async def build_sop_chain(
    ctx: Context,
    parent_path: str = "/obj/geo1",
    steps: Optional[list[dict[str, Any]]] = None,
) -> dict:
    """Build a sequential chain of SOP nodes wired together in a single call.

    PREFERRED over individual create_node calls for linear SOP chains — builds
    and wires the entire chain in one round-trip, which is significantly faster.

    Each step dict: {"type": str, "name": str (optional), "params": dict (optional)}.
    Nodes are created in order and each is automatically connected to the previous.

    Example:
        steps=[
            {"type": "box"},
            {"type": "polybevel", "params": {"offset": 0.05}},
            {"type": "scatter", "params": {"npts": 200}},
            {"type": "copy_to_points", "name": "copy1"},
        ]

    Args:
        parent_path: Parent SOP network path.
        steps: List of step dicts defining the chain.
    """
    bridge = _get_bridge(ctx)
    params: dict = {"parent_path": parent_path}
    if steps is not None:
        params["steps"] = steps
    return await bridge.execute("workflow.build_sop_chain", params)


@mcp.tool()
async def setup_render(
    ctx: Context,
    renderer: str = "karma",
    camera: Optional[str] = None,
    output_path: str = "$HIP/render/output.$F4.exr",
    resolution: Optional[list[int]] = None,
    samples: int = 64,
    name: str = "render1",
) -> dict:
    """Set up a render configuration with camera and ROP node.

    Args:
        renderer: Renderer type ("karma", "mantra").
        camera: Camera node path; creates one if omitted.
        output_path: Output image path (supports Houdini variables).
        resolution: [width, height] resolution.
        samples: Render sample count.
        name: ROP node name in /out.
    """
    bridge = _get_bridge(ctx)
    params: dict = {
        "renderer": renderer,
        "output_path": output_path,
        "samples": samples,
        "name": name,
    }
    if camera is not None:
        params["camera"] = camera
    if resolution is not None:
        params["resolution"] = resolution
    return await bridge.execute("workflow.setup_render", params)


@mcp.tool()
async def setup_look_rig(
    ctx: Context,
    subject: str = "",
    shot: str = "auto",
    lighting: str = "auto",
    view_from: float = 25.0,
    sun_side: str = "auto",
    ground: str = "auto",
    context: str = "auto",
    ignore: str = "",
    hold_path: bool = False,
    camera: str = "",
) -> dict:
    """Build the camera, light and ground a realistic shot starts from.

    Measures the subject; makes a camera, a sun and sky or studio lights, a
    ground when nothing is under it, and on a stage Karma depth of field and
    motion blur. Keeps the scene's own lights, cameras and settings. It does
    not decide what things are: say so in the arguments. The reply gives
    facts (light_on_subject, view_of_subject, over_camera, subject_stands_on,
    scene_cameras). Nodes are look_*; a second call replaces only those.
    A Z-up stage is refused.

    Args:
        subject: Object, subnet or SOP paths (/obj) or prim paths (stage). Name it,
            with what it wears: empty guesses. Indoors name a thing in the room.
        shot: auto, establishing, environment, medium, portrait, product, huge, macro or action.
        lighting: auto (by shot, studio for small things; none if the scene has
            lights), midday, afternoon, golden_hour, overcast, night or studio (indoors).
        view_from: Camera side, degrees around the subject from world +Z, positive to +X.
        sun_side: Key from the picture's left or right; auto: left unless shaded there.
        ground: auto, yes, no, or subject (it is land or a set: stood on, looked across).
        context: auto, solaris or obj.
        ignore: Paths the checks leave out (sky dome, glass); they still render.
        hold_path: True holds an animated subject's path (not an uncached sim).
        camera: The scene's own camera (/obj cam or stage prim): lit for, none added.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "workflow.setup_look_rig",
        {
            "subject": subject,
            "shot": shot,
            "lighting": lighting,
            "view_from": view_from,
            "sun_side": sun_side,
            "ground": ground,
            "context": context,
            "ignore": ignore,
            "hold_path": hold_path,
            "camera": camera,
        },
    )
