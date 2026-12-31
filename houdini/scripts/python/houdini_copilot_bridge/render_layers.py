"""Karma renders the plugin sets up also write depth, normal and albedo.
Without depth, light beams, haze and reflections cannot be added later."""

from __future__ import annotations

# The Karma nodes that have the switches, and the switches.
NODES = ("karma", "karmarendersettings", "karmarenderproperties")
LAYERS = ("hitPz", "hitN", "albedo")


def add(node) -> None:
    """Switch the layers on for a Karma node that was just created. Anything
    else is left alone."""
    if node is None or node.type().name().split("::")[0] not in NODES:
        return
    for name in LAYERS:
        parm = node.parm(name)
        if parm is not None:
            parm.set(1)
