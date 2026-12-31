"""Run with hython: start Copilot's bridge in a Houdini without a window.

    hython serve.py <port>

Serves until stdin closes, so it goes away with the process that started it.
Started by houdini_copilot.headless, which polls the bridge's health call to
know it is up.
"""

import os
import sys
import threading

# This copy of the plugin comes first: run as a script, Python only knows this
# file's own folder.
sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import hou  # noqa: F401,E402  (initialises Houdini and its packages first)
import hwebserver
from houdini_copilot import local_access  # noqa: E402
from houdini_copilot_bridge import handlers, hwebserver_app  # noqa: F401  (register commands)


def exit_with_parent():
    sys.stdin.read()
    local_access.forget(int(sys.argv[1]))
    os._exit(0)


threading.Thread(target=exit_with_parent, daemon=True).start()
local_access.run(hwebserver, int(sys.argv[1]))
threading.Event().wait()  # only reached if the server runs in the background
