"""look_at's pictures and handler. They need numpy, Pillow and OpenImageIO, so
they are skipped outside hython:

    hython -m unittest tests.test_sheets
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

try:
    import numpy
    import OpenImageIO as oiio
    from PIL import Image

    from houdini_copilot_bridge import sheets
except ImportError:
    sheets = None

try:
    import hou
    from houdini_copilot_bridge.handlers import picture_check_handlers as handlers
except ImportError:
    handlers = None


def write(path: str, data, names=None, extra: dict | None = None) -> None:
    """A float EXR (or PNG) from h x w x channels; `extra` are more parts."""
    data = numpy.asarray(data, dtype=numpy.float32)
    parts = [("C", data, names or ["R", "G", "B", "A"][:data.shape[2]])]
    parts += [(k, numpy.asarray(v, dtype=numpy.float32), c)
              for k, (v, c) in (extra or {}).items()]
    kind = "half" if path.endswith(".exr") else "uint8"
    specs = []
    for title, values, channels in parts:
        spec = oiio.ImageSpec(values.shape[1], values.shape[0], values.shape[2], kind)
        spec.channelnames = tuple(channels)
        spec.attribute("oiio:subimagename", title)
        specs.append(spec)
    out = oiio.ImageOutput.create(path)
    out.open(path, specs) if len(specs) > 1 else out.open(path, specs[0])
    for number, (_title, values, _channels) in enumerate(parts):
        if number:
            out.open(path, specs[number], "AppendSubimage")
        out.write_image(values)
    out.close()


def flat(colour, height=40, width=60):
    return numpy.tile(numpy.asarray(colour, dtype=numpy.float32), (height, width, 1))


@unittest.skipIf(sheets is None, "needs numpy, Pillow and OpenImageIO")
class Sheets(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def path(self, name: str) -> str:
        return (self.work / name).as_posix()

    def test_an_exr_shows_as_the_screen_would_and_lists_its_layers(self):
        write(self.path("a.exr"), flat([0.5, 0.0, 4.0, 1.0]),
              extra={"albedo": (flat([0.2, 0.2, 0.2]), ["R", "G", "B"]),
                     "depth": (numpy.linspace(1, 9, 2400).reshape(40, 60, 1), ["Z"])})
        rgb, facts = sheets.view(self.path("a.exr"))
        self.assertEqual(rgb.shape, (40, 60, 3))
        self.assertEqual(tuple(rgb[0, 0]), (188, 0, 255))
        self.assertEqual(facts["layers"], ["C", "albedo", "depth"])
        self.assertEqual(facts["brightest"], 4.0)
        self.assertEqual(facts["over_white"], 1.0)
        rgb, facts = sheets.view(self.path("a.exr"), "depth")
        self.assertLess(rgb[0, 0, 0], rgb[-1, -1, 0])
        self.assertIn("black", facts["shown"])
        with self.assertRaisesRegex(ValueError, "it has C, albedo, depth"):
            sheets.view(self.path("a.exr"), "mist")

    def test_a_region_is_cut_at_full_size(self):
        picture = flat([0.0, 0.0, 0.0])
        picture[10:20, 30:40] = 1.0
        write(self.path("a.png"), picture)
        rgb, facts = sheets.view(self.path("a.png"), region=[30, 10, 40, 20])
        self.assertEqual(rgb.shape, (10, 10, 3))
        self.assertEqual(rgb.min(), 255)
        self.assertEqual(facts["size"], [60, 40])
        with self.assertRaisesRegex(ValueError, "outside"):
            sheets.view(self.path("a.png"), region=[100, 0, 120, 10])

    def test_the_difference_says_how_much_changed_and_where(self):
        first = numpy.zeros((100, 100, 3), dtype=numpy.uint8)
        second = first.copy()
        second[10:20, 40:60] = 50
        _image, facts = sheets.difference(first, second)
        self.assertEqual(facts["changed_pixels"], 0.02)
        self.assertEqual(facts["largest_change_of_255"], 50)
        self.assertEqual(facts["box"], [40, 10, 60, 20])
        self.assertNotIn("note", facts)
        faint = first.copy()
        faint[0, 0] = 2
        _image, facts = sheets.difference(first, faint)
        self.assertIn("will not see", facts["note"])

    def test_a_sheet_keeps_within_the_size_and_marks_what_is_missing(self):
        picture = numpy.full((1080, 1920, 3), 128, dtype=numpy.uint8)
        canvas = sheets.sheet([[("before", picture), ("after", None)]])
        self.assertLessEqual(max(canvas.size), sheets.MAX_SIDE)
        self.assertGreater(canvas.width, canvas.height)
        lone = sheets.sheet([[("", picture[:100, :200])]])
        self.assertEqual(lone.size, (200, 100))

    def test_a_clip_is_an_mp4_and_replaces_nothing(self):
        hfs = os.environ.get("HFS")
        ffmpeg = Path(hfs or "", "bin", "hffmpeg.exe" if os.name == "nt" else "hffmpeg")
        if not hfs or not ffmpeg.is_file():
            self.skipTest("needs Houdini's hffmpeg (set HFS)")
        frames = [Image.new("RGB", (161, 91), (i * 40, 0, 0)) for i in range(5)]
        sheets.video(frames, self.path("c.mp4"), 24.0, str(ffmpeg))
        self.assertGreater((self.work / "c.mp4").stat().st_size, 500)
        with self.assertRaisesRegex(ValueError, "already exists"):
            sheets.video(frames, self.path("c.mp4"), 24.0, str(ffmpeg))
        with self.assertRaisesRegex(ValueError, "mp4"):
            sheets.video(frames, self.path("c.mov"), 24.0, str(ffmpeg))


@unittest.skipIf(sheets is None or handlers is None, "needs hython")
class LookAt(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        for number in range(1, 21):
            write((self.work / f"a.{number:04d}.exr").as_posix(),
                  flat([number / 20.0, 0.1, 0.1]))
        self.frames = (self.work / "a.####.exr").as_posix()

    def shown(self, result) -> Image.Image:
        return Image.open(io.BytesIO(base64.b64decode(result["image_base64"])))

    def test_frames_are_taken_from_disk_and_sampled(self):
        result = handlers._look(files=[self.frames])
        self.assertEqual(result["pictures"]["frames_total"], 20)
        self.assertEqual(len(result["pictures"]["frames_shown"]), 12)
        self.assertEqual(result["pictures"]["frames_shown"][0], 1)
        self.assertLessEqual(max(self.shown(result).size), sheets.MAX_SIDE)

    def test_two_pictures_and_their_difference(self):
        files = [(self.work / "a.0001.exr").as_posix(), (self.work / "a.0020.exr").as_posix()]
        result = handlers._look(files=files, diff=True)
        facts = result["pictures"]["difference"]
        self.assertEqual(facts["changed_pixels"], 1.0)
        with self.assertRaisesRegex(ValueError, "two files"):
            handlers._look(files=files[:1], diff=True)

    def test_a_clip_from_the_frames(self):
        target = (self.work / "a.mp4").as_posix()
        result = handlers._look(files=[self.frames], frames=[1, 8], clip=target)
        self.assertEqual(result["pictures"]["clip"], target)
        self.assertGreater(os.path.getsize(target), 500)


if __name__ == "__main__":
    unittest.main()
