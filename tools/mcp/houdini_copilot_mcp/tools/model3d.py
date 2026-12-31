"""MCP tools for AI-generated 3D models: start a job with Meshy, Tripo,
Hyper3D Rodin or Hunyuan3D, then check it and import the GLB into /obj.
"""

from __future__ import annotations

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def generate_3d(
    ctx: Context,
    prompt: str,
    image_path: str = "",
    provider: str = "auto",
    target_height_m: float | None = None,
    node_name: str = "",
    confirm_spend: bool = False,
) -> dict:
    """Start an AI job that makes a textured 3D model from text, a picture or
    both, to import into /obj when done. This spends the user's money with the
    provider: the first call (confirm_spend false) sends nothing and states the
    price; ask the user, then call again with confirm_spend true. Returns a
    task_id at once; poll generate_3d_status. Good for props and background
    pieces; the result is a mesh to check, scale and clean, not a finished hero.

    Args:
        prompt: What to make (also names the node). With image_path it adds detail.
        image_path: Local png/jpg/webp of the object, for image to 3D.
        provider: auto (first with a key), meshy, tripo, rodin or hunyuan.
            Keys are read from MESHY_API_KEY, TRIPO_API_KEY, RODIN_API_KEY,
            HUNYUAN_SECRET_ID with HUNYUAN_SECRET_KEY.
        target_height_m: Real height in metres to scale the model to.
        node_name: Name of the geo object; made from the prompt if empty.
        confirm_spend: True only after the user agreed to the cost.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("model3d.generate", {
        "prompt": prompt, "image_path": image_path, "provider": provider,
        "target_height_m": target_height_m, "node_name": node_name,
        "confirm_spend": confirm_spend})


@mcp.tool()
async def generate_3d_status(ctx: Context, task_id: str) -> dict:
    """Check a generate_3d job. Running jobs report progress; a finished job is
    downloaded and built once as /obj/<name>: import (glTF SOP), materials,
    normalise (Transform: metres, Y up, base centred on the origin) and pack.
    The reply has the node path, its size and base height, and notes.

    Args:
        task_id: The id generate_3d returned.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("model3d.status", {"task_id": task_id})
