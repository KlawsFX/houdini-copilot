"""Houdini Copilot: start the bridge once Houdini's UI is ready.

Houdini runs every uiready.py on its path, one per Python version folder.
"""

try:
    from houdini_copilot import bridge

    bridge.start_at_launch()
except Exception as exc:
    print(f"[houdini-copilot] Bridge start skipped: {exc}")
