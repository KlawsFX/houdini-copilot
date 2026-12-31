"""Main-thread dispatch mechanism for executing hou.* calls safely.

Houdini requires all hou.* API calls to run on the main thread.
hwebserver handlers run on worker threads, so we use
hdefereval.executeInMainThreadWithResult() to marshal calls
to the main thread and block until they complete.
"""

from __future__ import annotations

# Built-in
import json
import logging
import threading
import time
import traceback
from typing import Any, Callable

# Third-party (hdefereval is only available in graphical Houdini sessions)
try:
    import hdefereval
    HAS_HDEFEREVAL = True
except ImportError:
    HAS_HDEFEREVAL = False

logger = logging.getLogger(__name__)


def _json_safe(result: Any) -> Any:
    """The reply as it is, or with what JSON cannot hold (a ramp, a node) as
    text: one such value would otherwise lose the whole reply."""
    try:
        json.dumps(result)
        return result
    except (TypeError, ValueError):
        return json.loads(json.dumps(result, default=str, skipkeys=True))


try:    # keeps the result of a call that outlasts the client's wait
    from houdini_copilot import calls
except Exception:  # pragma: no cover - the bridge works without the panel
    calls = None

# Registry of command name -> handler function
_handler_registry: dict[str, Callable] = {}


def register_handler(command: str, handler: Callable) -> None:
    """Register a handler function for a command name.

    Args:
        command: Dotted command name (e.g. "scene.get_scene_info")
        handler: Function to call with **params
    """
    _handler_registry[command] = handler


def list_commands() -> list[str]:
    """Return all registered command names."""
    return sorted(_handler_registry.keys())


def _keep(step: str, request_id: str, *args: Any) -> None:
    """Note a call's start or end. A record must never break a call."""
    if calls is None or not request_id.startswith("call-"):
        return                  # test rigs pick their own ids
    try:
        getattr(calls, step)(request_id, *args)
    except Exception:
        logger.warning("Could not record call %s", request_id, exc_info=True)


def _readable(error: Exception) -> str:
    """An error message the model can act on."""
    text = str(error)
    if isinstance(error, AttributeError) and "no attribute 'ui'" in text:
        return ("Houdini has no window here, so this tool cannot work: it needs "
                "the viewport or a pane. See pictures on disk with look_at, and "
                "the scene with capture_screenshot.")
    return text


def dispatch(command: str, params: dict[str, Any],
             request_id: str = "") -> dict[str, Any]:
    """Execute a command on the main thread and return the result.

    This is called from hwebserver worker threads. It uses
    hdefereval.executeInMainThreadWithResult() to safely execute
    hou.* calls on the main thread.

    A call takes as long as Houdini needs. The client stops waiting on its
    own and collects the result later (houdini_copilot.calls).

    Args:
        command: The command name to execute
        params: Parameters to pass to the handler
        request_id: The client's id for the call, "" to keep no record

    Returns:
        A response dict with "status", "data"/"error", and "timing_ms" keys.
    """
    handler = _handler_registry.get(command)
    if handler is None:
        return {
            "status": "error",
            "error": {
                "code": "UNKNOWN_COMMAND",
                "message": f"No handler registered for command: {command}",
                "available_commands": list_commands(),
            },
        }

    start_time = time.time()
    _keep("begin", request_id, command, params)

    def _execute():
        try:
            result = handler(**params)
            return {"status": "success", "data": _json_safe(result)}
        except Exception as e:
            return {
                "status": "error",
                "error": {
                    "code": type(e).__name__,
                    "message": _readable(e),
                    "traceback": traceback.format_exc(),
                },
            }

    try:
        if HAS_HDEFEREVAL:
            container: dict[str, Any] = {}

            def _run():
                try:
                    container["result"] = hdefereval.executeInMainThreadWithResult(_execute)
                except Exception as exc:
                    container["error"] = exc
                    container["tb"] = traceback.format_exc()

            worker = threading.Thread(target=_run, daemon=True)
            worker.start()
            worker.join()

            if "error" in container:
                result = {
                    "status": "error",
                    "error": {
                        "code": "DISPATCH_ERROR",
                        "message": f"Failed to dispatch to main thread: {container['error']}",
                        "traceback": container.get("tb", ""),
                    },
                }
            else:
                result = container["result"]
        else:
            # Fallback for hython (single-threaded, no hdefereval needed)
            result = _execute()
    except Exception as e:
        result = {
            "status": "error",
            "error": {
                "code": "DISPATCH_ERROR",
                "message": f"Failed to dispatch to main thread: {e}",
                "traceback": traceback.format_exc(),
            },
        }

    result["timing_ms"] = round((time.time() - start_time) * 1000, 2)
    _keep("finish", request_id, result)
    return result
