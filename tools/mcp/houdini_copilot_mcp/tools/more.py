"""The tools the model is not shown, and the three that reach them.

Every listed tool costs the model about 200 tokens on every call of a
conversation. The tools for rare jobs (policy.HIDDEN) are therefore left out
of its tool list: `more_tools` describes them, `use_read_tool` runs the ones
that only read the scene, and `use_tool` runs any of them.

Which is which comes from the panel's policy. Without the panel (this server
used on its own) nothing is hidden and these three are not registered.
"""

from __future__ import annotations

# Built-in
import json
import sys
from pathlib import Path
from typing import Any

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp

_PANEL = Path(__file__).resolve().parents[4] / "houdini" / "scripts" / "python"
try:
    if str(_PANEL) not in sys.path:
        sys.path.insert(0, str(_PANEL))
    from houdini_copilot import policy
except Exception:   # the server on its own: every tool is listed
    policy = None

HIDDEN = frozenset(policy.HIDDEN) if policy else frozenset()
READABLE = HIDDEN & policy.READ_ONLY if policy else frozenset()


def short_name(name: str) -> str:
    """`mcp__houdini__list_takes` and `list_takes` are the same tool."""
    return str(name or "").strip().split("__")[-1]


def refusal(name: str, permitted: frozenset) -> str | None:
    """Why `name` cannot be run through a tool that runs `permitted`, or
    None when it can."""
    if name in permitted:
        return None
    if name in HIDDEN:
        return (f"{name} changes the scene. Call it with use_tool, which "
                "works in Build mode only.")
    return (f"{name} is not one of the tools more_tools lists, so it cannot "
            "be called this way.")


async def _run(ctx: Context, name: str, arguments: dict[str, Any] | None,
               permitted: frozenset):
    name = short_name(name)
    problem = refusal(name, permitted)
    if problem:
        raise ValueError(problem)
    return await mcp._tool_manager.call_tool(
        name, arguments or {}, context=ctx, convert_result=False)


async def describe(search: str = "", name: str = "") -> str:
    listed = {tool.name: tool for tool in await mcp.list_tools()
              if tool.name in HIDDEN}
    if name:
        tool = listed.get(short_name(name))
        if tool is None:
            return f"No such tool: {name}. Call more_tools without a name."
        return json.dumps({
            "name": tool.name,
            "call_with": "use_read_tool" if tool.name in READABLE else "use_tool",
            "description": tool.description,
            "arguments": tool.inputSchema.get("properties", {}),
            "required": tool.inputSchema.get("required", []),
        }, separators=(",", ":"))
    words = search.lower().split()
    lines = []
    for tool in sorted(listed.values(), key=lambda t: t.name):
        text = tool.description or ""
        if all(word in (tool.name + " " + text).lower() for word in words):
            mark = " [read]" if tool.name in READABLE else ""
            lines.append(f"{tool.name}{mark}: {text.splitlines()[0][:140]}")
    return "\n".join(lines) or "No tool matches. Try fewer words."


if policy is not None:
    @mcp.tool()
    async def more_tools(search: str = "", name: str = "") -> str:
        """List the Houdini tools that are not in your tool list: PDG and
        TOPs, CHOPs, takes, digital asset files and sections, caches,
        Copernicus and DOP inspection, USD layers and composition, viewport
        and pane settings, playback, parts-file modeling, film shot setups.

        Returns one line a tool; [read] marks the ones that only read the
        scene. Call a [read] tool with use_read_tool and any other with
        use_tool.

        Args:
            search: Words to filter by, e.g. "top cook" or "take".
            name: One tool name, to get its full description and arguments.
        """
        return await describe(search, name)

    @mcp.tool()
    async def use_read_tool(
        ctx: Context, name: str, arguments: dict[str, Any] | None = None,
    ):
        """Call a tool that more_tools lists as [read]. It only reads the
        scene, so it works in every mode.

        Args:
            name: The tool's name, as more_tools gives it.
            arguments: The tool's own arguments.
        """
        return await _run(ctx, name, arguments, READABLE)

    @mcp.tool()
    async def use_tool(
        ctx: Context, name: str, arguments: dict[str, Any] | None = None,
    ):
        """Call any tool that more_tools lists. Build mode only.

        Args:
            name: The tool's name, as more_tools gives it.
            arguments: The tool's own arguments.
        """
        return await _run(ctx, name, arguments, HIDDEN)
