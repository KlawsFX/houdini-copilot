"""Overnight queue against a real Houdini without a window.

    env -u HOME .venv/Scripts/python.exe tests/real_batchqueue.py -v

Starts one hython with the bridge (a Houdini licence is used while it runs),
builds a Geometry ROP and a SOP File Cache in a temp folder, and checks that
`candidates()` finds them without cooking, that `run_frame` writes real files
and that a bad output path raises. Not part of `unittest discover`.

Note: the bridge reports success even when the code raised, so everything goes
through `value()`, which checks the `executed` flag.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None
TEMP = Path(tempfile.mkdtemp(prefix="hcq_real_")).as_posix()
HOME = tempfile.mkdtemp(prefix="hcq_home_")


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    # Reports and chats of this run go to a temp folder, not the user's own.
    os.environ["HOUDINI_COPILOT_HOME"] = HOME
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)
    shutil.rmtree(TEMP, ignore_errors=True)
    shutil.rmtree(HOME, ignore_errors=True)


def value(code: str, expression: str = "1"):
    return houdini.value(code, expression)


BUILD = f"""
from houdini_copilot import batchqueue
geo = hou.node('/obj').createNode('geo', 'src')
box = geo.createNode('box')
rop = hou.node('/out').createNode('geometry', 'cacherop')
rop.parm('soppath').set(box.path())
rop.parm('trange').set(1)
rop.parm('f2').deleteAllKeyframes()   # $FEND by default
rop.parm('f1').set(1); rop.parm('f2').set(5); rop.parm('f3').set(2)
rop.parm('sopoutput').set('{TEMP}/rop/box.$F4.bgeo.sc')
fc = geo.createNode('filecache::2.0', 'cachesop')
fc.setInput(0, box)
fc.parm('filemethod').set(1)
fc.parm('file').set('{TEMP}/sop/box.$F4.bgeo.sc')
fc.parm('trange').set(1)
fc.parm('f2').deleteAllKeyframes()
fc.parm('f1').set(1); fc.parm('f2').set(8); fc.parm('f3').set(1)
"""


class RealBatchQueue(unittest.TestCase):
    def setUp(self):
        value("from houdini_copilot import guard\n"
              "with guard.trusted():\n"
              "    hou.hipFile.clear(suppress_save_prompt=True)")
        shutil.rmtree(TEMP, ignore_errors=True)
        Path(TEMP).mkdir(parents=True, exist_ok=True)

    def test_candidates_find_both_without_cooking(self):
        counts = json.loads(value(
            BUILD + "import json\n"
            "def counts():\n"
            "    return [n.cookCount() for n in (box, rop, fc)]\n"
            "before = counts()\n"
            "found = batchqueue.candidates()\n"
            "after = counts()\n"
            "result = json.dumps({'before': before, 'after': after, 'found': found})",
            "result"))
        self.assertEqual(counts["before"], counts["after"], "candidates() cooked something")
        found = {c["path"]: c for c in counts["found"]}
        rop = found["/out/cacherop"]
        self.assertEqual(rop["frames"], [1, 5, 2])
        self.assertEqual(rop["output"], f"{TEMP}/rop/box.$F4.bgeo.sc")
        self.assertEqual(rop["type"], "geometry")
        cache = found["/obj/src/cachesop"]
        self.assertEqual(cache["frames"], [1, 8, 1])
        self.assertEqual(cache["output"], f"{TEMP}/sop/box.$F4.bgeo.sc")
        self.assertEqual(cache["type"], "filecache::2.0")
        # the SOP File Cache's inner ROP and nodes without an output are not listed
        self.assertNotIn("/obj/src/cachesop/render", found)
        self.assertNotIn("/obj/src/box1", found)

    def test_run_three_frames_of_each(self):
        value(BUILD)
        out = value(
            "from houdini_copilot import batchqueue\n"
            "job = batchqueue.Job('/out/cacherop', 1, 5, 2)\n"
            "for f in (1, 3, 5):\n"
            "    batchqueue.run_frame(job, f)\n"
            "job = batchqueue.Job('/obj/src/cachesop', 1, 8, 1)\n"
            "for f in (1, 2, 3):\n"
            "    batchqueue.run_frame(job, f)\n"
            "out = job.output", "out")
        self.assertEqual(sorted(p.name for p in Path(TEMP, "rop").iterdir()),
                         ["box.0001.bgeo.sc", "box.0003.bgeo.sc", "box.0005.bgeo.sc"])
        self.assertEqual(sorted(p.name for p in Path(TEMP, "sop").iterdir()),
                         ["box.0001.bgeo.sc", "box.0002.bgeo.sc", "box.0003.bgeo.sc"])
        for path in Path(TEMP).rglob("*.bgeo.sc"):
            self.assertGreater(path.stat().st_size, 0)
        self.assertTrue(out.endswith("box.0003.bgeo.sc"), out)

    def test_runner_engine_runs_a_whole_queue_and_writes_a_report(self):
        value(BUILD)
        report = value(
            "from houdini_copilot import batchqueue\n"
            "jobs = [batchqueue.Job('/out/cacherop', 1, 5, 2),\n"
            "        batchqueue.Job('/obj/src/cachesop', 1, 4, 1),\n"
            "        batchqueue.Job('/out/nothere', 1, 2)]\n"
            "engine = batchqueue.QueueEngine(jobs)\n"
            "while engine.step():\n"
            "    pass\n"
            "path = batchqueue.write_report(jobs, engine.started, engine.ended, engine.reason)\n"
            "text = path.read_text(encoding='utf-8')",
            "text")
        self.assertIn("| /out/cacherop | 3 of 3 |", report)
        self.assertIn("| /obj/src/cachesop | 4 of 4 |", report)
        self.assertIn("| /out/nothere | 0 of 2 |", report)
        self.assertIn("no longer exists", report)
        self.assertEqual(len(list(Path(TEMP, "sop").iterdir())), 4)

    def test_a_bad_output_path_raises(self):
        value(BUILD)
        message = value(
            "from houdini_copilot import batchqueue\n"
            "rop = hou.node('/out/cacherop')\n"
            "rop.parm('sopoutput').set('//no-such-host-hcq/share/x.$F4.bgeo.sc')\n"
            "rop.parm('mkpath').set(0)\n"
            "job =batchqueue.Job('/out/cacherop', 1, 1)\n"
            "try:\n"
            "    batchqueue.run_frame(job, 1)\n"
            "    message = 'DID NOT RAISE'\n"
            "except Exception as exc:\n"
            "    message = type(exc).__name__ + ': ' + str(exc)",
            "message")
        self.assertNotIn("DID NOT RAISE", message)
        self.assertIn("RuntimeError", message)
        self.assertIn("Failed to save", message)

    def test_a_missing_node_raises(self):
        message = value(
            "from houdini_copilot import batchqueue\n"
            "try:\n"
            "    batchqueue.run_frame(batchqueue.Job('/out/ghost', 1, 1), 1)\n"
            "    message = 'DID NOT RAISE'\n"
            "except RuntimeError as exc:\n"
            "    message = str(exc)",
            "message")
        self.assertIn("no longer exists", message)

    def test_karma_and_usdrender_are_found_with_their_outputs(self):
        found = json.loads(value(
            "import json\n"
            "from houdini_copilot import batchqueue\n"
            "stage = hou.node('/stage')\n"
            "k = stage.createNode('karma', 'kk')\n"
            "k.parm('picture').set('E:/render/k.$F4.exr')\n"
            "u = hou.node('/out').createNode('usdrender', 'ur')\n"
            "u.parm('outputimage').set('E:/render/u.$F4.exr')\n"
            "r = stage.createNode('usd_rop', 'ur2')\n"
            "r.parm('lopoutput').set('E:/usd/x.usd')\n"
            "found = json.dumps({c['path']: c for c in batchqueue.candidates()})",
            "found"))
        self.assertEqual(found["/stage/kk"]["output"], "E:/render/k.$F4.exr")
        self.assertEqual(found["/out/ur"]["output"], "E:/render/u.$F4.exr")
        self.assertEqual(found["/stage/ur2"]["output"], "E:/usd/x.usd")

    def test_a_karma_frame_report(self):
        """Informational: does a tiny Karma frame render headless? Never fails
        the run; prints the honest answer."""
        outcome = value(
            "import tempfile, glob\n"
            "from houdini_copilot import batchqueue\n"
            "stage = hou.node('/stage')\n"
            "sph = stage.createNode('sphere')\n"
            "cam = stage.createNode('camera')\n"
            "cam.parm('tz').set(6)\n"
            "m = stage.createNode('merge')\n"
            "m.setInput(0, sph); m.setInput(1, cam)\n"
            "k = stage.createNode('karma', 'kk')\n"
            "k.setInput(0, m)\n"
            "k.parm('camera').set('/cameras/camera1')\n"
            "k.parm('resolutionx').set(64); k.parm('resolutiony').set(64)\n"
            f"k.parm('picture').set('{TEMP}/karma/k.$F4.exr')\n"
            "try:\n"
            "    batchqueue.run_frame(batchqueue.Job(k.path(), 1, 1), 1)\n"
            "    outcome = 'rendered ' + str(len(glob.glob(r'" + TEMP + "/karma/*.exr'))) + ' file(s)'\n"
            "except Exception as exc:\n"
            "    outcome = 'raised: ' + str(exc)[:300]",
            "outcome")
        print(f"\n[karma frame, headless] {outcome}")


if __name__ == "__main__":
    unittest.main()
