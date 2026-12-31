"""AI 3D generation without Houdini or money: the provider clients talk to a
local fake of their APIs, the GLB is unpacked to files, and the handler's
rules (cost before spend, keys, job records) are checked with a small `hou`.
The real import network is checked in real_model3d.py.

    .venv/Scripts/python.exe -m unittest tests.test_model3d -v
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))
HOME = tempfile.mkdtemp()
os.environ["HOUDINI_COPILOT_HOME"] = HOME

import fake_3d  # noqa: E402
import make_glb  # noqa: E402
from houdini_copilot_bridge import glb_tools, model3d_providers as providers  # noqa: E402

KEYS = {"MESHY_API_KEY": "test-key", "TRIPO_API_KEY": "test-key", "RODIN_API_KEY": "test-key",
        "HUNYUAN_SECRET_ID": "id", "HUNYUAN_SECRET_KEY": "secret"}


class Failed(Exception):
    pass


def handlers_module():
    """The handler module, imported against a minimal `hou`."""
    fake = mock.MagicMock()
    fake.OperationFailed = Failed
    with mock.patch.dict(sys.modules, {"hou": fake}):
        sys.modules.pop("houdini_copilot_bridge.handlers.model3d_handlers", None)
        return importlib.import_module("houdini_copilot_bridge.handlers.model3d_handlers")


class Server(unittest.TestCase):
    def setUp(self):
        self.server, self.port, self.requests = fake_3d.start()
        self.base = f"http://127.0.0.1:{self.port}"
        env = mock.patch.dict(os.environ, KEYS)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.server.shutdown)
        self.tmp = Path(tempfile.mkdtemp())
        self.image = self.tmp / "ref.png"
        self.image.write_bytes(make_glb.png_bytes())

    def poll(self, provider, handle):
        client = providers.make(provider, base=self.base)
        states = [client.status(handle)["state"] for _ in range(2)]
        return states, client.status(handle)

    def test_each_provider_text_job_runs_to_a_glb(self):
        for name in providers.ORDER:
            with self.subTest(provider=name):
                client = providers.make(name, base=self.base)
                handle = client.submit("a crate")
                first = client.status(handle)
                done = client.status(handle)
                self.assertIn(first["state"], ("queued", "running"))
                self.assertEqual(done["state"], "done")
                self.assertTrue(done["model_url"].endswith("/files/model.glb"), done)

    def test_image_jobs_carry_the_picture(self):
        for name in providers.ORDER:
            with self.subTest(provider=name):
                n = len(self.requests)
                providers.make(name, base=self.base).submit("", str(self.image))
                sent = b"".join(r[3] for r in self.requests[n:])
                self.assertTrue(b"PNG" in sent or b"iVBOR" in sent, name)

    def test_tripo_uploads_then_uses_the_token(self):
        providers.make("tripo", base=self.base).submit("", str(self.image))
        paths = [r[1] for r in self.requests]
        self.assertEqual(paths, ["/v3/files", "/v3/generation/image-to-model"])
        self.assertEqual(json.loads(self.requests[1][3])["input"], "file_abc")

    def test_hunyuan_requests_are_signed(self):
        client = providers.make("hunyuan", base=self.base)
        headers = client.sign("SubmitHunyuanTo3DProJob", "{}", 1700000000)
        self.assertTrue(headers["Authorization"].startswith(
            "TC3-HMAC-SHA256 Credential=id/2023-11-14/hunyuan/tc3_request, "
            "SignedHeaders=content-type;host;x-tc-action, Signature="))
        self.assertEqual(client.sign("A", "{}", 1700000000), client.sign("A", "{}", 1700000000))
        self.assertNotEqual(client.sign("A", "{}", 1700000000)["Authorization"],
                            client.sign("A", "{x}", 1700000000)["Authorization"])

    def test_a_bad_key_is_named(self):
        with mock.patch.dict(os.environ, {"MESHY_API_KEY": "wrong"}):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.make("meshy", base=self.base).submit("x")
        self.assertIn("rejected the key", str(ctx.exception))

    def test_a_failed_job_reports_why(self):
        self.server.shutdown()
        self.server, self.port, self.requests = fake_3d.start(fail={"m1"})
        client = providers.make("meshy", base=f"http://127.0.0.1:{self.port}")
        found = client.status("text:m1")
        self.assertEqual((found["state"], found["error"]), ("failed", "moderation"))

    def test_download_refuses_a_plain_http_remote_address(self):
        with self.assertRaises(providers.ProviderError):
            providers.UrllibClient().download("http://example.com/a.glb", self.tmp / "a.glb")

    def test_download_writes_the_file(self):
        dest = self.tmp / "m.glb"
        providers.UrllibClient().download(self.base + "/files/model.glb", dest)
        self.assertEqual(dest.read_bytes()[:4], b"glTF")


class Keys(unittest.TestCase):
    def test_auto_takes_the_first_provider_with_a_key(self):
        with mock.patch.dict(os.environ, {"TRIPO_API_KEY": "k"}, clear=True), \
                mock.patch.object(providers, "_stored", return_value=""):
            self.assertEqual(providers.choose("auto"), "tripo")
            self.assertEqual(providers.available(), ["tripo"])

    def test_no_keys_says_what_to_set(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(providers, "_stored", return_value=""):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.choose("auto")
        self.assertIn("MESHY_API_KEY", str(ctx.exception))

    def test_hunyuan_needs_both_halves(self):
        with mock.patch.dict(os.environ, {"HUNYUAN_SECRET_ID": "id"}, clear=True), \
                mock.patch.object(providers, "_stored", return_value=""):
            self.assertEqual(providers.get_key("hunyuan"), "")
        with mock.patch.dict(os.environ, {"TENCENT_SECRET_ID": "i", "TENCENT_SECRET_KEY": "s"}, clear=True):
            self.assertEqual(providers.get_key("hunyuan"), "i:s")


class Glb(unittest.TestCase):
    def test_unpack_writes_the_texture_as_a_file(self):
        tmp = Path(tempfile.mkdtemp())
        make_glb.make(tmp / "m.glb")
        gltf = glb_tools.unpack_glb(tmp / "m.glb", tmp / "out")
        doc = json.loads(gltf.read_text())
        self.assertEqual(doc["images"][0]["uri"], "m_tex0.png")
        self.assertNotIn("bufferView", doc["images"][0])
        self.assertEqual((tmp / "out" / "m_tex0.png").read_bytes(), make_glb.png_bytes())
        self.assertEqual(doc["buffers"][0]["uri"], "m.bin")

    def test_a_non_glb_is_refused(self):
        tmp = Path(tempfile.mkdtemp()) / "x.glb"
        tmp.write_bytes(b"not a model at all, no")
        with self.assertRaises(ValueError):
            glb_tools.read_glb(tmp)


class Handler(unittest.TestCase):
    def setUp(self):
        self.server, self.port, self.requests = fake_3d.start()
        self.h = handlers_module()
        for p in ("meshy", "tripo", "rodin", "hunyuan"):
            providers.BASES[p] = f"http://127.0.0.1:{self.port}"
        env = mock.patch.dict(os.environ, KEYS)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(lambda: providers.BASES.update(
            meshy="https://api.meshy.ai", tripo="https://openapi.tripo3d.ai",
            rodin="https://api.hyper3d.com", hunyuan="https://hunyuan.intl.tencentcloudapi.com"))

    def test_without_confirmation_nothing_is_sent_and_the_cost_is_stated(self):
        reply = self.h._generate(prompt="a crate", provider="meshy")
        self.assertTrue(reply["needs_confirmation"])
        self.assertFalse(reply["submitted"])
        self.assertIn("credits", reply["cost"])
        self.assertEqual(self.requests, [])

    def test_confirmed_job_is_recorded_and_logged(self):
        reply = self.h._generate(prompt="a crate", provider="tripo", target_height_m=1.5,
                                 node_name="crate", confirm_spend=True)
        self.assertEqual(reply["task_id"], "tripo:t1")
        jobs = json.loads((Path(HOME) / "model3d" / "jobs.json").read_text())
        self.assertEqual(jobs["tripo:t1"]["target_height_m"], 1.5)
        self.assertTrue((Path(HOME) / "model3d" / "spend.jsonl").read_text().strip())

    def test_running_job_reports_progress_without_importing(self):
        task = self.h._generate(prompt="a crate", provider="meshy", confirm_spend=True)["task_id"]
        with mock.patch.object(self.h, "_import") as build:
            reply = self.h._status(task_id=task)
        self.assertEqual((reply["state"], reply["progress"]), ("running", 40))
        build.assert_not_called()

    def test_finished_job_is_downloaded_and_imported_once(self):
        task = self.h._generate(prompt="a crate", provider="meshy", confirm_spend=True)["task_id"]
        self.h._status(task_id=task)
        report = {"node": "/obj/crate", "size_m": [1, 2, 1]}
        node = mock.MagicMock()
        with mock.patch.object(self.h, "_import", return_value=report) as build, \
                mock.patch.object(self.h.hou, "node", return_value=node):
            reply = self.h._status(task_id=task)
            again = self.h._status(task_id=task)
        self.assertEqual(reply["state"], "done")
        self.assertEqual(again["node"], "/obj/crate")
        build.assert_called_once()
        self.assertEqual(Path(build.call_args[0][0]).read_bytes()[:4], b"glTF")

    def test_bad_input_is_refused(self):
        with self.assertRaises(Failed):
            self.h._generate(prompt="", image_path="")
        with self.assertRaises(Failed):
            self.h._generate(prompt="x", target_height_m=-1)
        with self.assertRaises(Failed):
            self.h._generate(prompt="x", image_path="Z:/nope.png", provider="meshy")
        with self.assertRaises(Failed):
            self.h._status(task_id="meshy:text:unknown")

    def test_missing_key_is_a_clear_error(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(providers, "_stored", return_value=""):
            with self.assertRaises(Failed) as ctx:
                self.h._generate(prompt="x", provider="rodin", confirm_spend=True)
        self.assertIn("RODIN_API_KEY", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
