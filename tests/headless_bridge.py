"""Run with hython: start Copilot's bridge in a Houdini without a window.

    hython headless_bridge.py <port>

Serves until stdin closes, so it goes away with the process that started it.
Started by headless.py, which polls the bridge's health call to know it is up.
"""

import os
import sys
import threading

import hou  # noqa: F401  (initialises Houdini and its packages first)
import hwebserver
from houdini_copilot_bridge import handlers, hwebserver_app  # noqa: F401  (register commands)


def exit_with_parent():
    sys.stdin.read()
    os._exit(0)


threading.Thread(target=exit_with_parent, daemon=True).start()
hwebserver.run(int(sys.argv[1]), debug=False)
threading.Event().wait()  # only reached if the server runs in the background
