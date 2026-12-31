"""Pictures on disk: see them (look_at), and check flicker in a sequence and
whether shots belong together."""

from __future__ import annotations

# Built-in
from typing import Any

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge
from houdini_copilot_mcp.tools import result_with_image


@mcp.tool()
async def look_at(
    ctx: Context, files: list[str], frames: list[float] | None = None,
    layer: str = "", region: list[int] | None = None, diff: bool = False,
    clip: str = "",
):
    """See picture files (PNG, JPG, EXR): several come side by side (photo
    and render, before and after). #### shows frames; `clip` also writes
    .mp4. layer: an EXR layer. region [x0,y0,x1,y1] at full size. diff: what
    changes between two."""
    params: dict[str, Any] = {"files": files, "frames": frames, "layer": layer,
                              "region": region, "diff": diff, "clip": clip}
    return result_with_image(await _get_bridge(ctx).execute(
        "pictures.look", {k: v for k, v in params.items() if v}))


@mcp.tool()
async def check_flicker(
    ctx: Context, frames: str, start: int, end: int, approved: str = "",
    region: list[int] | None = None, fps: float = 24.0,
) -> dict:
    """Read a rendered sequence (`frames`: path with ####): pops and jumps
    that stay (with `approved`, an approved version's pattern, only new ones),
    black, repeated and missing frames, flicker, and brightness and colour
    over the run. `region` [x0,y0,x1,y1] in pixels. Run before calling a
    sequence or a join done."""
    params: dict[str, Any] = {"frames": frames, "start": start, "end": end,
                              "approved": approved, "region": region, "fps": fps}
    return await _get_bridge(ctx).execute("pictures.check_flicker", params)


@mcp.tool()
async def check_shots_match(ctx: Context, shots: list[dict]) -> dict:
    """Do these shots belong together? `shots`: [{"name", "file", "region"}],
    region [x0,y0,x1,y1] on the same surface in each (the same wall or floor).
    A table of light level, black level, white and shadow colour per shot; with
    an albedo layer also the light falling on that surface."""
    return await _get_bridge(ctx).execute("pictures.match_shots", {"shots": shots})
