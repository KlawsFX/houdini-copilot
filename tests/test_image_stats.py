"""The measured check of a reference picture: what a photo measures like and
how a capture differs from it. No Houdini: the handler reads and shrinks the
files, these read the rows.

    .venv/Scripts/python.exe -m unittest tests.test_image_stats -v
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tools" / "mcp"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import playbooks, policy  # noqa: E402
from houdini_copilot_bridge import image_stats  # noqa: E402

W, H = 30, 18


def flat(rgb, width=W, height=H):
    return [[rgb] * width for _ in range(height)]


def scaled(rows, factor):
    """The same picture with its linear light multiplied by factor, kept in
    sRGB."""
    def go(px):
        return tuple(image_stats.to_srgb(image_stats.to_linear(c) * factor) for c in px)
    return [[None if px is None else go(px) for px in row] for row in rows]


def sky_over_ground(top=(0.55, 0.7, 0.9), bottom=(0.25, 0.2, 0.12)):
    return [[top if y < H // 2 else bottom for _ in range(W)] for y in range(H)]


def noisy(seed=1):
    rng = random.Random(seed)
    return [[(rng.random(), rng.random() ** 2, rng.random() ** 3) for _ in range(W)]
            for _ in range(H)]


class OnePicture(unittest.TestCase):
    def test_a_mid_grey_in_srgb_sits_a_quarter_stop_over_18_percent(self):
        one = image_stats.measure(flat((0.5, 0.5, 0.5)))
        self.assertAlmostEqual(one["luminance"]["p50"], 0.214, places=3)
        self.assertAlmostEqual(one["key_stops"], math.log2(0.214 / 0.18), places=1)
        self.assertEqual(one["clipped"], {"black": 0.0, "white": 0.0})
        self.assertEqual(one["colour"]["saturation"], 0.0)
        self.assertAlmostEqual(one["colour"]["warmth_stops"], 0.0, places=2)

    def test_the_same_numbers_are_a_different_picture_in_linear(self):
        rows = flat((0.5, 0.5, 0.5))
        as_srgb = image_stats.measure(rows, linear=False)["luminance"]["p50"]
        as_linear = image_stats.measure(rows, linear=True)["luminance"]["p50"]
        self.assertAlmostEqual(as_linear, 0.5, places=3)
        self.assertGreater(as_linear, as_srgb * 2.0)

    def test_values_over_one_in_linear_are_kept_and_clip_as_white(self):
        one = image_stats.measure(flat((4.0, 4.0, 4.0)), linear=True)
        self.assertAlmostEqual(one["luminance"]["p50"], 4.0, places=2)
        self.assertEqual(one["clipped"]["white"], 1.0)
        self.assertIn("100% of pixels are clipped white", " | ".join(one["notes"]))

    def test_black_and_white_shares_and_contrast(self):
        rows = [[(0.0, 0.0, 0.0) if x < 6 else (1.0, 1.0, 1.0) if x > 23 else (0.5,) * 3
                 for x in range(W)] for _ in range(H)]
        one = image_stats.measure(rows)
        self.assertAlmostEqual(one["clipped"]["black"], 0.2, places=2)
        self.assertAlmostEqual(one["clipped"]["white"], 0.2, places=2)
        self.assertGreater(one["contrast_stops"], 9.0)      # p1 is floored at 0.001

    def test_a_flat_picture_says_how_narrow_it_is(self):
        said = " | ".join(image_stats.measure(flat((0.5, 0.5, 0.5)))["notes"])
        self.assertIn("spans only", said)

    def test_the_dominant_colours_carry_shares_that_add_up(self):
        rows = [[(0.9, 0.1, 0.1) if x < 20 else (0.1, 0.1, 0.9) for x in range(W)]
                for _ in range(H)]
        colours = image_stats.measure(rows)["colour"]["dominant"]
        self.assertEqual([c["share"] for c in colours], [0.667, 0.333])
        self.assertTrue(colours[0]["hex"].startswith("#e") or colours[0]["hex"].startswith("#d"))
        orange = image_stats.measure(flat((0.9, 0.5, 0.1)))["colour"]["hue"]
        self.assertTrue(20 <= orange <= 40, orange)

    def test_the_light_is_placed_by_thirds_and_a_big_step_is_named_not_called_a_horizon(self):
        one = image_stats.measure(sky_over_ground())
        layout = one["layout"]
        self.assertTrue(layout["brightest"].startswith("top"))
        self.assertGreater(layout["thirds"]["top"]["mean"], layout["thirds"]["bottom"]["mean"] * 2)
        self.assertEqual(layout["biggest_row_step"]["at"], 0.5)
        self.assertLess(layout["biggest_row_step"]["stops"], -1.0)
        self.assertNotIn("horizon", json.dumps(one))
        self.assertNotIn("biggest_row_step", image_stats.measure(flat((0.4, 0.4, 0.4)))["layout"])

    def test_transparent_pixels_are_left_out_and_said(self):
        rows = [[None if x < 15 else (0.5, 0.5, 0.5) for x in range(W)] for _ in range(H)]
        one = image_stats.measure(rows)
        self.assertEqual(one["covered"], 0.5)
        self.assertAlmostEqual(one["luminance"]["p50"], 0.214, places=3)
        self.assertIn("50% of the frame is covered", " | ".join(one["notes"]))
        self.assertEqual(image_stats.measure([[None] * 4] * 4)["covered"], 0.0)


class TwoPictures(unittest.TestCase):
    def test_a_darker_cooler_capture_is_found_so_in_numbers_and_notes(self):
        ref = sky_over_ground(top=(0.8, 0.65, 0.5), bottom=(0.5, 0.4, 0.3))
        dark = scaled(ref, 2 ** -1.4)
        cool = [[(r * 0.8, g, min(b * 1.3, 1.0)) for r, g, b in row] for row in dark]
        rep = image_stats.report(ref, False, cool, False)
        diff = rep["difference"]
        self.assertAlmostEqual(diff["median_stops"], -1.6, delta=0.35)
        self.assertLess(diff["warmth_stops"], -0.3)
        self.assertLess(diff["thirds_stops"]["top"], -1.0)
        said = " | ".join(rep["notes"])
        self.assertIn("differences are other minus reference", said)
        self.assertIn("stops darker than the reference", said)
        self.assertIn("cooler", said)

    def test_the_same_picture_twice_differs_by_nothing_and_says_so_without_a_verdict(self):
        rows = noisy()
        rep = image_stats.report(rows, False, rows, False)
        diff = rep["difference"]
        for key in ("median_stops", "mean_stops", "p99_stops", "contrast_stops",
                    "saturation", "warmth_stops"):
            self.assertEqual(diff[key], 0, key)
        self.assertEqual(rep["notes"], ["differences are other minus reference"])

    def test_a_brighter_hue_shifted_and_clipped_other_is_described(self):
        ref = flat((0.45, 0.4, 0.35))
        other = flat((1.0, 0.9, 0.2))
        said = " | ".join(image_stats.report(ref, False, other, False)["notes"])
        for words in ("stops brighter than the reference", "clipped white is 100% against 0%",
                      "mean saturation is", "warmer"):
            self.assertIn(words, said)

    def test_a_linear_exr_and_a_display_jpg_are_compared_in_one_scale(self):
        grey_linear = flat((0.18, 0.18, 0.18))
        grey_display = flat((image_stats.to_srgb(0.18),) * 3)
        diff = image_stats.report(grey_linear, True, grey_display, False)["difference"]
        self.assertAlmostEqual(diff["median_stops"], 0.0, places=1)

    def test_the_notes_state_and_never_decide(self):
        ref = sky_over_ground()
        other = scaled(flat((0.2, 0.2, 0.2)), 0.1)
        said = " | ".join(image_stats.report(ref, False, other, False)["notes"]).lower()
        for word in ("should", "must", "fix", "wrong", "bad", "good", "better", "raise", "lower"):
            self.assertNotIn(word, said)

    def test_one_picture_alone_has_no_difference(self):
        rep = image_stats.report(noisy(), False)
        self.assertNotIn("difference", rep)
        self.assertNotIn("other", rep)

    def test_the_reply_stays_small(self):
        rep = image_stats.report(noisy(1), False, noisy(2), True)
        rep["reference"].update(file="reference_photo_long_name.jpg", size="6000 x 4000",
                                colour_space="srgb (display-referred)", measured_on="160 x 107 px")
        rep["other"].update(file="capture_long_name_here.png", size="1920 x 1080",
                            colour_space="linear (given by you)", measured_on="160 x 90 px")
        rep["notes"].append("depth and subject masks are not measured")
        self.assertLess(len(json.dumps(rep, separators=(",", ":"))), 2500)


def attach_module():
    """attach.py with Qt stubbed: only its captions and file rules are read."""
    import types
    from unittest import mock
    if "houdini_copilot.attach" in sys.modules:
        return sys.modules["houdini_copilot.attach"]
    core, gui = types.SimpleNamespace(QObject=object, Signal=lambda *a: None), mock.MagicMock()
    stubs = {"PySide6": types.SimpleNamespace(QtCore=core, QtGui=gui),
             "PySide6.QtCore": core, "PySide6.QtGui": gui}
    with mock.patch.dict(sys.modules, stubs):    # gone again once attach is read
        from houdini_copilot import attach
    return attach


class FakeImage:
    def __init__(self, ok=True):
        self.ok = ok

    def width(self):
        return 4

    def height(self):
        return 3

    def save(self, path, fmt):
        if self.ok:
            Path(path).write_bytes(b"png")
        return self.ok


class Attached(unittest.TestCase):
    """An attached image carries its file path in its caption."""

    def setUp(self):
        from unittest import mock
        self.attach = attach_module()
        self.folder = Path(tempfile.mkdtemp())
        patch = mock.patch("houdini_copilot.guard.captures_dir", lambda: self.folder / "captures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_an_image_from_disk_names_its_full_path(self):
        from unittest import mock
        photo = self.folder / "photo.jpg"
        photo.write_bytes(b"x")
        item = self.attach.Attachment(photo, "image")
        with mock.patch.object(self.attach, "image_blocks",
                               lambda data, caption: ([{"type": "text", "text": caption}], "")):
            item._prepare_image()
        self.assertEqual(item.blocks[0]["text"],
                         f"Reference image: photo.jpg, file {photo.resolve().as_posix()}")

    def test_a_pasted_image_is_written_to_the_captures_folder_and_captioned_with_it(self):
        from unittest import mock
        with mock.patch.object(self.attach, "image_block", lambda image: {"type": "image"}):
            first = self.attach.from_image(FakeImage())
            second = self.attach.from_image(FakeImage())
        paths = []
        for item in (first, second):
            said = item.blocks[0]["text"]
            self.assertRegex(said, r"^Reference image: pasted image, file .*/captures/pasted_\d{6}_\d+\.png$")
            paths.append(said.split("file ", 1)[1])
        self.assertNotEqual(paths[0], paths[1])
        for path in paths:
            self.assertEqual(Path(path).read_bytes(), b"png")
            self.assertEqual(Path(path).parent, self.folder / "captures")

    def test_a_pasted_image_that_cannot_be_written_says_it_has_no_file(self):
        from unittest import mock
        with mock.patch.object(self.attach, "image_block", lambda image: {"type": "image"}):
            item = self.attach.from_image(FakeImage(ok=False))
        self.assertEqual(item.blocks[0]["text"], "Reference image: pasted image, no file path")

    def test_the_caption_stays_short_and_the_paths_are_ones_the_tool_reads(self):
        self.assertLess(len(self.attach.file_caption("a.png", "C:/x/a.png")), 80)
        source = (ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge"
                  / "handlers" / "reference_handlers.py").read_text(encoding="utf8")
        for kind in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"):
            self.assertIn(f'"{kind}"', source)
            self.assertIn(kind, self.attach.IMAGE)


class Offered(unittest.TestCase):
    def test_it_is_hidden_and_read_only_and_a_read_verb(self):
        self.assertIn("check_reference", policy.HIDDEN)
        self.assertIn("check_reference", policy.READ_ONLY)
        for mode in (policy.ASK, policy.TEACH, policy.BUILD):
            self.assertNotIn("mcp__houdini__check_reference", policy.allowed_tools(mode))
            self.assertIn("mcp__houdini__use_read_tool", policy.allowed_tools(mode))

    def test_the_lighting_playbook_announces_it_and_says_what_the_numbers_mean(self):
        books = {b["slug"]: b["body"] for b in playbooks.all_playbooks()}
        body = books["lighting"]
        self.assertIn("`check_reference` is not in your tool list", body)
        self.assertIn("use_read_tool", body)
        for words in ("`reference_path`", "`other_path`", "`median_stops`", "`warmth_stops`",
                      "`key_stops`", "neural_layertodepth_moge2", "file path in its caption"):
            self.assertIn(words, body)

    def test_the_bridge_command_ends_in_the_tool_name_and_more_tools_lists_it(self):
        from houdini_copilot_mcp import tools as _registered  # noqa: F401
        from houdini_copilot_mcp.tools import more
        source = (ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge"
                  / "handlers" / "reference_handlers.py").read_text(encoding="utf8")
        self.assertIn('register_handler("reference.check_reference"', source)
        tool = (ROOT / "tools" / "mcp" / "houdini_copilot_mcp" / "tools" / "realism.py"
                ).read_text(encoding="utf8")
        self.assertIn('bridge.execute("reference.check_reference"', tool)
        self.assertIn("check_reference [read]", asyncio.run(more.describe()))
        self.assertIn('"call_with":"use_read_tool"',
                      asyncio.run(more.describe(name="check_reference")))


if __name__ == "__main__":
    unittest.main()
