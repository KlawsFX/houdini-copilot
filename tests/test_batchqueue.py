"""Tests for houdini_copilot.batchqueue and its dialog (no Houdini)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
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

from houdini_copilot import batchqueue, runner  # noqa: E402
from houdini_copilot.batchqueue import Job, QueueEngine  # noqa: E402


def jobs3():
    return [Job("/out/a", 1, 3), Job("/out/b", 1, 2), Job("/out/c", 10, 12, 1)]


def run_all(engine):
    guard = 0
    while engine.step():
        guard += 1
        assert guard < 1000
    return engine


class Frames(unittest.TestCase):
    def test_range_and_step(self):
        self.assertEqual(batchqueue.frame_list(1, 5), [1, 2, 3, 4, 5])
        self.assertEqual(batchqueue.frame_list(1, 10, 4), [1, 5, 9])
        self.assertEqual(batchqueue.frame_list(5, 1), [])
        self.assertEqual(batchqueue.frame_list(1, 3, 0), [1, 2, 3])
        self.assertEqual(batchqueue.frame_list(1, 2, 0.5), [1, 1.5, 2])

    def test_job_total(self):
        self.assertEqual(Job("/out/a", 1, 240).total, 240)


class Engine(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.patches = [
            mock.patch.object(batchqueue, "run_frame", self.fake_run),
            mock.patch.object(batchqueue, "memory_low", lambda: False),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.fail_on = None

    def fake_run(self, job, frame):
        self.calls.append((job.path, frame))
        if self.fail_on == (job.path, frame):
            raise RuntimeError("disk is full")

    def test_runs_jobs_in_order_one_frame_per_step(self):
        engine = QueueEngine(jobs3())
        self.assertTrue(engine.step())
        self.assertEqual(self.calls, [("/out/a", 1)])
        run_all(engine)
        self.assertEqual(self.calls, [
            ("/out/a", 1), ("/out/a", 2), ("/out/a", 3),
            ("/out/b", 1), ("/out/b", 2),
            ("/out/c", 10), ("/out/c", 11), ("/out/c", 12)])
        self.assertEqual([j.status for j in engine.jobs], ["done"] * 3)
        self.assertEqual([j.frames_done for j in engine.jobs], [3, 2, 3])
        self.assertTrue(engine.finished)
        self.assertIsNotNone(engine.ended)

    def test_a_failed_job_does_not_stop_the_next(self):
        self.fail_on = ("/out/a", 2)
        engine = run_all(QueueEngine(jobs3()))
        a, b, c = engine.jobs
        self.assertEqual(a.status, "failed")
        self.assertEqual(a.frames_done, 1)
        self.assertIn("disk is full", a.error)
        self.assertIn("frame 2", a.error)
        self.assertEqual((b.status, c.status), ("done", "done"))
        self.assertNotIn(("/out/a", 3), self.calls)
        self.assertIn("1 failed", engine.reason)

    def test_stop_finishes_the_frame_and_marks_the_rest_stopped(self):
        engine = QueueEngine(jobs3())
        engine.step()
        engine.step()
        engine.stop()
        self.assertFalse(engine.step())
        a, b, c = engine.jobs
        self.assertEqual((a.status, a.frames_done), ("stopped", 2))
        self.assertEqual((b.status, c.status), ("stopped", "stopped"))
        self.assertEqual(len(self.calls), 2)
        self.assertIn("Stopped by you", engine.reason)
        self.assertTrue(engine.finished)

    def test_low_memory_stops_before_the_next_frame(self):
        readings = iter([False, False, True])
        with mock.patch.object(batchqueue, "memory_low", lambda: next(readings)):
            engine = run_all(QueueEngine(jobs3()))
        a, b, c = engine.jobs
        self.assertEqual(len(self.calls), 2)        # the third frame never ran
        self.assertEqual((a.status, a.frames_done), ("stopped", 2))
        self.assertIn("memory", a.error)
        self.assertEqual((b.status, c.status), ("stopped", "stopped"))
        self.assertIn("memory", b.error)
        self.assertIn("memory", engine.reason)

    def test_an_empty_range_is_skipped(self):
        engine = run_all(QueueEngine([Job("/out/x", 5, 1), Job("/out/y", 1, 1)]))
        self.assertEqual([j.status for j in engine.jobs], ["skipped", "done"])

    def test_rerun_starts_from_scratch(self):
        jobs = jobs3()
        run_all(QueueEngine(jobs))
        self.calls.clear()
        run_all(QueueEngine(jobs))
        self.assertEqual(len(self.calls), 8)

    def test_progress_reports_every_frame(self):
        seen = []
        engine = QueueEngine([Job("/out/a", 1, 2)],
                             lambda i, f, m: seen.append((i, f, m)))
        run_all(engine)
        self.assertEqual([s[1] for s in seen], [1, 1, 2, 2])
        self.assertIn("/out/a", seen[0][2])

    def test_time_is_counted_per_job(self):
        def slow(job, frame):
            time.sleep(0.02)
        with mock.patch.object(batchqueue, "run_frame", slow):
            engine = run_all(QueueEngine([Job("/out/a", 1, 2)]))
        self.assertGreater(engine.jobs[0].seconds, 0.03)


class Report(unittest.TestCase):
    def test_contents(self):
        jobs = [Job("/out/geo1", 1, 4, status="done", frames_done=4, seconds=75,
                    output="E:/cache/geo1.0004.bgeo.sc"),
                Job("/out/bad|name", 1, 4, status="failed", frames_done=1, seconds=3,
                    error="Failed to save\nthe file"),
                Job("/out/late", 1, 4, status="stopped", error="not started: memory")]
        start = datetime(2026, 12, 1, 22, 10, 3)
        path = batchqueue.write_report(jobs, start, start + timedelta(hours=1, minutes=2),
                                       "Stopped: free memory ran low.")
        self.assertEqual(path.parent, runner.WORK_DIR / "queue")
        self.assertEqual(path.name, "queue-2026-12-01-221003.md")
        text = path.read_text(encoding="utf-8")
        self.assertIn("| /out/geo1 | 4 of 4 | 1m 15s | done | E:/cache |  |", text)
        self.assertIn("1 of 4", text)
        self.assertIn("/out/bad/name", text)               # the pipe cannot break the table
        self.assertIn("Failed to save the file", text)
        self.assertIn("Why it ended: Stopped: free memory ran low.", text)
        self.assertIn("1 done, 1 failed, 1 stopped, 0 skipped", text)
        self.assertIn("Frames: 5 of 12", text)
        self.assertIn("Total time: 1h 02m 00s", text)

    def test_latest_and_no_overwrite(self):
        start = datetime(2027, 1, 1, 8, 0, 0)
        first = batchqueue.write_report([], start, start)
        second = batchqueue.write_report([], start, start)
        self.assertNotEqual(first, second)
        later = datetime(2027, 1, 2, 8, 0, 0)
        newest = batchqueue.write_report([], later, later)
        os.utime(newest, (time.time() + 5, time.time() + 5))
        self.assertEqual(batchqueue.latest_report(), newest)

    def test_no_houdini_means_no_candidates(self):
        with mock.patch.object(batchqueue, "hou", None):
            self.assertEqual(batchqueue.candidates(), [])
            self.assertEqual(batchqueue.selected_paths(), [])
            with self.assertRaises(RuntimeError):
                batchqueue.run_frame(Job("/out/a", 1, 1), 1)


class Estimate(unittest.TestCase):
    def test_needs_two_frames(self):
        self.assertIsNone(batchqueue.estimate_left(
            [Job("/a", 1, 10, status="running", frames_done=1, seconds=4)]))

    def test_current_job_then_later_jobs(self):
        jobs = [Job("/a", 1, 10, status="running", frames_done=2, seconds=10),
                Job("/b", 1, 4)]
        # 8 frames at 5 s, then 4 frames at the same pace
        self.assertAlmostEqual(batchqueue.estimate_left(jobs), 60.0)

    def test_seconds_wording(self):
        self.assertEqual(batchqueue.format_seconds(5), "5s")
        self.assertEqual(batchqueue.format_seconds(125), "2m 05s")
        self.assertEqual(batchqueue.format_seconds(3725), "1h 02m 05s")


class _Parm:
    def __init__(self, path):
        self.path = path

    def evalAtFrame(self, frame):
        return self.path.replace("$F", str(int(frame)))


class _Rop:
    def __init__(self, path):
        self.path_parm = _Parm(path)
        self.renders = []

    def type(self):
        return mock.Mock(name="type", **{"name.return_value": "alembic"})

    def parm(self, name):
        return self.path_parm if name == "filename" else None

    def render(self, frame_range):
        self.renders.append(frame_range)


class OneFile(unittest.TestCase):
    """A ROP that writes one file (Alembic, FBX, USD) renders its range in one
    call: a frame at a time would leave only the last frame."""

    def run_queue(self, path):
        rop = _Rop(path)
        fake = mock.Mock(RopNode=_Rop, Error=ValueError, node=lambda _path: rop)
        with mock.patch.object(batchqueue, "hou", fake), \
             mock.patch.object(batchqueue, "memory_low", lambda: False):
            job = Job("/out/abc", 1, 5, 2)
            run_all(QueueEngine([job]))
        return rop, job

    def test_one_path_is_one_render_of_the_whole_range(self):
        rop, job = self.run_queue("/x/walk.abc")
        self.assertEqual(rop.renders, [(1, 5, 2)])
        self.assertEqual((job.status, job.frames_done), ("done", 3))
        self.assertEqual(job.output, "/x/walk.abc")

    def test_a_path_per_frame_still_renders_frame_by_frame(self):
        rop, job = self.run_queue("/x/walk.$F.bgeo")
        self.assertEqual(rop.renders, [(1, 1, 1), (3, 3, 1), (5, 5, 1)])
        self.assertEqual((job.status, job.frames_done), ("done", 3))


class Memory(unittest.TestCase):
    def test_uses_the_watchdog_limit_with_a_second_reading(self):
        with mock.patch.object(batchqueue.hardware, "detect", return_value={}), \
             mock.patch.object(batchqueue.time, "sleep"), \
             mock.patch.object(batchqueue.hardware, "memory_critical",
                               side_effect=[True, False]):
            self.assertFalse(batchqueue.memory_low())
        with mock.patch.object(batchqueue.hardware, "detect", return_value={}), \
             mock.patch.object(batchqueue.time, "sleep"), \
             mock.patch.object(batchqueue.hardware, "memory_critical",
                               return_value=True):
            self.assertTrue(batchqueue.memory_low())


@unittest.skipIf(QtCore is None, "no Qt binding")
class Runner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtCore.QCoreApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.calls = []
        for target, value in (("run_frame", self.fake_run),
                              ("memory_low", lambda: False)):
            patch = mock.patch.object(batchqueue, target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fake_run(self, job, frame):
        self.calls.append((job.path, frame))
        if len(self.calls) == 2 and self.stop_at_two:
            self.runner.stop()           # pressed while a frame is rendering

    stop_at_two = False

    def wait(self, runner_obj, timeout=5.0):
        done = []
        runner_obj.finished.connect(done.append)
        end = time.time() + timeout
        while not done and time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)
        return done

    def test_runs_and_writes_a_report(self):
        self.runner = batchqueue.QueueRunner(interval_ms=1)
        progress = []
        self.runner.progress.connect(lambda i, f, m: progress.append((i, f)))
        self.runner.start(jobs3())
        self.assertTrue(self.runner.running())
        done = self.wait(self.runner)
        self.assertEqual(len(done), 1)
        self.assertTrue(Path(done[0]).exists())
        self.assertFalse(self.runner.running())
        self.assertEqual(len(self.calls), 8)
        self.assertTrue(progress)

    def test_stop_during_a_frame_finishes_it_then_stops(self):
        self.stop_at_two = True
        self.runner = batchqueue.QueueRunner(interval_ms=1)
        jobs = jobs3()
        self.runner.start(jobs)
        done = self.wait(self.runner)
        self.assertEqual(len(done), 1)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([j.status for j in jobs], ["stopped"] * 3)
        text = Path(done[0]).read_text(encoding="utf-8")
        self.assertIn("Stopped by you", text)


@unittest.skipIf(QtWidgets is None, "no Qt binding")
class Dialog(unittest.TestCase):
    COLORS = {"text": "#cccccc", "dim": "#808080", "border": "#555555",
              "user_bg": "#444444", "input_bg": "#2b2b2b", "accent": "#d9822b"}

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make(self):
        from houdini_copilot import batchqueue_dialog
        dialog = batchqueue_dialog.QueueDialog(self.COLORS)
        self.addCleanup(dialog.deleteLater)
        dialog.add_jobs(jobs3())
        return dialog

    def test_rows_and_editing(self):
        dialog = self.make()
        self.assertEqual(dialog.table.rowCount(), 3)
        dialog.table.cellWidget(0, 2).setValue(7)
        self.assertEqual(dialog.jobs[0].end, 7)
        self.assertEqual(dialog.table.item(0, 4).text(), "0 of 7")

    def test_move_and_remove(self):
        dialog = self.make()
        dialog.table.selectRow(1)
        dialog._move(-1)
        self.assertEqual([j.path for j in dialog.jobs], ["/out/b", "/out/a", "/out/c"])
        dialog._move(1)
        dialog._move(1)
        self.assertEqual([j.path for j in dialog.jobs], ["/out/a", "/out/c", "/out/b"])
        dialog.table.selectRow(0)
        dialog._remove()
        self.assertEqual([j.path for j in dialog.jobs], ["/out/c", "/out/b"])

    def test_editing_is_off_while_running(self):
        dialog = self.make()
        dialog._set_running(True)
        self.assertFalse(dialog.start_button.isEnabled())
        self.assertFalse(dialog.add_button.isEnabled())
        self.assertFalse(dialog.table.cellWidget(0, 1).isEnabled())
        self.assertTrue(dialog.stop_button.isEnabled())
        dialog._set_running(False)
        self.assertTrue(dialog.table.cellWidget(0, 1).isEnabled())
        self.assertFalse(dialog.stop_button.isEnabled())

    def test_start_runs_and_reports(self):
        dialog = self.make()
        with mock.patch.object(batchqueue, "run_frame", lambda job, frame: None), \
             mock.patch.object(batchqueue, "memory_low", lambda: False):
            dialog.runner._timer.setInterval(1)
            dialog._start()
            end = time.time() + 5
            while dialog.runner.running() and time.time() < end:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()
        self.assertEqual([j.status for j in dialog.jobs], ["done"] * 3)
        self.assertIn("Report:", dialog.status.text())
        self.assertTrue(dialog.start_button.isEnabled())

    def test_start_with_nothing_says_so(self):
        from houdini_copilot import batchqueue_dialog
        dialog = batchqueue_dialog.QueueDialog(self.COLORS)
        dialog._start()
        self.assertIn("Add something", dialog.status.text())


if __name__ == "__main__":
    unittest.main()
