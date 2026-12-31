"""Puts the panel's package (houdini/scripts/python/houdini_copilot) on the
path: the tool server shares its job and call records with the Houdini side."""

from __future__ import annotations

import sys
from pathlib import Path

PATH = str(Path(__file__).resolve().parents[3] / "houdini" / "scripts" / "python")
if PATH not in sys.path:
    sys.path.insert(0, PATH)
