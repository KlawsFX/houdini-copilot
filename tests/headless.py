"""The headless Houdini of houdini_copilot.headless, for the tests."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "houdini" / "scripts" / "python"))
from houdini_copilot.headless import Houdini, find_hython, free_port  # noqa: E402,F401

if __name__ == "__main__":
    started = time.time()
    with Houdini() as houdini:
        print(f"ready on port {houdini.port} in {time.time() - started:.0f}s")
        print("health:", json.dumps(houdini.rpc("copilot.health", timeout=5))[:300])
        commands = houdini.commands()
        print("commands:", str(commands)[:400])
        print("python:", json.dumps(houdini.python(
            "import hou\nn = hou.node('/obj').createNode('geo', 'probe')",
            "[c.path() for c in hou.node('/obj').children()]"))[:500])
