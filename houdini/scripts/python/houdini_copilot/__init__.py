"""Houdini Copilot: an Ask/Teach/Build assistant panel for Houdini."""

__version__ = "0.2.0"

from . import guard

# In Houdini: the assistant can never open, replace or save the .hip file.
guard.install()
