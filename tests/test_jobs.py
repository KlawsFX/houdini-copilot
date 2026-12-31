"""The job runner and slow tool calls, without Houdini.

    .venv/Scripts/python.exe -m unittest tests.test_jobs -v

Jobs here are real processes (this Python running a line of code).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mcp"))
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_houdini  # noqa: E402
from houdini_copilot import calls, guard, jobnode, jobs, procs, runner, turns  # noqa: E402
from houdini_copilot_bridge import dispatcher  # noqa: E402
from houdini_copilot_mcp import tools as _tools_registered  # noqa: E402,F401
from houdini_copilot_mcp import server  # noqa: E402
from houdini_copilot_mcp.bridge import HoudiniBridge  # noqa: E402
from houdini_copilot_mcp.errors import HoudiniCommandError, StillRunning  # noqa: E402
from houdini_copilot_mcp.tools import jobs as job_tools  # noqa: E402

WRITE = "import sys; open(sys.argv[1], 'w').write('picture')"
SLEEP = "import time; time.sleep(60)"


def python(code: str, *args) -> list:
    return [sys.executable, "-c", code, *map(str, args)]


def kill(who: dict | None) -> None:
    """End one of this test's own processes, checked by its start time."""
    if not jobs.alive(who):
        return
    os.kill(who["pid"], 9)
    end = time.time() + 10
    while jobs.alive(who) and time.time() < end:
        time.sleep(0.05)


