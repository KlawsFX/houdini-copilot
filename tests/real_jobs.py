"""Jobs against a real Houdini without a window.

    env -u HOME .venv/Scripts/python.exe tests/real_jobs.py -v

Starts one hython with the bridge (a Houdini licence is used while it runs),
and renders, caches and stops real jobs. A machine with a graphics card also
proves that a Solaris Karma node set to XPU renders with XPU. Not part of
`unittest discover`.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

HOME = tempfile.mkdtemp(prefix="hcj_home_")
os.environ["HOUDINI_COPILOT_HOME"] = HOME       # before anything reads it
TEMP = Path(tempfile.mkdtemp(prefix="hcj_real_")).as_posix()

import headless  # noqa: E402
from houdini_copilot import jobs, turns  # noqa: E402

houdini: headless.Houdini | None = None

BUILD = f"""
geo = hou.node('/obj').createNode('geo', 'geo1')
box = geo.createNode('box')
cache = geo.createNode('filecache::2.0', 'cache1'); cache.setInput(0, box)
cache.parm('basedir').set('{TEMP}/geo'); cache.parm('basename').set('box')
stage = hou.node('/stage')
ball = stage.createNode('sopimport', 'ball'); ball.parm('soppath').set(box.path())
cam = stage.createNode('camera', 'cam'); cam.setInput(0, ball); cam.parmTuple('t').set((0, 0, 5))
sun = stage.createNode('distantlight::2.0', 'sun'); sun.setInput(0, cam)
karma = stage.createNode('karma', 'karma1'); karma.setInput(0, sun)
karma.parm('camera').set('/cameras/cam')
karma.parm('picture').set('{TEMP}/render/ball.$F4.exr')
karma.parm('resolutionx').set(320); karma.parm('resolutiony').set(180)
karma.parm('engine').set('xpu')
"""


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()
    houdini.value(BUILD)


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)
    for job in jobs.recent(50):
        if job["state"] not in jobs.FINISHED:
            jobs.stop(job["job"])
    shutil.rmtree(TEMP, ignore_errors=True)
    shutil.rmtree(HOME, ignore_errors=True)


def start(**params) -> str:
    reply = houdini.execute("jobs.start", params)
    if reply.get("status") != "success":
        raise AssertionError(reply)
    return reply["data"]["job"]


def ended(job: str, seconds: float = 300) -> dict:
    end = time.time() + seconds
    while time.time() < end:
        report, ready, _ = jobs.poll(job, True)
        if ready:
            return report
        time.sleep(1)
    raise AssertionError(f"{job} did not end: {jobs.status(job)}")


class RealJobs(unittest.TestCase):
    def test_a_solaris_karma_node_set_to_xpu_renders_with_xpu(self):
        report = ended(start(node="/stage/karma1", frames=[1, 2]))
        self.assertEqual(report["state"], "done", report)
        self.assertEqual(report["outputs"], "2 of 2 written")
        if turns.cards():
            self.assertEqual(report.get("engine"), "xpu", report)

    def test_a_file_cache(self):
        report = ended(start(node="/obj/geo1/cache1", frames=[1, 2]))
        self.assertEqual(report["state"], "done", report)
        self.assertEqual(report["frames"], "2 of 2")

    def test_a_stopped_render_is_resumed_and_tells_its_memory(self):
        wanted = [Path(TEMP, "render", f"ball.{n:04d}.exr") for n in range(20, 30)]
        first = start(node="/stage/karma1", frames=[20, 29])
        end = time.time() + 180
        while not any(path.is_file() for path in wanted):
            self.assertLess(time.time(), end, "no frame came")
            time.sleep(0.2)
        self.assertEqual(jobs.stop(first)["state"], "stopped")
        made = {path: path.stat().st_mtime_ns for path in wanted if path.is_file()}
        self.assertLess(len(made), len(wanted))
        report = ended(start(resume=first))
        self.assertEqual(report["state"], "done", report)
        self.assertTrue(all(path.is_file() for path in wanted))
        self.assertEqual({p: p.stat().st_mtime_ns for p in made}, made)     # kept
        self.assertIn("GB at most", report.get("memory", ""), report)
        self.assertIn("C", report.get("layers", []), report)

    def test_stop_ends_the_renderer(self):
        houdini.value("k = hou.node('/stage/karma1')\n"
                      "k.parm('resolutionx').set(1920); k.parm('resolutiony').set(1080)\n"
                      "k.parm('pathtracedsamples').set(2048)")
        self.addCleanup(houdini.value,
                        "k = hou.node('/stage/karma1')\n"
                        "k.parm('resolutionx').set(320); k.parm('resolutiony').set(180)\n"
                        "k.parm('pathtracedsamples').set(128)")
        before = turns.husks()
        job = start(node="/stage/karma1", frames=[10, 60])
        end = time.time() + 120
        while not turns.husks() - before:
            self.assertLess(time.time(), end, "no husk came up")
            time.sleep(1)
        self.assertEqual(jobs.stop(job)["state"], "stopped")
        end = time.time() + 30
        while turns.husks() - before:
            self.assertLess(time.time(), end, "the renderer is still running")
            time.sleep(0.5)


if __name__ == "__main__":
    unittest.main()
