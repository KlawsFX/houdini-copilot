"""MCP tools that measure how real a result is: a scatter, a simulation,
a move. Read-only reports; the playbooks set-dressing, layering-fx and
animation say when to call them.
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
