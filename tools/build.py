#!/usr/bin/env python3
"""Houdini Copilot Build without the window. See --help, or
houdini/scripts/python/houdini_copilot/headless_build.py."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "houdini" / "scripts" / "python"))
from houdini_copilot.headless_build import main  # noqa: E402

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.exit(main())
