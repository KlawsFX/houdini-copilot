"""MCP tools that measure how real a result is: a scatter, a simulation,
a move, a reference picture, the light and lens of a shot. Read-only
reports; the playbooks set-dressing, layering-fx, animation, lighting,
lighting-scenes and cinematography say when to call them.
"""

from __future__ import annotations

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def check_scatter(
    ctx: Context,
    node_path: str,
    ground_path: str = "",
    variant_attrib: str = "",
    prim_path: str = "",
) -> dict:
    """Measure a scatter of copies: count and density per m2, spacing and
    its evenness (1 random, under 1 clumped, towards 2 a grid), sizes in
    bands, variant shares and whether variants sit in blocks, facing, lean,
    overlap, and with ground_path how many float or sink. `notes` state what
    stands out. A report to judge, nothing is changed. Playbook: set-dressing.

    Args:
        node_path: SOP node holding the copies (packed copies, or points
            before the copy), or a LOP node with point instancers.
        ground_path: SOP node of the ground (polygons or a heightfield).
        variant_attrib: Attribute naming each copy's variant; found if empty.
        prim_path: On a stage, measure only instancers under this prim.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("realism.check_scatter", {
        "node_path": node_path, "ground_path": ground_path,
        "variant_attrib": variant_attrib, "prim_path": prim_path})


@mcp.tool()
async def check_sim(
    ctx: Context,
    node_path: str,
    start: float | None = None,
    end: float | None = None,
    samples: int = 8,
) -> dict:
    """Read a simulation at frames spread over a range: does anything
    change, point counts, size in metres, the fastest speed (per frame, in
    voxels, in its own sizes a second), what each volume holds, how fast
    falling points fall against 9.81 m/s2. Every frame read is cooked: an
    uncached sim costs its run up to the last one; stops after a minute.
    Also fields cut by their grid, boxy streaks, water on walls.
    A report to judge. Playbook: layering-fx.

    Args:
        node_path: SOP node whose output is the simulation, or its object.
        start: First frame; the playback range if left out.
        end: Last frame.
        samples: Frames to read, 2 to 24.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("realism.check_sim", {
        "node_path": node_path, "start": start, "end": end, "samples": samples})


@mcp.tool()
async def check_motion(
    ctx: Context,
    node_path: str,
    start: float | None = None,
    end: float | None = None,
    ground: float | None = None,
    joints: str = "",
    contact_height: float = 0.05,
) -> dict:
    """Measure how one thing moves: speed, acceleration in g, how it starts
    and stops, constant-velocity share, its fall against 9.81 m/s2, and
    with `ground` where it meets the ground (below it, never touching,
    landings). `joints` measures how far named points slide while down
    (foot skate). A report to judge. Playbook: animation.

    Args:
        node_path: An object (its transform is followed) or a SOP node
            (the centre and bottom of its box).
        start: First frame; the playback range if left out.
        end: Last frame.
        ground: Height of the ground under it; not guessed.
        joints: Point names (`name` attribute), space separated.
        contact_height: A joint within this of the ground is down.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("realism.check_motion", {
        "node_path": node_path, "start": start, "end": end, "ground": ground,
        "joints": joints, "contact_height": contact_height})


@mcp.tool()
async def check_reference(
    ctx: Context,
    reference_path: str,
    other_path: str = "",
    colorspace: str = "",
    other_colorspace: str = "",
) -> dict:
    """Measure a reference photo: luminance percentiles, key in stops from
    18% grey, contrast, clipped shares, dominant colours, saturation, warmth,
    where the light sits in thirds. With other_path (a capture or render),
    the same numbers and the differences in stops. Reads files only; a
    report to judge. Playbook: lighting.

    Args:
        reference_path: Image file on this machine (jpg, png, exr, hdr, tif).
        other_path: A second image to compare with it.
        colorspace: "srgb" or "linear"; empty takes 8-bit as sRGB, EXR as linear.
        other_colorspace: The same for other_path.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("reference.check_reference", {
        "reference_path": reference_path, "other_path": other_path,
        "colorspace": colorspace, "other_colorspace": other_colorspace})


@mcp.tool()
async def check_shot(
    ctx: Context,
    subject: str = "",
    ignore: str = "",
    context: str = "auto",
) -> dict:
    """Measure the shot as it stands, in /obj or on the stage: for every
    camera its lens (focal length, full-frame equivalent, f-stop, focus), its
    height above the ground, distance to the subject, how much of the frame
    the subject fills and whether the edge cuts it; for every light that is
    on its kind, elevation, intensity in stops, and its angle off each
    camera's axis (0 light from behind the camera, 180 facing it, with the
    side of the picture). Says which camera captures and renders use.
    `notes` state it. A report to judge, nothing is changed. Playbooks:
    lighting-scenes, cinematography.

    Args:
        subject: Object, subnet or SOP paths (/obj) or prim paths (stage);
            empty reads what stands on the ground, and says so.
        ignore: Paths left out of the subject's surroundings (sky dome, glass).
        context: auto, solaris or obj.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("workflow.check_shot", {
        "subject": subject, "ignore": ignore, "context": context})
