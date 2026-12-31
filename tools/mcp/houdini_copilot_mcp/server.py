"""FastMCP server definition for Houdini Copilot."""

from __future__ import annotations

# Built-in
import functools
import inspect
import json
import logging
import os
import re
from contextlib import asynccontextmanager

# Third-party
from mcp.server.fastmcp import FastMCP
from mcp.types import ContentBlock

# Internal
from houdini_copilot_mcp.bridge import HoudiniBridge
from houdini_copilot_mcp.errors import StillRunning
from houdini_copilot_mcp._loader import load_markdown
from houdini_copilot_mcp import __version__

logger = logging.getLogger(__name__)


def _get_bridge(ctx) -> HoudiniBridge:
    """Extract the HoudiniBridge from the MCP context."""
    return ctx.request_context.lifespan_context["bridge"]


@asynccontextmanager
async def lifespan(server: FastMCP):
    """Manage the Houdini bridge connection lifecycle."""
    host = os.getenv("HOUDINI_HOST", "localhost")
    port = int(os.getenv("HOUDINI_PORT", "8100"))

    bridge = HoudiniBridge(host=host, port=port)

    try:
        info = await bridge.health_check()
        logger.info(
            "Connected to Houdini %s", info.get("houdini_version", "unknown")
        )
    except Exception as e:
        logger.warning("Cannot reach Houdini at startup: %s", e)
        logger.warning("Tools will attempt to connect on first use.")

    try:
        yield {"bridge": bridge}
    finally:
        await bridge.close()


def compact(result):
    """A tool result as one line of JSON.

    FastMCP pretty-prints dicts and lists with an indent of 2, which makes
    every result about a third longer for the model to read. A string is sent
    as it is, and so is a list of content blocks (a result with an image).
    """
    if isinstance(result, dict) or (
            isinstance(result, (list, tuple))
            and not any(isinstance(item, ContentBlock) for item in result)):
        return json.dumps(result, separators=(",", ":"), ensure_ascii=False,
                          default=str)
    return result


def _compact_results(fn):
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return compact(await fn(*args, **kwargs))
            except StillRunning as running:     # a result, not an error
                return compact(running.answer)
    else:
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            return compact(fn(*args, **kwargs))
    return wrapper


def slim_schema(schema):
    """A tool's parameter schema without what pydantic adds for people:
    a `title` on every property, `anyOf [X, null]` for an optional X, and
    `default: null`. The model is sent every schema on every call, so this
    is paid for all conversation long. Arguments are still checked against
    the full schema when a tool is called."""
    if isinstance(schema, list):
        return [slim_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    options = schema.get("anyOf")
    if isinstance(options, list):
        real = [o for o in options
                if not (isinstance(o, dict) and o.get("type") == "null")]
        if len(real) == 1 and len(options) > 1:   # Optional[X] becomes X
            merged = {k: v for k, v in schema.items() if k != "anyOf"}
            merged.update(real[0])
            return slim_schema(merged)
        if real and len(real) < len(options):     # "A, B or null": A or B
            schema = {**schema, "anyOf": real}
    out = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if key == "default":
            if value is not None:
                out[key] = value
        elif key == "properties" and isinstance(value, dict):
            out[key] = {name: slim_schema(prop) for name, prop in value.items()}
        else:
            out[key] = slim_schema(value)
    return out


_CTX_LINE = re.compile(r"\n[ \t]*ctx: [^\n]*")
_EMPTY_ARGS = re.compile(r"\n+Args:\s*$")


def slim_description(text: str) -> str:
    """A tool's docstring without its indentation and without the line that
    documents `ctx`, a parameter the model never sees."""
    text = _CTX_LINE.sub("", inspect.cleandoc(text))
    return _EMPTY_ARGS.sub("", text).strip()


class CopilotMCP(FastMCP):
    """FastMCP that spends as few of the model's tokens as it can: compact
    results, no second copy of a result as structured content, and lean tool
    definitions."""

    def tool(self, *args, **kwargs):
        # Structured content repeats the whole result, and the Claude CLI
        # appends it as text: a screenshot arrived as an image and again as
        # 25k tokens of its own base64.
        kwargs.setdefault("structured_output", False)
        register = super().tool(*args, **kwargs)

        def decorator(fn):
            register(_compact_results(fn))
            return fn

        return decorator

    async def list_tools(self):
        return [
            tool.model_copy(update={
                "description": slim_description(tool.description or ""),
                "inputSchema": slim_schema(tool.inputSchema),
            })
            for tool in await super().list_tools()
        ]


mcp = CopilotMCP(
    name="Houdini Copilot",
    instructions=load_markdown("server_instructions.md"),
    lifespan=lifespan,
)
mcp._mcp_server.version = __version__
