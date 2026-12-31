"""setup.effect: the ready-made film shot setups (houdini_copilot_bridge.setups)."""

from __future__ import annotations

from typing import Any, Optional

from .. import setups
from ..dispatcher import register_handler


def _setup_effect(effect: str = "", options: Optional[dict] = None, **_: Any) -> dict:
    if not effect:
        return {"success": True, "options_mean": setups.OPTION_NOTES, "effects": {
            name: {"builds": about, "options": setups.options_of(name)}
            for name, (_, _, about) in setups.EFFECTS.items()}}
    return setups.build(effect, options)


register_handler("setup.effect", _setup_effect)
