"""Tests for houdini_copilot.libscan (no Houdini, no network)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
hfs = os.environ.get("HFS")
if hfs and hasattr(os, "add_dll_directory"):
    os.add_dll_directory(str(Path(hfs) / "bin"))
    sys.path.insert(0, str(Path(hfs) / f"python{sys.version_info.major}"
                           f"{sys.version_info.minor}" / "lib" / "site-packages-forced"))
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:
    QtCore = QtWidgets = None

from houdini_copilot import libscan, runner  # noqa: E402


class Commands(unittest.TestCase):
    def test_two_commands_in_order(self):
        with mock.patch.object(libscan, "python_command", return_value="py.exe"):
            scan, index = libscan.commands(r"C:\My Files\hip")
        out = str(runner.LIBRARY_DB.parent)
        self.assertEqual(scan[:2], ["py.exe", "-I"])
        self.assertTrue(scan[2].endswith("scan.py"))
        self.assertEqual(scan[3], r"C:\My Files\hip")   # one argument
        self.assertEqual(scan[scan.index("--out") + 1], out)
        self.assertEqual(index[:2], ["py.exe", "-I"])
        self.assertTrue(index[2].endswith("index.py"))
        self.assertEqual(index[index.index("--out") + 1], out)

    def test_python_command_follows_runner(self):
        with mock.patch.object(runner, "find_library_command",
                               return_value=["venv-python", "server.py"]):
            self.assertEqual(libscan.python_command(), "venv-python")
        with mock.patch.object(runner, "find_library_command", return_value=None):
            self.assertIsNone(libscan.python_command())


@unittest.skipIf(QtCore is None, "PySide6 is not importable here")
class Job(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def run_job(self, cmds, stop_after_first_line=False, timeout=15.0):
        job = libscan.ScanJob()
        lines, done = [], []
        job.progress.connect(lines.append)
        job.finished.connect(lambda ok, text: done.append((ok, text)))
        if stop_after_first_line:
            job.progress.connect(lambda _l: job.stop())
        with mock.patch.object(libscan, "commands", return_value=cmds):
            job.start("ignored")
        loop = QtCore.QEventLoop()
        job.finished.connect(lambda *_: loop.quit())
        QtCore.QTimer.singleShot(int(timeout * 1000), loop.quit)
        if not done:
            loop.exec() if hasattr(loop, "exec") else loop.exec_()
        return job, lines, done

    def test_two_commands_succeed(self):
        py = sys.executable
        _job, lines, done = self.run_job([
            [py, "-c", "print('found: 2 .hip')"],
            [py, "-c", "print('dumped 2, failed 0, 1s total')"]])
        self.assertEqual(lines, ["found: 2 .hip", "dumped 2, failed 0, 1s total"])
        self.assertEqual(done, [(True, "dumped 2, failed 0, 1s total")])

    def test_failure_reports_last_line(self):
        py = sys.executable
        _job, lines, done = self.run_job([
            [py, "-c", "print('found: 1 .hip'); print('boom'); raise SystemExit(3)"],
            [py, "-c", "print('never')"]])
        self.assertNotIn("never", lines)
        self.assertEqual(done, [(False, "boom")])

    def test_missing_program_fails(self):
        _job, _lines, done = self.run_job([["no-such-program-xyz"]])
        self.assertEqual(len(done), 1)
        self.assertFalse(done[0][0])

    def test_stop_ends_long_command(self):
        py = sys.executable
        code = ("import time,sys; print('found: 1 .hip', flush=True); "
                "time.sleep(60)")
        job, _lines, done = self.run_job([[py, "-c", code]],
                                         stop_after_first_line=True)
        self.assertEqual(len(done), 1)
        self.assertFalse(done[0][0])
        self.assertFalse(job.running())


if __name__ == "__main__":
    unittest.main()
