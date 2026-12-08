"""MCP tool for multi-view capture: a labelled contact sheet of directions,
see-through or wireframe shading, and animation frame strips. Each picture
is an OpenGL ROP render in a child hython, so the viewport is never touched.
"""

from __future__ import annotations

# Third-party
from mcp.server.fastmcp import Context
from mcp.types import ImageContent, TextContent

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge
from houdini_copilot_mcp.tools import result_with_image


@mcp.tool()
async def capture_views(
    ctx: Context,
    output_path: str,
    views: str = "",
    shading: str = "shaded",
    frames: str = "",
    frame_count: int = 0,
    columns: int = 0,
) -> list[TextContent | ImageContent]:
    """Capture the scene from several directions on one labelled,
    auto-framed sheet, or a strip of frames from one fixed camera.

    Args:
        output_path: Image file path for the sheet.
        views: Comma-separated directions: front, back, left, right, top,
            bottom, three_quarter, three_quarter_back, camera (the scene's
            camera), the groups all, orthos and sides, turntable:N, or
            azimuth:elevation such as 30:20.
        shading: shaded (or solid), flat, wireframe, hidden_line or xray.
            Xray draws every face 25% opaque with its edges, so parts inside
            others and surfaces cutting through each other show.
        frames: A strip of frames, e.g. "1,12,24" or "1-48" (frame_count of
            them, default 6) or "1-48:8".
        frame_count: Frames sampled from a range in `frames`.
        columns: Sheet columns; chosen if 0.
    """
    bridge = _get_bridge(ctx)
    result = await bridge.execute("workflow.capture_views", {
        "output_path": output_path, "views": views,
        "shading": shading or "shaded", "frames": frames,
        "frame_count": frame_count, "columns": columns})
    return result_with_image(result)
