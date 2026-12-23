"""MCP tool that brings a 3D Gaussian splat (a captured or generated world)
into Houdini as an editable network, in metres, ground at y = 0.
"""

from __future__ import annotations

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def import_gaussian_splat(
    ctx: Context,
    file_path: str,
    node_name: str,
    collision_mesh_path: str = "",
    scale: float = 1.0,
    up_axis: str = "y",
    ground_percentile: float = 1.0,
    center: bool = True,
    to_stage: bool = False,
) -> dict:
    """Import a trained 3D Gaussian splat .ply (from a scan, a trainer, or a
    generated world) into a new geometry object: File SOP, Bake GSplats SOP,
    a Transform that stands it up in metres with the ground at y = 0, and OUT_SPLAT.
    The viewport draws it; Karma XPU renders it (to_stage adds the SOP Import
    LOP). A reconstruction has no true size: check `box_m` and `warnings`, and
    import again with `scale` if it is not in metres. An optional collision
    mesh (.glb, .obj, .ply, .bgeo) is placed by the same transform as OUT_COLLISION.

    Args:
        file_path: Absolute path of the splat .ply.
        node_name: Name of the geometry object created under /obj.
        collision_mesh_path: Optional mesh to use as the collider.
        scale: Metres per splat unit (1.0 if the file is in metres).
        up_axis: Up in the file: "y", "-y" (COLMAP), "z" or "-z".
        ground_percentile: Height percentile that becomes y = 0 (skips floaters).
        center: Put the middle of the splat at x = z = 0.
        to_stage: Also import to /stage for rendering.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("splats.import_gaussian_splat", {
        "file_path": file_path, "node_name": node_name,
        "collision_mesh_path": collision_mesh_path, "scale": scale, "up_axis": up_axis,
        "ground_percentile": ground_percentile, "center": center, "to_stage": to_stage})
