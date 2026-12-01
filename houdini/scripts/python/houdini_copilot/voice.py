"""Voice input: dictate into the message box.

Copilot does not record or transcribe anything itself. On Windows 10 and 11
it opens the system's own dictation (the Win+H panel), which types what you
say into whatever has focus, here the message box. Nothing is installed and
no audio passes through Copilot. On other systems there is no equivalent to
call, so the microphone button is hidden.
"""

from __future__ import annotations

import sys

_VK_LWIN = 0x5B
_VK_H = 0x48
_KEYUP = 0x0002


def available() -> bool:
    return sys.platform == "win32"


def start() -> bool:
    """Open the system dictation panel. Returns False when it cannot."""
    if not available():
        return False
    try:
        import ctypes
        press = ctypes.windll.user32.keybd_event
        press(_VK_LWIN, 0, 0, 0)
        press(_VK_H, 0, 0, 0)
        press(_VK_H, 0, _KEYUP, 0)
        press(_VK_LWIN, 0, _KEYUP, 0)
        return True
    except Exception:
        return False
