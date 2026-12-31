"""MCP tool modules for Houdini Copilot.

Importing this package registers all MCP tools with the FastMCP server.
Each submodule uses the `@mcp.tool()` decorator at import time.
"""

from __future__ import annotations

# Built-in
import json

# Third-party
from mcp.types import ImageContent, TextContent


def result_with_image(result: dict) -> list[TextContent | ImageContent]:
    """Convert a handler result dict into MCP content blocks.

    If the result contains ``image_base64``, an ``ImageContent`` block is
    appended so that MCP clients (e.g. Claude Desktop) can display the
    image inline.  The base64 key is removed from the metadata text.
    """
    image_data = result.pop("image_base64", None)
    mime_type = result.pop("mime_type", "image/png")

    content: list[TextContent | ImageContent] = [
        TextContent(type="text", text=json.dumps(result, separators=(",", ":"))),
    ]

    if image_data:
        content.append(
            ImageContent(type="image", data=image_data, mimeType=mime_type)
        )

    return content


# Internal
from houdini_copilot_mcp.tools import scene  # noqa: F401
from houdini_copilot_mcp.tools import nodes  # noqa: F401
from houdini_copilot_mcp.tools import graph  # noqa: F401
from houdini_copilot_mcp.tools import help  # noqa: F401
from houdini_copilot_mcp.tools import parameters  # noqa: F401
from houdini_copilot_mcp.tools import code  # noqa: F401
from houdini_copilot_mcp.tools import dops  # noqa: F401
from houdini_copilot_mcp.tools import animation  # noqa: F401
from houdini_copilot_mcp.tools import rendering  # noqa: F401
from houdini_copilot_mcp.tools import viewport  # noqa: F401
from houdini_copilot_mcp.tools import tops  # noqa: F401
from houdini_copilot_mcp.tools import cops  # noqa: F401
from houdini_copilot_mcp.tools import hda  # noqa: F401
from houdini_copilot_mcp.tools import vex  # noqa: F401
from houdini_copilot_mcp.tools import geometry  # noqa: F401
from houdini_copilot_mcp.tools import lops  # noqa: F401
from houdini_copilot_mcp.tools import context  # noqa: F401
from houdini_copilot_mcp.tools import workflows  # noqa: F401
from houdini_copilot_mcp.tools import materials  # noqa: F401
from houdini_copilot_mcp.tools import chops  # noqa: F401
from houdini_copilot_mcp.tools import cache  # noqa: F401
from houdini_copilot_mcp.tools import takes  # noqa: F401
from houdini_copilot_mcp.tools import setups  # noqa: F401
from houdini_copilot_mcp.tools import polyhaven  # noqa: F401
from houdini_copilot_mcp.tools import model3d  # noqa: F401
from houdini_copilot_mcp.tools import fal_media  # noqa: F401
from houdini_copilot_mcp.tools import splats  # noqa: F401
from houdini_copilot_mcp.tools import views  # noqa: F401
from houdini_copilot_mcp.tools import parts  # noqa: F401
from houdini_copilot_mcp.tools import realism  # noqa: F401
from houdini_copilot_mcp.tools import jobs  # noqa: F401
from houdini_copilot_mcp.tools import pictures  # noqa: F401
from houdini_copilot_mcp.tools import more  # noqa: F401  (last: it reads the others)
