"""capture_screenshot in a real Houdini without a window: several captures in a
row work, show the scene, and leave it exactly as it was. Not part of
`unittest discover` (it uses a Houdini licence; each capture starts a short
child hython).

    .venv/Scripts/python.exe tests/real_capture.py -v
"""

from __future__ import annotations

import base64
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None

STATE = """
def _state():
    nodes = sorted(n.path() for n in hou.node('/').allSubChildren(recurse_in_locked_nodes=False))
    return [hou.hipFile.name(), hou.hipFile.hasUnsavedChanges(), nodes,
            hash(hou.node('/obj').asCode(recurse=True)), hash(hou.node('/stage').asCode(recurse=True))]
"""

# How varied the picture is: a flat colour has one value per channel.
PIXELS = """
from PIL import Image, ImageStat
with Image.open({path!r}) as _im:
    _im = _im.convert('RGB')
    _stat = ImageStat.Stat(_im)
    _pixels = [_im.size, [round(v, 1) for v in _stat.stddev], len(set(_im.getdata()))]
"""


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


class HeadlessCapture(unittest.TestCase):
    def capture(self, path: str, look: bool) -> dict:
        started = time.time()
        reply = houdini.execute("viewport.capture_screenshot",
                                {"output_path": path, "look": look}, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        data = reply["data"]
        self.assertLess(time.time() - started, 60, "a capture took too long")
        self.assertTrue(data["file_exists"])
        self.assertTrue(data["image_base64"], "no image for the model")
        self.assertGreater(len(base64.b64decode(data["image_base64"])), 2000)
        size, spread, colours = houdini.value(PIXELS.format(path=data["output_path"]), "_pixels")
        self.assertEqual(size, [960, 540])
        self.assertTrue(all(s > 8 for s in spread), f"nearly flat image: {spread}")
        self.assertGreater(colours, 200)
        return data

    def test_captures_in_a_row_leave_the_scene_alone(self):
        houdini.value(
            "from houdini_copilot import guard\n"
            "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n"
            "geo = hou.node('/obj').createNode('geo', 'toy')\n"
            "toy = geo.createNode('testgeometry_rubbertoy')\n"
            "dark = geo.createNode('color'); dark.setInput(0, toy)\n"
            "dark.parmTuple('color').set((0.05, 0.05, 0.06)); dark.setDisplayFlag(True)\n"
            "ground = hou.node('/obj').createNode('geo', 'ground').createNode('grid')\n"
            "ground.parmTuple('size').set((6, 6))\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            for index in range(5):
                path = (Path(folder) / f"shot{index}.png").as_posix()
                data = self.capture(path, look=index % 2 == 1)
                self.assertIn("note", data)
                if index % 2:
                    self.assertIn("ambient occlusion", data["look"])
                # The image lands where the handler was told, or in Copilot's
                # captures folder when the guard pins it there; the scratch
                # files go next to it and must be gone.
                written = Path(data["output_path"]).parent
                leftovers = [p.name for p in written.iterdir()
                             if p.name.startswith("copilot_capture_")]
                self.assertEqual(leftovers, [], "temp files were left behind")
        self.assertEqual(houdini.value(STATE, "_state()"), before)
        self.assertEqual(houdini.value("pass", "len(hou.node('/out').children())"), 0)

    def test_a_stage_is_captured_when_obj_shows_nothing(self):
        houdini.value(
            "from houdini_copilot import guard\n"
            "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n"
            "stage = hou.node('/stage')\n"
            "ball = stage.createNode('sphere'); ball.parm('primpath').set('/world/ball')\n"
            "floor = stage.createNode('cube'); floor.parm('primpath').set('/world/floor')\n"
            "floor.parmTuple('s').set((4, 0.1, 4)); floor.parmTuple('t').set((0, -1.05, 0))\n"
            "both = stage.createNode('merge'); both.setInput(0, ball); both.setInput(1, floor)\n"
            "both.setDisplayFlag(True)\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            self.capture((Path(folder) / "stage.jpg").as_posix(), look=False)
        self.assertEqual(houdini.value(STATE, "_state()"), before)

    def test_nothing_displayed_is_a_clear_error(self):
        houdini.value("from houdini_copilot import guard\n"
                      "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n")
        with tempfile.TemporaryDirectory() as folder:
            reply = houdini.execute("viewport.capture_screenshot",
                                    {"output_path": f"{folder}/empty.png"}, timeout=60)
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("Nothing is displayed", str(reply))


if __name__ == "__main__":
    unittest.main()
