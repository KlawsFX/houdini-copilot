"""Handler modules for Houdini Copilot.

Importing this package registers all command handlers with the dispatcher.
Each submodule calls register_handler() at import time.
"""

from __future__ import annotations

# Built-in
import importlib
import logging
import traceback

logger = logging.getLogger(__name__)

###### Handler module loading

_HANDLER_MODULES = [
    "scene_handlers",
    "node_handlers",
    "graph_handlers",
    "help_handlers",
    "parameter_handlers",
    "code_handlers",
    "dop_handlers",
    "animation_handlers",
    "rendering_handlers",
    "viewport_handlers",
    "geometry_handlers",
    "lops_handlers",
    "top_handlers",
    "cop_handlers",
    "hda_handlers",
    "vex_handlers",
    "context_handlers",
    "workflow_handlers",
    "material_handlers",
    "chop_handlers",
    "cache_handlers",
    "take_handlers",
    "setup_handlers",
    "polyhaven_handlers",
    "model3d_handlers",
    "fal_handlers",
    "splat_handlers",
    "parts_handlers",
    "look_handlers",
    "realism_handlers",
    "reference_handlers",
    "job_handlers",
    "picture_check_handlers",
]

_loaded = []
_failed = []

for _module_name in _HANDLER_MODULES:
    try:
        importlib.import_module(f".{_module_name}", __package__)
        _loaded.append(_module_name)
    except Exception:
        _failed.append(_module_name)
        logger.warning(
            "Failed to load handler module '%s':\n%s",
            _module_name,
            traceback.format_exc(),
        )

# Internal
from houdini_copilot_bridge.dispatcher import list_commands  # noqa: E402

_total = len(_HANDLER_MODULES)
_command_count = len(list_commands())

print(
    f"[houdini_copilot_mcp] Loaded {len(_loaded)}/{_total} handler modules "
    f"({_command_count} commands registered)"
)

if _failed:
    print(f"[houdini_copilot_mcp] Failed modules: {', '.join(_failed)}")
