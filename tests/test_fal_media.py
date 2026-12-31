"""generate_image and generate_video against a fake fal.ai: the key goes only
to fal, a still is sent as the layout, the video asks first and spends only
when confirmed, files are saved, and the cost is recorded. No Houdini, no
network beyond a local stand-in.

    .venv/Scripts/python.exe -m unittest tests.test_fal_media -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

import fake_fal  # noqa: E402


class OperationFailed(Exception):
    pass


HOU = mock.MagicMock()
HOU.OperationFailed = OperationFailed
HOU.isUIAvailable.return_value = False
HOU.hipFile.isNewFile.return_value = True
HOU.playbar.playbackRange.return_value = (1, 120)
HOU.fps.return_value = 24.0
HOU.frame.return_value = 1.0
HOU.text.expandString.side_effect = lambda s: "C:/hfs"

# The fake is only there while the bridge is imported: left in sys.modules, it
# makes every module imported later believe it runs inside Houdini.
_real_hou = sys.modules.get("hou")
sys.modules["hou"] = HOU
try:
    from houdini_copilot_bridge import fal_client  # noqa: E402
    from houdini_copilot_bridge.handlers import fal_handlers  # noqa: E402
finally:
    if _real_hou is None:
        del sys.modules["hou"]
    else:
        sys.modules["hou"] = _real_hou


def png(path: str) -> str:
    with open(path, "wb") as handle:
        handle.write(fake_fal.png_bytes((960, 540)))
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.recorded = []
        self.server = fake_fal.Server()
        self.addCleanup(self.server.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key = fake_fal.KEY
        fal_handlers.client_factory = lambda: fal_client.Fal(
            self.key, queue=self.server.base, rest=self.server.base)
        self.addCleanup(setattr, fal_handlers, "client_factory", None)
        for patch in (mock.patch.object(fal_handlers, "_out_dir", lambda: self.tmp.name),
                      mock.patch.object(fal_handlers, "_encode", lambda path: {
                          "image_base64": "QQ==", "mime_type": "image/jpeg"}),
                      mock.patch.object(fal_handlers.time, "sleep", lambda s: None),
                      mock.patch.object(fal_client.time, "sleep", lambda s: None),
                      mock.patch.object(fal_handlers, "_record",
                                        lambda model, cost: self.recorded.append((model, cost)))):
            patch.start()
            self.addCleanup(patch.stop)


    def submitted(self):
        return [json.loads(body) for method, path, _h, body in self.server.calls
                if method == "POST" and "storage" not in path]


class ImageTests(Base):
    def setUp(self):
        self.recorded = []
        super().setUp()

    def test_text_only_makes_a_still_and_saves_it(self):
        reply = fal_handlers.generate_image("a red barn at dusk")
        self.assertEqual(reply["status"], "done")
        self.assertTrue(os.path.isfile(reply["path"]))
        self.assertTrue(reply["path"].endswith(".png"))
        self.assertIn("image_base64", reply)
        sent = self.submitted()[0]
        self.assertEqual(sent["aspect_ratio"], "16:9")
        self.assertNotIn("image_urls", sent)
        self.assertEqual(self.server.calls[0][1], "/fal-ai/nano-banana")
        self.assertEqual(reply["cost_usd_estimate"], 0.0398)

    def test_the_key_goes_to_fal_and_not_to_the_file_host(self):
        fal_handlers.generate_image("barn")
        for method, path, headers, _ in self.server.calls:
            if path.startswith("/files/"):
                self.assertNotIn("Authorization", headers)
            else:
                self.assertEqual(headers["Authorization"], "Key test-key")

    def test_from_camera_sends_the_capture_as_the_layout(self):
        def capture(path):
            png(path)
            return {"output_path": path}
        fake_view = types.SimpleNamespace(capture_screenshot=capture)
        with mock.patch.dict(sys.modules, {
                "houdini_copilot_bridge.handlers.viewport_handlers": fake_view}), \
             mock.patch("houdini_copilot_bridge.headless_capture._is_camera",
                        return_value=True), \
             mock.patch.object(fal_handlers.hou.hipFile, "isNewFile", return_value=True):
            import houdini_copilot_bridge.handlers as pkg
            with mock.patch.object(pkg, "viewport_handlers", fake_view, create=True):
                from houdini_copilot_bridge import headless_capture
                reply = fal_handlers.generate_image("moody fog", from_camera="/obj/cam1")
                self.assertEqual(headless_capture.chosen_camera, "")   # put back
        sent = self.submitted()[0]
        self.assertEqual(self.server.calls[0][1], "/fal-ai/nano-banana/edit")
        self.assertEqual(len(sent["image_urls"]), 1)
        self.assertTrue(sent["image_urls"][0].startswith("data:image/png;base64,"))
        self.assertEqual(sent["aspect_ratio"], "16:9")
        self.assertIn("keep its exact composition", sent["prompt"])
        self.assertTrue(reply["layout_path"].endswith(".png"))

    def test_2k_uses_pro_with_a_resolution(self):
        fal_handlers.generate_image("barn", resolution="2K")
        self.assertEqual(self.server.calls[0][1], "/fal-ai/nano-banana-pro")
        self.assertEqual(self.submitted()[0]["resolution"], "2K")

    def test_references_are_checked_and_sent(self):
        ref = png(os.path.join(self.tmp.name, "ref.png"))
        fal_handlers.generate_image("like this", reference_paths=[ref])
        self.assertEqual(len(self.submitted()[0]["image_urls"]), 1)
        with self.assertRaises(OperationFailed):
            fal_handlers.generate_image("x", reference_paths=["Z:/nope.png"])

    def test_a_slow_job_comes_back_pending_then_collects(self):
        self.server.slow = 99
        reply = fal_handlers.generate_image("barn", wait=0)
        self.assertEqual(reply["status"], "pending")
        self.assertEqual(self.recorded, [])            # nothing counted yet
        self.server.slow = 0
        done = fal_handlers.collect(reply["job"], reply["out"], wait=5)
        self.assertEqual(done["status"], "done")
        self.assertTrue(os.path.isfile(done["path"]))

    def test_collect_refuses_a_folder_that_is_not_the_generated_one(self):
        reply = {"job": {"request_id": "r", "endpoint": "fal-ai/x"},
                 "out": {"folder": "C:/Windows", "name": "x"}}
        with self.assertRaises(OperationFailed):
            fal_handlers.collect(**reply)

    def test_spend_is_recorded_on_success_only(self):
        self.server.slow = 0
        fal_handlers.generate_image("barn")
        self.assertEqual(len(self.recorded), 1)


class ErrorTests(Base):
    def setUp(self):
        self.recorded = []
        super().setUp()

    def test_no_key_says_how_to_set_one(self):
        with mock.patch.dict(os.environ, {"FAL_KEY": ""}), \
             mock.patch("houdini_copilot.providers.get_key", return_value=""):
            self.assertEqual(fal_client.resolve_key(), "")
        with self.assertRaises(fal_client.FalError) as caught:
            fal_client.Fal("")
        self.assertIn("FAL_KEY", str(caught.exception))

    def test_env_key_is_read(self):
        with mock.patch.dict(os.environ, {"FAL_KEY": " abc "}):
            self.assertEqual(fal_client.resolve_key(), "abc")

    def test_wrong_key_and_empty_balance_are_named(self):
        self.key = "wrong"
        with self.assertRaises(fal_client.FalError) as caught:
            fal_handlers.generate_image("barn")
        self.assertIn("refused the key", str(caught.exception))
        self.key = fake_fal.KEY
        with self.assertRaises(fal_client.FalError) as caught:
            fal_handlers.generate_image("pay")
        self.assertIn("balance", str(caught.exception))

    def test_a_failed_job_raises_and_costs_nothing(self):
        with self.assertRaises(fal_client.FalError):
            fal_handlers.generate_image("fail")
        self.assertEqual(self.recorded, [])

    def test_the_key_is_never_sent_to_a_foreign_url(self):
        fal = fal_client.Fal("k", queue=self.server.base, rest=self.server.base)
        with self.assertRaises(fal_client.FalError):
            fal.status({"endpoint": "a/b", "request_id": "1",
                        "status_url": "https://evil.example/steal"})


class VideoTests(Base):
    def setUp(self):
        self.recorded = []
        super().setUp()
        layout = os.path.join(self.tmp.name, "layout.mp4")
        first = png(os.path.join(self.tmp.name, "layout.png"))
        with open(layout, "wb") as handle:
            handle.write(b"layout-video")
        patch = mock.patch.object(fal_handlers, "_layout_video",
                                  return_value=(layout, first))
        self.layout_mock = patch.start()
        self.addCleanup(patch.stop)

    def test_without_confirm_it_prices_and_sends_nothing(self):
        reply = fal_handlers.generate_video("a dolly in", "/obj/cam1", 1, 120)
        self.assertEqual(reply["status"], "needs_confirmation")
        self.assertEqual(reply["seconds"], 5)
        self.assertAlmostEqual(reply["estimate_usd"], 0.25)
        self.assertEqual(self.server.calls, [])
        self.layout_mock.assert_not_called()

    def test_price_follows_resolution_length_and_extra_images(self):
        self.assertAlmostEqual(fal_client.video_cost("480p", 10, 2), 0.5)
        self.assertAlmostEqual(fal_client.video_cost("2K", 5, 1), 0.65)
        self.assertAlmostEqual(fal_client.video_cost("768p", 5, 7), 0.06 * 5 + 0.16)

    def test_confirmed_video_uploads_submits_and_saves(self):
        reply = fal_handlers.generate_video("a dolly in", "/obj/cam1", 1, 120,
                                            confirm=True)
        self.assertEqual(reply["status"], "done")
        self.assertTrue(reply["path"].endswith(".mp4"))
        self.assertNotIn("image_base64", reply)
        sent = self.submitted()[0]
        self.assertEqual(sent["resolution"], "480P")
        self.assertEqual(sent["duration"], 5)
        self.assertEqual(len(sent["reference_video_urls"]), 1)
        self.assertTrue(sent["reference_video_urls"][0].startswith(self.server.base))
        self.assertEqual(self.server.files["/upload/layout.mp4"], b"layout-video")
        self.assertIn("Video 1", sent["prompt"])
        self.assertEqual(len(self.recorded), 1)

    def test_style_image_is_the_second_reference(self):
        style = png(os.path.join(self.tmp.name, "style.png"))
        fal_handlers.generate_video("x", "/obj/cam1", 1, 120, style_image=style,
                                    confirm=True)
        sent = self.submitted()[0]
        self.assertEqual(len(sent["reference_image_urls"]), 2)
        self.assertIn("Image 2", sent["prompt"])

    def test_a_range_outside_two_to_fifteen_seconds_is_refused(self):
        with self.assertRaises(OperationFailed):
            fal_handlers.generate_video("x", "/obj/cam1", 1, 10, confirm=True)
        with self.assertRaises(OperationFailed):
            fal_handlers.generate_video("x", "/obj/cam1", 1, 800, confirm=True)
        self.assertEqual(self.server.calls, [])


if __name__ == "__main__":
    unittest.main()
