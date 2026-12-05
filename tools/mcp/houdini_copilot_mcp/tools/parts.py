"""MCP tools for parts-file modeling: a big model built from numbers.

The houdini_playbook `modeling-by-parts` gives the workflow.
"""

from __future__ import annotations

# Built-in
from typing import Any

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def check_parts_spec(
    ctx: Context,
    spec: dict[str, Any] | None = None,
    geo_path: str = "",
) -> dict:
    """Check a parts file (a big model as numbers: sections with envelopes,
    items, attachments, interfaces) by arithmetic before building: items
    outside envelopes, clashes, sections nothing holds up, attached sections
    whose items do not meet, joints with no owner. Pass the
    file, or geo_path of a laid-out model. Playbook: modeling-by-parts.

    Args:
        spec: The parts file.
        geo_path: A geo object laid out by build_part_standins.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "parts.check_parts_spec", {"spec": spec, "geo_path": geo_path})


@mcp.tool()
async def build_part_standins(
    ctx: Context, geo_path: str, spec: dict[str, Any],
) -> dict:
    """Lay out a checked parts file in one geo object: a subnet per section
    holding a box of its envelope, merged into OUT, the file stored on the
    object. Refuses a file with issues. Re-run with a revised file to resize
    stand-ins; built sections are never touched. Playbook: modeling-by-parts.

    Args:
        geo_path: Geo object to create or reuse, e.g. /obj/engine.
        spec: The parts file.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute(
        "parts.build_part_standins", {"geo_path": geo_path, "spec": spec})


@mcp.tool()
async def check_parts_assembly(ctx: Context, geo_path: str) -> dict:
    """Check built sections against the parts file stored on the geo object:
    outside the envelope, attached sections not touching, sections left
    hanging, unattached ones whose surfaces intersect. Each issue names the section to fix.

    Args:
        geo_path: The geo object laid out by build_part_standins.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("parts.check_parts_assembly", {"geo_path": geo_path})