class Case(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        patch = mock.patch.object(runner, "WORK_DIR", self.work)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.work, True)
        self.addCleanup(self.stop_jobs)
        # The supervisor is another process: it reads the folder from here.
        # No memory floor and no spacing: the test PC may be busy.
        env = mock.patch.dict(os.environ, {"HOUDINI_COPILOT_HOME": str(self.work),
                                           "HOUDINI_COPILOT_KEEP_GB": "0",
                                           "HOUDINI_COPILOT_JOB_SPACING": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.out = (self.work / "out.exr").as_posix()

    def stop_jobs(self):
        for folder in jobs.home().glob("job-*"):
            job = jobs.read_json(folder / "job.json") or {}
            kill(jobs.read_json(folder / "process.json"))
            kill(job.get("child"))
        for process in list(jobs._started):
            process.wait(timeout=20)
            jobs._started.remove(process)

    def job(self, command, outputs=None, **extra) -> str:
        folder = jobs.create(command, outputs or [self.out],
                             cwd=str(self.work), **extra)
        jobs.launch(folder)
        return folder.name

    def until(self, check, seconds: float = 40):
        end = time.time() + seconds
        while time.time() < end:
            value = check()
            if value:
                return value
            time.sleep(0.1)
        self.fail("timed out")

    def ended(self, job_id: str) -> dict:
        return self.until(lambda: (jobs.status(job_id)["state"] in jobs.FINISHED
                                   and jobs.status(job_id)))

    def running(self, job_id: str) -> dict:
        """Running, with its work started."""
        return self.until(lambda: (jobs.status(job_id).get("child")
                                   and jobs.status(job_id)["state"] == "running"
                                   and jobs.status(job_id)))


class Jobs(Case):
    def test_a_job_that_finishes(self):
        job_id = self.job(python(WRITE, self.out))
        job = self.ended(job_id)
        self.assertEqual((job["state"], job["reason"]), ("done", ""))
        report, ready, fresh = jobs.poll(job_id)
        self.assertTrue(ready)
        self.assertEqual(fresh, [self.out])
        self.assertEqual(report["outputs"], "1 of 1 written")
        self.assertNotIn("log_tail", report)

    def test_a_job_that_fails_says_why(self):
        job_id = self.job(python("print('disk full'); raise SystemExit(3)"))
        job = self.ended(job_id)
        self.assertEqual(job["state"], "failed")
        self.assertIn("exit code 3", job["reason"])
        self.assertIn("disk full", jobs.poll(job_id)[0]["log_tail"])

    def test_a_program_that_is_not_there_never_starts(self):
        job = self.ended(self.job([str(self.work / "no-such-husk.exe")]))
        self.assertEqual(job["state"], "never started")
        self.assertIn("could not be started", job["reason"])

    def test_exit_code_0_without_the_file_is_a_failure(self):
        job = self.ended(self.job(python("pass")))
        self.assertEqual(job["state"], "failed")
        self.assertIn("exit code 0", job["reason"])
        self.assertIn("1 of 1 outputs not written", job["reason"])

    def test_an_old_file_or_an_empty_one_does_not_count(self):
        Path(self.out).write_text("from yesterday")
        self.assertEqual(self.ended(self.job(python("pass")))["state"], "failed")
        os.remove(self.out)
        empty = python("import sys; open(sys.argv[1], 'w')", self.out)
        self.assertEqual(self.ended(self.job(empty))["state"], "failed")

    def test_a_file_written_again_counts_whatever_the_exit_code(self):
        Path(self.out).write_text("old")
        code = WRITE + "; raise SystemExit(1)"
        job = self.ended(self.job(python(code, self.out)))
        self.assertEqual(job["state"], "done")
        self.assertIn("exit code 1", job["reason"])

    def test_every_frame_must_be_there(self):
        outputs = jobs.expand_outputs(["a.####.exr"], [1, 3], str(self.work))
        self.assertEqual([Path(p).name for p in outputs],
                         ["a.0001.exr", "a.0002.exr", "a.0003.exr"])
        job = self.ended(self.job(python(WRITE, outputs[0]), outputs))
        self.assertEqual(job["state"], "failed")
        self.assertIn("2 of 3 outputs not written", job["reason"])

    def test_frame_marks(self):
        here = str(self.work)
        names = [Path(p).name for p in jobs.expand_outputs(
            ["b.$F4.exr", "c.${F}.exr", "d.%03d.exr"], [7, 7], here)]
        self.assertEqual(names, ["b.0007.exr", "c.7.exr", "d.007.exr"])
        self.assertEqual(Path(jobs.expand_outputs(["b.$F4.exr"], None, here)[0]).name,
                         "b.*.exr")
        self.assertEqual(Path(jobs.expand_outputs(["$FILE.exr"], [1, 2], here)[0]).name,
                         "$FILE.exr")

    def test_two_jobs_never_write_the_same_files(self):
        first = self.job(python(SLEEP))
        with self.assertRaisesRegex(ValueError, first):
            jobs.create(python("pass"), [self.out])

    def test_a_restart_in_the_middle(self):
        first = (self.work / "f.1").as_posix()
        second = (self.work / "f.2").as_posix()
        code = WRITE + "; import time; time.sleep(60)"
        job_id = self.job(python(code, first), [first, second])
        job = self.running(job_id)
        self.until(lambda: os.path.isfile(first))
        # What a restart does: both processes gone, the files stay.
        kill(jobs.read_json(jobs.folder_of(job_id) / "process.json"))
        kill(job["child"])
        job = jobs.status(job_id)
        self.assertEqual(job["state"], "failed")
        self.assertIn("ended before it finished", job["reason"])
        self.assertIn("1 of 2 outputs not written", job["reason"])
        self.assertEqual(jobs.recent()[0]["state"], "failed")

    def test_work_that_goes_on_without_its_supervisor_is_still_running(self):
        job_id = self.job(python(SLEEP))
        self.running(job_id)
        kill(jobs.read_json(jobs.folder_of(job_id) / "process.json"))
        self.assertEqual(jobs.status(job_id)["state"], "running")

    def test_a_job_goes_on_when_whoever_started_it_is_killed(self):
        starter = subprocess.Popen(python(
            "import sys, time\n"
            f"sys.path.insert(0, r'{ROOT / 'houdini' / 'scripts' / 'python'}')\n"
            "from houdini_copilot import jobs\n"
            "work = [sys.executable, '-c', 'import sys, time; time.sleep(3); '\n"
            "        'open(sys.argv[1], \"w\").write(\"x\")', sys.argv[1]]\n"
            "folder = jobs.create(work, [sys.argv[1]])\n"
            "jobs.launch(folder)\n"
            "print(folder.name, flush=True)\n"
            "time.sleep(60)\n", self.out), stdout=subprocess.PIPE, text=True)
        try:
            job_id = starter.stdout.readline().strip()
        finally:
            starter.kill()
            starter.wait()
            starter.stdout.close()
        self.assertEqual(self.ended(job_id)["state"], "done")

    def test_a_reused_process_number_is_not_the_job(self):
        me = jobs.identity(os.getpid())
        self.assertTrue(jobs.alive(me))
        stranger = {"pid": os.getpid(), "start": "1"}     # same number, other start
        self.assertFalse(jobs.alive(stranger))
        folder = jobs.create(python("pass"), [self.out])
        jobs.write_json(folder / "job.json", {
            **jobs.read_json(folder / "job.json"), "state": "running",
            "before": {}, "started": time.time(), "child": stranger})
        jobs.write_json(folder / "process.json", stranger)
        job = jobs.status(folder.name)
        self.assertEqual(job["state"], "failed")

    def test_a_job_whose_process_never_came_up_never_started(self):
        folder = jobs.create(python("pass"), [self.out])
        self.assertEqual(jobs.status(folder.name)["state"], "waiting")
        jobs.write_json(folder / "process.json", {"pid": os.getpid(), "start": "1"})
        self.assertEqual(jobs.status(folder.name)["state"], "never started")

    def test_it_waits_for_memory_and_then_gives_up(self):
        folder = jobs.create(python("pass"), [self.out])
        # Plenty of RAM free, but almost nothing left to commit.
        with mock.patch.object(turns, "memory", return_value=(24.0, 7.0, 64.0)), \
                mock.patch.dict(os.environ, {"HOUDINI_COPILOT_KEEP_GB": "10"}), \
                mock.patch.object(jobs, "TURN_WAIT", 0.2), \
                mock.patch.object(jobs, "TURN_POLL", 0.05):
            jobs.supervise(folder)
        job = jobs.status(folder.name)
        self.assertEqual(job["state"], "never started")
        self.assertIn("7.0 GB left to commit", job["reason"])

    def test_one_good_reading_after_a_low_one_is_not_enough(self):
        folder = jobs.create(python(WRITE, self.out), [self.out])
        readings = iter([(40.0, 3.0, 64.0)])
        began = time.monotonic()
        with mock.patch.object(turns, "memory",
                               side_effect=lambda: next(readings, (40.0, 40.0, 64.0))), \
                mock.patch.dict(os.environ, {"HOUDINI_COPILOT_KEEP_GB": "10"}), \
                mock.patch.object(jobs, "TURN_POLL", 0.3):
            jobs.supervise(folder)
        self.assertGreater(time.monotonic() - began, 0.85)
        self.assertEqual(jobs.status(folder.name)["state"], "done")


GRANDCHILD = """
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
open(sys.argv[1], 'w').write(str(child.pid))
time.sleep(120)
"""

TICK = """
import sys, time
for i in range(40):
    open(sys.argv[1], 'a').write('.')
    time.sleep(0.1)
open(sys.argv[2], 'w').write('done')
"""


class Stopping(Case):
    def test_a_stop_ends_the_job_and_everything_it_started(self):
        note = self.work / "grandchild"
        job_id = self.job(python(GRANDCHILD, note))
        self.until(lambda: note.exists() and note.read_text())
        grandchild = procs.identity(int(note.read_text()))
        work = self.running(job_id)["child"]
        self.assertTrue(procs.alive(grandchild))
        job = jobs.stop(job_id)
        self.assertEqual((job["state"], job["reason"]), ("stopped", "stopped with stop_job"))
        self.until(lambda: not procs.alive(work) and not procs.alive(grandchild))
        self.assertEqual(jobs.writing(job["outputs"]), "")

    def test_a_waiting_job_is_stopped_before_it_begins(self):
        folder = jobs.create(python(WRITE, self.out), [self.out])
        jobs.write_json(folder / "stop.json", {})
        jobs.supervise(folder)
        self.assertEqual(jobs.status(folder.name)["state"], "stopped")
        self.assertFalse(Path(self.out).exists())

    def test_the_tool_stops_a_job(self):
        job_id = self.job(python(SLEEP))
        self.running(job_id)
        content = asyncio.run(server.mcp.call_tool("stop_job", {"job": job_id}))
        self.assertEqual(json.loads(content[0].text)["state"], "stopped")


class Turns(Case):
    """Who may start, and who gives way (turns.py)."""

    def other(self, job="job-a", state="running", **more) -> dict:
        return {"job": job, "state": state, "created": 1.0, "started": 100.0, **more}

    def why(self, job=None, others=(), cards=(), short="", now=1000.0):
        return turns.turn(job or {"created": 5.0}, list(others), list(cards), short, now)

    def test_memory_cards_and_order(self):
        self.assertEqual(self.why(), ("", ""))
        self.assertEqual(self.why(short="3 GB free")[1], "memory")
        card = {"created": 5.0, "wants_card": True}
        self.assertEqual(self.why(card)[1], "card")
        self.assertIn("--engine cpu", self.why(card)[0])
        self.assertEqual(self.why(card, cards=[1]), ("", ""))
        first = self.other(state="waiting")
        self.assertIn("job-a was first", self.why(others=[first])[0])
        # An older render waiting for a card does not hold back other work.
        stuck = self.other(state="waiting", wants_card=True)
        self.assertEqual(self.why(others=[stuck]), ("", ""))
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_JOB_SPACING": "45"}):
            self.assertEqual(self.why(others=[self.other()], now=120.0)[1], "spacing")
            self.assertEqual(self.why(others=[self.other()], now=200.0), ("", ""))

    def test_the_newest_job_gives_way_first(self):
        old, new = {"started": 1.0}, {"started": 2.0}
        running = lambda job, **more: {"state": "running", **job, **more}
        self.assertTrue(turns.should_pause(new, [running(old)], 3.0, 10.0))
        self.assertFalse(turns.should_pause(old, [running(new)], 3.0, 10.0))
        self.assertFalse(turns.should_pause(new, [], 3.0, 10.0))     # alone
        self.assertTrue(turns.should_pause(new, [], 1.0, 10.0))      # nearly gone
        held = {**new, "paused": True}
        self.assertTrue(turns.should_pause(held, [], 5.0, 10.0))
        self.assertFalse(turns.should_pause(held, [], 9.0, 10.0))
        self.assertTrue(turns.should_pause(
            held, [running(old, paused=True)], 9.0, 10.0))

    def test_which_commands_render_on_a_card(self):
        self.assertTrue(turns.command_wants_card(["C:/h/bin/husk.exe", "a.usd"]))
        self.assertFalse(turns.command_wants_card(["husk", "--engine", "cpu", "a.usd"]))
        self.assertFalse(turns.command_wants_card(["hython", "cook.py"]))

    def test_no_more_than_two_renders_others_counted(self):
        mine = {"created": 5.0, "renders": True}
        running = self.other(renders=True)
        self.assertEqual(turns.turn(mine, [running], [], "", 1000.0, 0), ("", ""))
        why, kind = turns.turn(mine, [running], [], "", 1000.0, 1)
        self.assertEqual(kind, "slot")
        self.assertIn("free render slot", why)
        self.assertIn("1 not started by the job runner", why)
        # A job whose own program runs husk holds a slot too.
        script = self.other(husks=2)
        self.assertEqual(turns.turn(mine, [script], [], "", 1000.0, 0)[1], "slot")
        # A render waiting for a slot does not hold back other work.
        stuck = self.other(state="waiting", renders=True)
        self.assertEqual(turns.turn({"created": 5.0}, [stuck], [], "", 1000.0, 2), ("", ""))
        self.assertTrue(turns.command_renders(["C:/h/bin/husk.exe", "--engine", "cpu"]))
        self.assertFalse(turns.command_renders(["hython", "cook.py"]))

    def test_a_render_waits_while_two_others_run_husk(self):
        out = (self.work / "a.exr").as_posix()
        husks = [{101, 102}]
        with mock.patch.object(turns, "husks", side_effect=lambda: husks[0]), \
                mock.patch.object(jobs, "TURN_POLL", 0.05):
            folder = jobs.create(python(WRITE, out), [out], renders=True)
            jobs.write_json(folder / "process.json", jobs.identity(os.getpid()))
            self.run_here(folder)
            job = lambda: jobs.read_json(folder / "job.json")
            self.until(lambda: "free render slot" in job()["reason"])
            self.assertFalse(Path(out).exists())
            husks[0] = {101}
            self.assertEqual(self.ended(folder.name)["state"], "done")
        (folder / "process.json").unlink()

    def test_which_programs_run(self):
        self.assertIn(os.getpid(), procs.named(Path(sys.executable).stem[:6]))

    def test_a_render_started_elsewhere_holds_its_card(self):
        rows = [["GPU-b", "41", "C:\\h\\bin\\husk.exe"],
                ["GPU-a", "42", "C:\\h\\houdinifx.exe"],
                ["GPU-a", "43", "husk.exe"]]
        with mock.patch.object(turns, "_smi", return_value=rows):
            found = {"GPU-a": 0, "GPU-b": 1}
            self.assertEqual(turns.outside_renders(found, {43}), {1})

    def run_here(self, folder):
        thread = threading.Thread(target=jobs.supervise, args=(folder,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        return thread

    def test_two_renders_take_one_card_in_turn(self):
        go = self.work / "go"
        code = ("import os, sys, time\n"
                "while not os.path.exists(sys.argv[2]): time.sleep(0.05)\n"
                "open(sys.argv[1], 'w').write(os.environ.get('CUDA_VISIBLE_DEVICES', '-'))\n")
        outs = [(self.work / n).as_posix() for n in ("a.exr", "b.exr")]
        with mock.patch.object(turns, "cards", return_value={"GPU-a": 0}), \
                mock.patch.object(turns, "outside_renders", return_value=set()), \
                mock.patch.object(jobs, "TURN_POLL", 0.05), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CUDA_VISIBLE_DEVICES", None)
            folders = [jobs.create(python(code, out, go), [out], wants_card=True)
                       for out in outs]
            for folder in folders:       # supervised in this process
                jobs.write_json(folder / "process.json", jobs.identity(os.getpid()))
            self.run_here(folders[0])
            self.running(folders[0].name)
            self.run_here(folders[1])
            second = lambda: jobs.read_json(folders[1] / "job.json")
            self.until(lambda: "graphics card" in second()["reason"])
            go.write_text("")
            self.assertEqual(self.ended(folders[1].name)["state"], "done")
        self.assertEqual(Path(outs[1]).read_text(), "0")
        for folder in folders:          # it was this process, do not kill it
            (folder / "process.json").unlink()

    def test_a_running_job_is_paused_when_memory_runs_out_and_goes_on(self):
        ticks, done = self.work / "ticks", (self.work / "done").as_posix()
        free = [40.0]
        folder = jobs.create(python(TICK, ticks, done), [done])
        with mock.patch.object(turns, "memory",
                               side_effect=lambda: (free[0], free[0], 64.0)), \
                mock.patch.dict(os.environ, {"HOUDINI_COPILOT_KEEP_GB": "10"}), \
                mock.patch.object(jobs, "WATCH_POLL", 0.05):
            jobs.write_json(folder / "process.json", jobs.identity(os.getpid()))
            thread = self.run_here(folder)
            self.until(lambda: ticks.exists() and ticks.stat().st_size > 2)
            free[0] = 1.0
            job = lambda: jobs.read_json(folder / "job.json")
            self.until(lambda: job().get("paused"))
            self.assertIn("paused", job()["reason"])
            held = ticks.stat().st_size
            time.sleep(1.0)
            self.assertEqual(ticks.stat().st_size, held)
            free[0] = 40.0
            thread.join(30)
        self.assertEqual(job()["state"], "done")
        (folder / "process.json").unlink()


class Waiting(Case):
    def call(self, name, **arguments):
        context = mock.patch.object(job_tools, "_get_bridge",
                                    lambda ctx: HoudiniBridge(port=1))
        with context:
            content = asyncio.run(server.mcp.call_tool(name, arguments))
        return json.loads(content[0].text)

    def test_it_returns_on_a_new_file_and_again_at_the_end(self):
        first = (self.work / "f.1").as_posix()
        second = (self.work / "f.2").as_posix()
        go = self.work / "go"
        code = ("import sys, time, os\n"
                "open(sys.argv[1], 'w').write('1')\n"
                "while not os.path.exists(sys.argv[3]): time.sleep(0.05)\n"
                "open(sys.argv[2], 'w').write('2')\n")
        job_id = self.job(python(code, first, second, go), [first, second])
        with mock.patch.object(jobs, "QUIET", 0.1):
            report = self.call("wait_job", job=job_id, seconds=40)
            self.assertEqual(report["state"], "running")
            self.assertEqual(report["new_files"], [first])
            # Told once: now only the end wakes it, or the time.
            report = self.call("wait_job", job=job_id, seconds=1)
            self.assertNotIn("new_files", report)
            go.write_text("")
            report = self.call("wait_job", job=job_id, until_done=True, seconds=40)
        self.assertEqual(report["state"], "done")
        self.assertEqual(report["new_files"], [second])

    def test_it_never_blocks_past_its_own_limit(self):
        job_id = self.job(python(SLEEP))
        with mock.patch.object(job_tools, "MAX_WAIT", 1):
            began = time.monotonic()
            report = self.call("wait_job", job=job_id, seconds=10_000)
        self.assertLess(time.monotonic() - began, 8)
        self.assertIn(report["state"], ("waiting", "running"))
        self.assertLess(job_tools.MAX_WAIT, 180)

    def test_without_a_job_it_lists_them(self):
        job_id = self.job(python(WRITE, self.out))
        self.ended(job_id)
        listed = self.call("wait_job")
        self.assertEqual([(j["job"], j["state"]) for j in listed["jobs"]],
                         [(job_id, "done")])
        self.assertEqual(listed["calls"], [])


# ---------------------------------------------------------------- slow calls

class MemoryAndResume(Case):
    """A8: a job's memory is followed. A9: what was cut short is resumed."""

    def made(self, outputs, **change) -> Path:
        """A job folder as it looks while its work runs."""
        folder = jobs.create(python("pass"), outputs, cwd=str(self.work))
        job = jobs.read_json(folder / "job.json")
        job.update(state="running", before={}, started=time.time(), **change)
        jobs.write_json(folder / "job.json", job)
        return folder

    def test_the_memory_a_program_holds_is_read(self):
        child = subprocess.Popen(python(
            "import time; held = bytearray(300 * 1024 * 1024); print('up', flush=True); "
            "time.sleep(60)"), stdout=subprocess.PIPE)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        child.stdout.readline()
        held, seconds = procs.usage(procs.identity(child.pid))
        self.assertGreater(held, 0.25)
        self.assertLess(held, 5.0)
        self.assertGreaterEqual(seconds, 0.0)

    def test_the_peak_is_foreseen_only_while_it_grows(self):
        growing = [(1, 2.0), (2, 4.0), (3, 6.0), (4, 8.0)]
        self.assertAlmostEqual(jobs.expected_peak(growing, 10), 20.0)
        self.assertIsNone(jobs.expected_peak(growing[:3], 10))
        self.assertIsNone(jobs.expected_peak([(n, 5.0) for n in range(1, 9)], 100))

    def test_it_warns_early_when_the_memory_will_not_fit(self):
        folder = self.made([self.out])
        job = jobs.read_json(folder / "job.json")
        follower = jobs.Follower(folder, job)
        for done in range(1, 6):
            jobs.write_json(folder / "progress.json", {"done": done, "total": 100})
            follower.look(2.0 * done, done * 100.0, low=20.0, keep=10.0, now=time.time())
        self.assertIn("will be paused", job["warning"])
        self.assertEqual(job["peak_gb"], 10.0)

    def test_work_that_uses_no_processor_is_called_stuck(self):
        folder = self.made([self.out])
        job = jobs.read_json(folder / "job.json")
        follower = jobs.Follower(folder, job)
        follower.look(1.0, 50.0, None, 10.0, time.time())
        follower.look(1.0, 50.5, None, 10.0, time.time() + jobs.IDLE_AFTER + 5)
        self.assertIn("stuck", job["stuck"])
        follower.look(1.0, 80.0, None, 10.0, time.time() + jobs.IDLE_AFTER + 10)
        self.assertNotIn("stuck", job)

    def test_a_warning_ends_the_wait_once(self):
        job = {"job": "job-ab", "state": "running", "warning": "memory: too much",
               "outputs": [self.out], "before": {}, "peak_gb": 3.0, "memory_gb": 3.0}
        with mock.patch.object(jobs, "status", return_value=job), \
                mock.patch.object(jobs, "folder_of", return_value=self.work):
            report, ready, fresh = jobs.poll("job-ab", until_done=True)
            self.assertTrue(ready)
            self.assertEqual(report["warning"], "memory: too much")
            self.assertEqual(report["memory"], "3.0 GB now, 3.0 GB at most")
            jobs.mark_reported("job-ab", fresh)
            self.assertFalse(jobs.poll("job-ab", until_done=True)[1])

    def test_a_job_cut_short_does_not_count_empty_or_zeroed_files(self):
        outputs = [(self.work / f"f{n}.exr").as_posix() for n in (1, 2, 3)]
        folder = self.made(outputs)
        Path(outputs[0]).write_bytes(b"picture")
        Path(outputs[1]).write_bytes(bytes(20000))         # as after a hard stop
        os.utime(outputs[0], (time.time() - 60,) * 2)      # written well before
        jobs.settle(folder, jobs.read_json(folder / "job.json"), interrupted=True)
        job = jobs.read_json(folder / "job.json")
        self.assertEqual(job["state"], "failed")
        self.assertIn("2 of 3 outputs not written", job["reason"])
        self.assertEqual(jobs.left(job), outputs[1:])
        later = time.time() + 5
        os.utime(outputs[0], (later, later))    # the newest file may be half written
        self.assertEqual(jobs.left(job), outputs)

    def test_resume_writes_only_what_is_left(self):
        outputs = [(self.work / f"r{n}.exr").as_posix() for n in (1, 2, 3)]
        limit = self.work / "limit"
        limit.write_text("1")
        code = ("import sys; from pathlib import Path; "
                "[Path(p).write_text('x') for p in sys.argv[2:2 + int(Path(sys.argv[1]).read_text())]]")
        first = self.job(python(code, limit, *outputs), outputs)
        self.assertEqual(self.ended(first)["state"], "failed")
        limit.write_text("3")
        folder = jobs.resume(first)
        again = jobs.read_json(folder / "job.json")
        self.assertEqual(again["outputs"], outputs[1:])
        self.assertIn(f"(rest of {first})", again["label"])
        jobs.launch(folder)
        self.assertEqual(self.ended(folder.name)["state"], "done")
        with self.assertRaisesRegex(ValueError, "nothing to resume"):
            jobs.resume(folder.name)

    def test_a_resumed_node_job_gets_only_the_missing_frames(self):
        scene = self.work / "scene.hip"
        scene.write_text("scene")
        outputs = [(self.work / f"n{n}.exr").as_posix() for n in range(1, 6)]
        folder = self.made(outputs, node={"path": "/out/karma1", "frames": [1, 5, 1],
                                          "scene": scene.as_posix(), "hip": "a.hip",
                                          "save_to": ""})
        Path(outputs[0]).write_text("x")
        Path(outputs[2]).write_text("x")
        job = jobs.read_json(folder / "job.json")
        jobs._end(folder, job, "stopped", "stopped with stop_job")
        new = jobs.resume(folder.name)
        again = jobs.read_json(new / "job.json")
        self.assertEqual(again["node"]["only"], [2.0, 4.0, 5.0])
        self.assertEqual(again["command"][-1], str(new))
        self.assertEqual(jobnode.runs(again["node"]["only"], 1), [(2.0, 2.0), (4.0, 5.0)])

    def test_a_card_error_runs_the_render_again(self):
        code = ("import sys; from pathlib import Path; seen = Path(sys.argv[2]); "
                "print('' if seen.exists() else 'cudaErrorIllegalAddress'); "
                "seen.write_text('1'); Path(sys.argv[1]).write_text('picture')")
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_MAX_RENDERS": "99"}):
            job_id = self.job(python(code, self.out, self.work / "seen"), renders=True,
                              wants_card=False)
            job = self.ended(job_id)
        self.assertEqual((job["state"], job["card_error"]), ("done", ""))
        log = (jobs.folder_of(job_id) / "log.txt").read_text()
        self.assertIn("running the render again", log)

    def test_jobs_cut_short_by_a_restart_are_named_until_taken_up(self):
        folder = jobs.create(python("pass"), [self.out], label="/obj/cache1")
        jobs.write_json(folder / "process.json", {"pid": 999999, "start": "1"})
        line = jobs.cut_short()
        self.assertEqual(len(line), 1, line)
        self.assertIn("/obj/cache1 (1 of 1 files not written)", line[0])
        newer = jobs.resume(folder.name)
        self.assertEqual(jobs.cut_short(), [])
        jobs.never_started(newer, "test")


class Reply(unittest.TestCase):
    def test_a_value_json_cannot_hold_does_not_lose_the_reply(self):
        # A Karma node's tone curve is a ramp: looking at the node crashed.
        class Ramp:
            def __str__(self):
                return "ramp"
        handlers = {"test.ramp": lambda: {"node": "/out/karma", "curve": Ramp()}}
        with mock.patch.dict(dispatcher._handler_registry, handlers):
            reply = json.loads(json.dumps(dispatcher.dispatch("test.ramp", {}, "")))
        self.assertEqual(reply["data"], {"node": "/out/karma", "curve": "ramp"})


class SlowHoudini(BaseHTTPRequestHandler):
    """copilot.execute through the real dispatcher, after a delay."""
    delay = 1.5

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        _function, _args, kwargs = json.loads(form["json"][0])
        reply = fake_houdini.locked(self) or dispatcher.dispatch(
            kwargs["command"], kwargs["params"], kwargs["request_id"])
        body = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass                     # the client has gone

    def log_message(self, *_args):
        pass


class SlowCalls(Case):
    def setUp(self):
        super().setUp()
        self.ran = []
        self.release = threading.Event()

        def cook(**params):
            self.ran.append(params)
            self.release.wait(20)
            if params.get("bad"):
                raise ValueError("the cook broke")
            return {"points": 8}

        patches = [mock.patch.dict(dispatcher._handler_registry, {"test.cook": cook}),
                   mock.patch.object(dispatcher, "HAS_HDEFEREVAL", False),
                   mock.patch.object(calls, "SLOW", 0.2)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), SlowHoudini)
        self.port = self.http.server_address[1]
        fake_houdini.has_key(self.port)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(self.release.set)

    def wait_tool(self, bridge, call_id, seconds=20):
        return job_tools._wait_call(bridge, call_id, time.monotonic() + seconds)

    def test_a_slow_call_is_not_a_failure_and_is_collected_later(self):
        async def story():
            bridge = HoudiniBridge(port=self.port, timeout=0.5)
            with self.assertRaises(StillRunning) as caught:
                await bridge.execute("test.cook", {"n": 1})
            call_id = caught.exception.answer["job"]
            self.assertIn("do not run it again", caught.exception.answer["note"])
            # The same call again is not sent.
            with self.assertRaises(StillRunning) as again:
                await bridge.execute("test.cook", {"n": 1})
            self.assertEqual(again.exception.answer["job"], call_id)
            self.assertEqual(len(self.ran), 1)
            report = await self.wait_tool(bridge, call_id, seconds=0)
            self.assertEqual(report["state"], "running")
            self.release.set()
            self.assertEqual(await self.wait_tool(bridge, call_id), {"points": 8})
            self.assertEqual(len(self.ran), 1)
            with self.assertRaisesRegex(ValueError, "already collected"):
                await self.wait_tool(bridge, call_id)
            await bridge.close()

        asyncio.run(story())

    def test_the_result_survives_the_tool_server(self):
        async def first_turn():
            bridge = HoudiniBridge(port=self.port, timeout=0.5)
            with self.assertRaises(StillRunning) as caught:
                await bridge.execute("test.cook", {"n": 2})
            for task in list(bridge._late):     # the turn ends: nobody listens
                task.cancel()
            await bridge.close()
            return caught.exception.answer["job"]

        call_id = asyncio.run(first_turn())
        self.release.set()
        self.until(lambda: calls.load(call_id)["state"] == "done")

        async def second_turn():
            bridge = HoudiniBridge(port=self.port, timeout=5)
            # The model asks for the same thing again instead of waiting.
            answer = await bridge.execute("test.cook", {"n": 2})
            self.assertEqual(answer["points"], 8)
            self.assertIn("not run again", answer["note"])
            self.assertEqual(len(self.ran), 1)
            # Collected: asking once more runs it.
            self.assertEqual(await bridge.execute("test.cook", {"n": 2}), {"points": 8})
            self.assertEqual(len(self.ran), 2)
            await bridge.close()

        asyncio.run(second_turn())

    def test_an_error_after_the_wait_is_still_an_error(self):
        async def story():
            bridge = HoudiniBridge(port=self.port, timeout=0.5)
            with self.assertRaises(StillRunning) as caught:
                await bridge.execute("test.cook", {"bad": True})
            self.release.set()
            with self.assertRaisesRegex(HoudiniCommandError, "the cook broke"):
                await self.wait_tool(bridge, caught.exception.answer["job"])
            await bridge.close()

        asyncio.run(story())

    def test_a_quick_call_leaves_nothing_behind(self):
        self.release.set()

        async def story():
            bridge = HoudiniBridge(port=self.port, timeout=5)
            self.assertEqual(await bridge.execute("test.cook"), {"points": 8})
            await bridge.close()

        asyncio.run(story())
        self.assertEqual(list(calls.home().glob("call-*")), [])

    def test_the_model_reads_it_as_a_result(self):
        from houdini_copilot_mcp.tools import scene

        async def story():
            bridge = HoudiniBridge(port=self.port, timeout=0.5)
            with mock.patch.object(scene, "_get_bridge", lambda ctx: bridge), \
                    mock.patch.dict(dispatcher._handler_registry, {
                        "scene.get_scene_info":
                            dispatcher._handler_registry["test.cook"]}):
                content = await server.mcp.call_tool("get_scene_info", {})
            self.release.set()
            await bridge.close()
            return json.loads(content[0].text)

        answer = asyncio.run(story())
        self.assertEqual(answer["state"], "running")
        self.assertTrue(answer["job"].startswith(f"call-{self.port}-"))

    def test_a_houdini_that_closed_is_told_apart(self):
        calls.hand_over("call-1-abc", "test.cook", {})
        record = jobs.read_json(calls.home() / "call-1-abc.json")
        record["houdini"] = {"pid": os.getpid(), "start": "1"}
        jobs.write_json(calls.home() / "call-1-abc.json", record)
        self.assertEqual(calls.load("call-1-abc")["state"], "lost")
        self.assertIsNone(calls.find(1, "test.cook", {}))
        with self.assertRaisesRegex(ValueError, "Houdini closed"):
            asyncio.run(self.wait_tool(HoudiniBridge(port=1), "call-1-abc"))


class Guard(unittest.TestCase):
    def test_a_program_is_code_the_user_may_be_asked_about(self):
        self.assertEqual(
            guard.scripts_in("jobs.start", {"command": ["cmd", "/c", "del x"]}),
            [("run this program", "cmd /c del x")])
        self.assertEqual(guard.scripts_in("jobs.start", {"node": "/out/karma1"}), [])


if __name__ == "__main__":
    unittest.main()
