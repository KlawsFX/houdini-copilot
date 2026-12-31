"""hwebserver endpoint registration for the Houdini Copilot plugin.

Registers API functions on Houdini's built-in HTTP server that the
external MCP server communicates with over HTTP.

Calling convention (JSON-encoded RPC):
    POST /api
    Body: json=["copilot.execute", [], {"command": "...", "params": {...}, "request_id": "..."}]

hwebserver auto-serialises the returned dict/list to JSON.
"""

from __future__ import annotations

# Built-in
import os

# Third-party
import hwebserver

# Internal
from houdini_copilot import local_access
from houdini_copilot_bridge import dispatcher


def _check(request) -> None:
    """Only Copilot's own processes on this computer (local_access)."""
    reason = local_access.refusal(request)
    if reason:
        raise hwebserver.APIError(reason)


@hwebserver.apiFunction(namespace="copilot")
def execute(request, command="", params=None, request_id=""):
    """Single entry point for all MCP tool calls.

    Args:
        request: hwebserver.Request (always first arg).
        command: Dotted command name (e.g. "scene.get_scene_info").
        params: Tool-specific parameters dict.
        request_id: Correlation ID echoed back in the response.
    """
    _check(request)
    if params is None:
        params = {}

    result = dispatcher.dispatch(command, params, request_id)
    result["request_id"] = request_id
    return result


@hwebserver.apiFunction(namespace="copilot")
def health(request):
    """Health check endpoint. Returns Houdini version and session info.

    Without the key it only says which process this is, so that this Houdini
    can put its key back (local_access.claim) and another one can tell the
    user who owns the port, and proves that it knows the key."""
    if local_access.refusal(request) == local_access.NO_KEY:
        return {"status": "locked", "pid": os.getpid(),
                "proof": local_access.proof(request)}
    _check(request)
    import hou

    return {
        "status": "ok",
        "houdini_version": hou.applicationVersionString(),
        "hip_file": hou.hipFile.name(),
        "pid": os.getpid(),
    }


@hwebserver.apiFunction(namespace="copilot")
def list_commands(request):
    """List all registered command names for introspection."""
    _check(request)
    return {"commands": dispatcher.list_commands()}
