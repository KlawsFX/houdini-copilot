"""Watches the network the user is looking at for nodes that turn red."""

from __future__ import annotations

try:
    from PySide6 import QtCore
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore

from . import nodemenu

MAX_MESSAGE = 200


def scan(parent_path: str, limit: int = 300) -> list[dict]:
    """Nodes directly inside parent_path with errors from the last cook (never cooks)."""
    found: list[dict] = []
    try:
        import hou
        parent = hou.node(parent_path)
        if parent is None:
            return found
        for node in parent.children():
            try:
                lines = [str(e).strip() for e in (node.errors() or ()) if str(e).strip()]
            except Exception:
                continue
            if not lines:
                continue
            found.append({"path": node.path(), "message": lines[0][:MAX_MESSAGE]})
            if len(found) >= limit:
                break
    except Exception:
        pass
    return found


def current_network() -> str | None:
    """The path the user's network editor shows, or None without a UI."""
    try:
        import hou
        if not hou.isUIAvailable():
            return None
        tab = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        return tab.pwd().path() if tab is not None else None
    except Exception:
        return None


def fix_prompt(entry: dict) -> str:
    """The Build message for one erroring node (same wording as the right-click menu)."""
    return nodemenu.fix_text(entry.get("path", ""), entry.get("message", ""))


class ErrorWatch(QtCore.QObject):
    """Polls the viewed network; emits changed(list) when the set of erroring nodes changes."""

    changed = QtCore.Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.poll)
        self._paused = False
        self._dismissed: dict[str, str] = {}   # path -> message that was waved away
        self._last: list[str] | None = None    # paths last emitted
        self._network: str | None = None

    def start(self, interval_ms: int = 2500) -> None:
        self._timer.start(int(interval_ms))

    def stop(self) -> None:
        self._timer.stop()

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)

    def dismiss(self, path: str) -> None:
        """Do not report this node again until its error text changes."""
        for entry in (self._entries or []):
            if entry["path"] == path:
                self._dismissed[path] = entry["message"]
        self._dismissed.setdefault(path, "")
        self.poll()

    _entries: list | None = None

    def poll(self) -> None:
        if self._paused:
            return
        try:
            self._poll()
        except Exception:
            pass

    def _poll(self) -> None:
        network = current_network()
        if network is None:
            entries: list[dict] = []
        else:
            entries = scan(network)
        if network != self._network:
            self._network = network
            self._dismissed.clear()
        self._entries = entries
        live = {e["path"] for e in entries}
        for path in list(self._dismissed):
            if path not in live:
                del self._dismissed[path]   # fixed, so a new error is reported again
        shown = [e for e in entries
                 if e["path"] not in self._dismissed
                 or self._dismissed[e["path"]] != e["message"]]
        for e in shown:
            self._dismissed.pop(e["path"], None)
        paths = [e["path"] for e in shown]
        if paths != self._last:
            self._last = paths
            self.changed.emit(shown)
