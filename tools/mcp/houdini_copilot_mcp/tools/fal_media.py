"""MCP tools that make a picture or a clip with fal.ai, laid out by a Houdini
camera. They add nothing to the scene: the file is saved under the scene's
`generated` folder and its path comes back. Needs a fal.ai key (FAL_KEY).

A fal job outlasts one Houdini command, so each tool asks Houdini again until
the job is done (or gives up and returns the job to resume with
`collect_generation`).
"""

from __future__ import annotations

# Built-in
import asyncio
import time
from typing import Any

# Third-party
from mcp.server.fastmcp import Context
from mcp.types import ImageContent, TextContent

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge
from houdini_copilot_mcp.tools import result_with_image

IMAGE_LIMIT = 300.0       # seconds the tool waits for a still
VIDEO_LIMIT = 900.0       # and for a clip
COMMAND_TIMEOUT = 150.0   # one Houdini command: a capture or a wait of 45 s


async def _until_done(bridge, reply: dict, limit: float) -> dict:
    """Ask Houdini to wait on a pending job until it is done or `limit` passes."""
    end = time.monotonic() + limit
    while reply.get("status") == "pending" and time.monotonic() < end:
        reply = await bridge.execute(
            "fal.collect", {"job": reply["job"], "out": reply["out"]},
            timeout=COMMAND_TIMEOUT)
        await asyncio.sleep(0)
    return reply


def _blocks(reply: dict):
    if reply.get("status") == "pending":
        reply["note"] = ("Still running at fal. Resume with collect_generation, passing "
                         "this reply's `job` and `out`. Nothing more is charged for waiting.")
    return result_with_image(reply)


@mcp.tool()
async def generate_image(
    ctx: Context,
    prompt: str,
    reference_paths: list[str] | None = None,
    from_camera: str = "",
    resolution: str = "1K",
    aspect_ratio: str = "",
) -> list[TextContent | ImageContent]:
    """Make a still with fal.ai's Nano Banana from text and optional
    pictures. With from_camera, the shot is first captured through that
    Houdini camera (a plain layout render) and sent as the first reference,
    so the result keeps your composition, angle and framing; describe the
    look, light and materials in the prompt. The pictures sent (the capture
    and any reference_paths) leave this machine for fal.ai. The file is saved
    under the scene's `generated` folder (a temp folder while the scene is
    unsaved); nothing is added to the scene. About $0.04 at 1K, $0.15 at 2K,
    $0.30 at 4K. Pass the saved path to check_reference to measure its light
    and colour against the scene's capture.

    Args:
        prompt: What the picture shows and how it looks.
        reference_paths: Image files on this machine used as references
            (style, materials, the subject).
        from_camera: Camera path (/obj/cam1, a camera LOP or prim path).
        resolution: 1K (Nano Banana), 2K or 4K (Nano Banana Pro).
        aspect_ratio: e.g. 16:9; empty follows the camera capture or reference.
    """
    bridge = _get_bridge(ctx)
    reply = await bridge.execute("fal.generate_image", {
        "prompt": prompt, "reference_paths": reference_paths or [],
        "from_camera": from_camera, "resolution": resolution,
        "aspect_ratio": aspect_ratio}, timeout=COMMAND_TIMEOUT)
    return _blocks(await _until_done(bridge, reply, IMAGE_LIMIT))


@mcp.tool()
async def generate_video(
    ctx: Context,
    prompt: str,
    camera: str,
    frame_range: list[float] | None = None,
    resolution: str = "480p",
    style_image: str = "",
    confirm: bool = False,
) -> list[TextContent | ImageContent]:
    """Make a clip with fal.ai's MiniMax H3. A quick flat layout flipbook
    through `camera` over `frame_range` is sent as the motion reference, so
    the clip follows that camera move and layout. COSTS MONEY: without
    confirm=True this only returns the estimate (at 480p about $0.05 per
    second of clip, 5 to 15 s; 768p $0.06, 2K $0.13, 4K $0.16) and sends
    nothing; show it to the user and call again with confirm=True only after
    they agree. The layout frames, and style_image if given, leave this
    machine for fal.ai. The clip is saved under the scene's `generated`
    folder; nothing is added to the scene. The frame range must last 2 to 15
    seconds at the scene's frame rate.

    Args:
        prompt: What happens and how it looks (action, light, materials).
        camera: Camera path (/obj/cam1, a camera LOP or prim path).
        frame_range: [first, last] frame; the playback range if left out.
        resolution: 480p, 768p, 2K or 4K.
        style_image: Optional image file whose look the clip should match.
        confirm: True only after the user has agreed to the estimate.
    """
    bridge = _get_bridge(ctx)
    start = end = None
    if frame_range:
        start, end = float(frame_range[0]), float(frame_range[-1])
    reply: dict[str, Any] = await bridge.execute("fal.generate_video", {
        "prompt": prompt, "camera": camera, "start": start, "end": end,
        "resolution": resolution, "style_image": style_image, "confirm": bool(confirm)},
        timeout=COMMAND_TIMEOUT)
    return _blocks(await _until_done(bridge, reply, VIDEO_LIMIT))


@mcp.tool()
async def collect_generation(ctx: Context, job: dict, out: dict) -> list[TextContent | ImageContent]:
    """Resume a generate_image or generate_video that came back pending:
    wait for the job at fal.ai and save the file.

    Args:
        job: The `job` object of the pending reply.
        out: The `out` object of the pending reply.
    """
    bridge = _get_bridge(ctx)
    reply = await bridge.execute("fal.collect", {"job": job, "out": out},
                                 timeout=COMMAND_TIMEOUT)
    return _blocks(await _until_done(bridge, reply, VIDEO_LIMIT))
