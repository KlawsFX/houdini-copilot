"""Scan a folder of the user's Houdini files into the local library.

Runs tools/library/scan.py and then index.py, one after the other, the same
way a terminal would, and reports what they print.
"""

from __future__ import annotations

import os

try:
    from PySide6 import QtCore
except ImportError:  # Houdini 20.5 and older
    try:
        from PySide2 import QtCore
    except ImportError:  # plain Python, for the command helpers only
        QtCore = None

from . import runner

_TOOLS = runner.REPO_ROOT / "tools" / "library"
_NO_WINDOW = 0x08000000   # CREATE_NO_WINDOW


def python_command() -> str | None:
    """The Python that runs the library tools, or None when there is none."""
    command = runner.find_library_command()
    return command[0] if command else None


def out_dir() -> str:
    """Where scan.py and index.py write: the folder holding the library."""
    return str(runner.LIBRARY_DB.parent)


def commands(root: str) -> list[list[str]]:
    """The scan command, then the index command (program first)."""
    python = python_command() or "python"
    out = out_dir()
    return [
        [python, "-I", str(_TOOLS / "scan.py"), root, "--out", out],
        [python, "-I", str(_TOOLS / "index.py"), "--out", out],
    ]


class ScanJob(QtCore.QObject if QtCore else object):
    """Runs the scan and index commands off the UI thread."""

    if QtCore:
        progress = QtCore.Signal(str)
        finished = QtCore.Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc = None
        self._queue: list[list[str]] = []
        self._stopped = False
        self._summary = ""
        self._last = ""
        self._buffer = ""

    def running(self) -> bool:
        return self._proc is not None

    def start(self, root: str) -> None:
        if self.running():
            return
        self._queue = [list(c) for c in commands(root)]
        self._stopped = False
        self._summary = ""
        self._last = ""
        self._next()

    def stop(self) -> None:
        if self._proc is not None:
            self._stopped = True
            self._queue = []
            self._proc.kill()

    def _next(self) -> None:
        command = self._queue.pop(0)
        proc = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for key in runner.STRIP_ENV:
            env.remove(key)
        # HOME moves Houdini's preference folder; HFS passes through as is.
        for key in env.keys():
            if key.upper() == "HOME":
                env.remove(key)
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        modifier = getattr(proc, "setCreateProcessArgumentsModifier", None)
        if modifier is not None and os.name == "nt":
            try:
                modifier(self._hide_console)
            except Exception:
                pass
        proc.readyReadStandardOutput.connect(self._on_output)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc = proc
        self._buffer = ""
        proc.start(command[0], command[1:])

    @staticmethod
    def _hide_console(args) -> None:
        args.flags |= _NO_WINDOW

    def _on_output(self) -> None:
        if self._proc is None:
            return
        data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._buffer += data.replace("\r\n", "\n").replace("\r", "\n")
        *lines, self._buffer = self._buffer.split("\n")
        for line in lines:
            self._line(line)

    def _line(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        self._last = line
        if line.startswith("nothing to dump"):
            # Every scene in the folder was read on an earlier scan.
            self._summary = "Nothing new: this folder was already scanned."
            self.progress.emit("No new scenes. Updating the index…")
            return
        if line.startswith("dumped "):
            self._summary = line
        self.progress.emit(line)

    def _on_error(self, error) -> None:
        if error == QtCore.QProcess.FailedToStart and self._proc is not None:
            reason = "Could not start the library tools: " + self._proc.errorString()
            self._proc = None
            self._queue = []
            self.finished.emit(False, reason)

    def _on_finished(self, exit_code=0, _status=None) -> None:
        if self._proc is None:
            return
        self._on_output()
        if self._buffer.strip():
            self._line(self._buffer)
        self._buffer = ""
        proc, self._proc = self._proc, None
        proc.deleteLater()
        if self._stopped:
            self.finished.emit(False, "Stopped.")
        elif exit_code != 0:
            self._queue = []
            self.finished.emit(
                False, self._last or f"The library tools failed (exit {exit_code}).")
        elif self._queue:
            self._next()
        else:
            self.finished.emit(True, self._summary or self._last or "Done.")

