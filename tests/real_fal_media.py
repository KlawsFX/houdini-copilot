"""generate_image and generate_video against a real, windowless Houdini and a
fake fal.ai (no key, no network): the shot is captured through the named
camera for real (the child hython OpenGL capture), the clip's layout is
flipbooked and encoded to a real mp4 with Houdini's own ffmpeg, the viewport
camera choice and the scene are left as they were, and a generated still can
be measured with check_reference. Needs hython.

    .venv/Scripts/python.exe tests/real_fal_media.py
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "tests"))

import fake_fal  # noqa: E402
import headless  # noqa: E402

houdini: headless.Houdini | None = None
server: fake_fal.Server | None = None

SCENE = """
from houdini_copilot import guard
from houdini_copilot_bridge import headless_capture
headless_capture.chosen_camera = ''
with guard.trusted():
    hou.hipFile.clear(suppress_save_prompt=True)
obj = hou.node('/obj')
geo = obj.createNode('geo', 'subject'); geo.createNode('box').parmTuple('size').set((2, 2, 2))
floor = obj.createNode('geo', 'floor'); floor.createNode('grid').parmTuple('size').set((20, 20))
cam = obj.createNode('cam', 'cam1')
cam.parmTuple('t').set((0, 2, 8)); cam.parm('rx').set(-8)
cam.parm('tx').setExpression('fit01(($F-1)/119.0, -3, 3)')
hou.playbar.setPlaybackRange(1, 120)
hou.setFrame(40)
"""

POINT = """
import importlib
from houdini_copilot_bridge import fal_client
fh = importlib.import_module('houdini_copilot_bridge.handlers.fal_handlers')
fh.client_factory = lambda: fal_client.Fal('test-key', queue={base!r}, rest={base!r})
"""

STATE = """
nodes = sorted(n.path() for n in hou.node('/').allSubChildren(recurse_in_locked_nodes=False))
state = [nodes, [[n.parm(a).evalAtFrame(1) for a in ('tx', 'ty', 'tz')] for n in hou.node('/obj').children() if n.type().name() == 'cam']]
"""


def setUpModule():
    global houdini, server
    server = fake_fal.Server(slow=0)
    houdini = headless.Houdini().__enter__()
    houdini.value(SCENE)
    houdini.value(POINT.format(base=server.base))


def tearDownModule():
    houdini.__exit__(None, None, None)
    server.stop()


def submitted():
    return [json.loads(body) for method, path, _h, body in server.calls
            if method == "POST" and "storage" not in path]


class RealFal(unittest.TestCase):
    def setUp(self):
        server.calls.clear()

    def test_a_still_through_the_camera_keeps_the_scene_and_the_viewport(self):
        before = houdini.value(STATE, "state")
        reply = houdini.execute("fal.generate_image", {
            "prompt": "foggy morning", "from_camera": "/obj/cam1"}, timeout=200)["data"]
        self.assertEqual(reply["status"], "done", reply)
        layout, saved = Path(reply["layout_path"]), Path(reply["path"])
        self.assertTrue(layout.is_file() and saved.is_file())
        self.assertEqual(saved.parent.name, "houdini_copilot_generated")   # hip unsaved: temp
        self.assertGreater(layout.stat().st_size, 2000)
        sent = submitted()[0]
        self.assertEqual(server.calls[0][1], "/fal-ai/nano-banana/edit")
        self.assertEqual(sent["aspect_ratio"], "16:9")
        data = base64.b64decode(sent["image_urls"][0].split(",", 1)[1])
        self.assertEqual(data, layout.read_bytes())          # the capture is what was sent
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(houdini.value(STATE, "state"), before)      # nothing added
        self.assertEqual(houdini.value("from houdini_copilot_bridge import headless_capture as hc", "hc.chosen_camera"), "")

    def test_the_generated_still_is_a_reference_for_check_reference(self):
        reply = houdini.execute("fal.generate_image", {"prompt": "barn"}, timeout=60)["data"]
        report = houdini.execute("reference.check_reference",
                                 {"reference_path": reply["path"]})["data"]
        self.assertTrue(report.get("success", True), report)

    def test_video_prices_first_then_flipbooks_encodes_and_sends(self):
        before = houdini.value(STATE, "state")
        ask = {"prompt": "slow push in", "camera": "/obj/cam1", "start": 1, "end": 120}
        priced = houdini.execute("fal.generate_video", ask)["data"]
        self.assertEqual(priced["status"], "needs_confirmation")
        self.assertAlmostEqual(priced["estimate_usd"], 0.25)
        self.assertEqual(server.calls, [])
        reply = houdini.execute("fal.generate_video", {**ask, "confirm": True},
                                timeout=300)["data"]
        self.assertEqual(reply["status"], "done", reply)
        layout = Path(reply["layout_path"])
        self.assertTrue(layout.is_file())
        probe = Path(houdini.value("1", "hou.text.expandString('$HFS')")) / "bin" / "hffprobe.exe"
        shown = subprocess.run([str(probe), "-v", "error", "-show_entries",
                                "format=duration:stream=codec_name,width,height",
                                "-of", "json", str(layout)],
                               capture_output=True, text=True).stdout
        info = json.loads(shown)
        self.assertEqual(info["streams"][0]["codec_name"], "h264")
        self.assertAlmostEqual(float(info["format"]["duration"]), 5.0, delta=0.5)
        sent = submitted()[0]
        self.assertEqual(sent["duration"], 5)
        self.assertEqual(sent["resolution"], "480P")
        uploaded = [c for c in server.calls if c[0] == "PUT" and c[1].endswith(".mp4")]
        self.assertEqual(uploaded[0][3], layout.read_bytes())
        self.assertEqual(Path(reply["path"]).suffix, ".mp4")
        self.assertEqual(houdini.value(STATE, "state"), before)
        self.assertEqual(houdini.value("from houdini_copilot_bridge import headless_capture as hc", "hc.chosen_camera"), "")


if __name__ == "__main__":
    unittest.main()
