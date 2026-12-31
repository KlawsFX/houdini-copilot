"""MCP wrapper for the ready-made film shot setups. Hidden (policy.HIDDEN):
found with more_tools and called with use_tool."""

from __future__ import annotations

# Built-in
from typing import Any, Optional

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def setup_effect(
    ctx: Context,
    effect: str = "",
    options: Optional[dict[str, Any]] = None,
) -> dict:
    """Build a ready-made film shot setup as editable nodes: metal title,
    picture transitions, glass burst, silk drape, water on a floor, fire put
    out by water, light trails round a body, shockwave and heat haze, film
    finishing, light probe, flicker steadying, shot list with locked files,
    assembly with sound and export.

    Call with no arguments to list the effects and every option with its
    default. A setup runs on a fresh scene with stand-in objects; give it the
    user's own objects through the options. Then change its parameters.

    Args:
        effect: metal_title, block_flip, dust_transition, glass_burst,
            silk_drape, water_floor, fire_quench, light_trails, shockwave_haze,
            finish, measure_light, steady, shot_list, assemble. shot_list: unlock
            only on the artist's word.
        options: The effect's own options.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("setup.effect",
                                {"effect": effect, "options": options or {}})
