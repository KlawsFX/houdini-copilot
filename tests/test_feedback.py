"""Send feedback and the update check, against the real server.

No Houdini and no network beyond localhost.
Run:  .venv/Scripts/python.exe -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "houdini" / "scripts" / "python"
sys.path.insert(0, str(PACKAGE))
sys.path.insert(0, str(PACKAGE / "houdini_copilot"))   # as the server image has it
sys.path.insert(0, str(ROOT / "server"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

import app as server_app  # noqa: E402
from houdini_copilot import feedback, runner, sharing  # noqa: E402

TOKEN = "test-admin-token-0123456789abcdef"

STATE = {
    "mode": "build", "engine_id": "claude", "model": "sonnet",
    "items": [
        {"kind": "user", "text": "SECRET-USER-MESSAGE make a box"},
        {"kind": "assistant", "text": "SECRET-ASSISTANT-MESSAGE done"},
        {"kind": "tool", "name": "create_node", "state": "ok",
         "detail": "SECRET-DETAIL path=/obj/geo1"},
        {"kind": "tool", "name": "set_parm", "state": "error",
         "detail": "SECRET-ARGS", "error": "bad parm npts"},
        {"kind": "error", "text": "Claude stopped: rate limited"},
        {"kind": "note", "text": "SECRET-NOTE-ITEM"},
    ],
}


def tool_items(count: int) -> list[dict]:
    return [{"kind": "tool", "name": f"tool_{i}", "state": "ok", "detail": "x"}
            for i in range(count)]


class _Base(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp())
        patch = mock.patch.object(runner, "WORK_DIR", home)
        patch.start()
        self.addCleanup(patch.stop)
        self.home = home
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""
        self.addCleanup(os.environ.pop, "HOUDINI_COPILOT_SHARE_URL", None)
        for name in ("COPILOT_LATEST_VERSION", "COPILOT_DOWNLOAD_URL"):
            self.addCleanup(os.environ.pop, name, None)


class ReportTests(_Base):
    def test_report_has_what_a_maintainer_needs(self):
        report = feedback.build_report("The grid came out empty", STATE)
        self.assertEqual(report["schema"], feedback.SCHEMA)
        for key in ("copilot", "houdini", "os", "os_version", "python", "qt",
                    "hardware", "licence"):
            self.assertIn(key, report)
        self.assertEqual(report["engine"], "claude")
        self.assertEqual(report["model"], "sonnet")
        self.assertEqual(report["mode"], "build")
        self.assertEqual(report["note"], "The grid came out empty")
        self.assertEqual(report["errors"], ["Claude stopped: rate limited"])
        self.assertEqual(report["tools"], [
            {"name": "create_node", "state": "ok"},
            {"name": "set_parm", "state": "error", "error": "bad parm npts"}])
        hardware = report["hardware"]
        if "ram_gb" in hardware:
            self.assertIsInstance(hardware["ram_gb"], int)
        self.assertEqual(report["python"].count("."), 2)

    def test_no_message_detail_or_identity_leaks(self):
        state = json.loads(json.dumps(STATE))
        state["items"].append({
            "kind": "tool", "name": r"open C:\Users\Zephyrine\jobs\x.hip",
            "state": "error",
            "error": "failed for zephyrine at /home/zephyrine/a.hip, mail z@acme.com"})
        state["items"].append({"kind": "error", "text": "Zephyrine's run failed"})
        with mock.patch.object(sharing, "_secrets", return_value=("Zephyrine",)):
            report = feedback.build_report(
                r"Broke on D:\Clients\Acme\shot.hip, ask zephyrine or z@acme.com", state)
        text = feedback.preview(report)
        for leak in ("SECRET", "Zephyrine", "zephyrine", "Acme", "acme", "C:\\",
                     "/home", "@", "/obj/geo1", "jobs", "path="):
            self.assertNotIn(leak, text, leak)
        self.assertIn("<path>", text)

    def test_host_names_that_are_not_urls_are_blanked(self):
        state = {"items": [
            {"kind": "error", "text": "could not connect to studio-gpu01.acme.local:11434"},
            {"kind": "tool", "name": "ask", "state": "error",
             "error": "timeout talking to render01.acme.local, then 10.0.0.5:8080"}]}
        report = feedback.build_report("my server is gpu.studio.example.com:8000", state)
        text = feedback.preview(report)
        for leak in ("acme", "studio", "example.com", "11434", "gpu01"):
            self.assertNotIn(leak, text, leak)
        self.assertIn("could not connect to <host>", report["errors"][0])
        self.assertEqual(report["model"], "")
        # version-like text and model names stay
        again = feedback.build_report("", {"model": "qwen2.5-coder:7b",
                                           "items": [{"kind": "error",
                                                      "text": "Houdini 22.0.368 failed"}]})
        self.assertEqual(again["model"], "qwen2.5-coder:7b")
        self.assertEqual(again["errors"], ["Houdini 22.0.368 failed"])

    def test_dotless_host_with_a_port_is_blanked_but_model_tags_stay(self):
        state = {"items": [
            {"kind": "error", "text": "could not connect to render-farm-07:11434"},
            {"kind": "tool", "name": "ask", "state": "error",
             "error": "refused by Node7:8080 at 10:30 using qwen2.5-coder:7b v22.0.368"}]}
        report = feedback.build_report("server is render-farm-07:8080, retry", state)
        text = feedback.preview(report)
        for leak in ("render-farm", "11434", "8080", "Node7"):
            self.assertNotIn(leak, text, leak)
        self.assertEqual(report["errors"], ["could not connect to <host>"])
        self.assertEqual(report["note"], "server is <host>, retry")
        error = report["tools"][0]["error"]
        self.assertIn("at 10:30 using qwen2.5-coder:7b v22.0.368", error)
        # a bare host name cannot be told from an ordinary word: left as is
        self.assertIn("render-farm-07", feedback.build_report(
            "failed on render-farm-07", {})["note"])

    def test_only_the_last_errors_and_tool_calls_are_kept(self):
        items = tool_items(40) + [{"kind": "error", "text": f"error {i}"}
                                  for i in range(9)]
        report = feedback.build_report("", {"items": items})
        self.assertEqual(len(report["tools"]), feedback.MAX_TOOLS)
        self.assertEqual(report["tools"][0]["name"], "tool_15")
        self.assertEqual(report["tools"][-1]["name"], "tool_39")
        self.assertEqual(report["errors"], [f"error {i}" for i in range(4, 9)])

    def test_strings_and_total_size_are_capped(self):
        long = "word " * 5000
        items = [{"kind": "error", "text": long} for _ in range(5)]
        items += [{"kind": "tool", "name": long, "state": "error", "error": long}
                  for _ in range(40)]
        report = feedback.build_report(long, {"items": items, "model": long})
        self.assertLessEqual(len(report["note"]), feedback.MAX_NOTE)
        self.assertLessEqual(len(report["model"]), feedback.MAX_SHORT)
        for text in report["errors"]:
            self.assertLessEqual(len(text), feedback.MAX_ERROR)
        size = len(json.dumps(report, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(size, feedback.MAX_REPORT_BYTES)

    def test_the_hard_cap_holds_even_with_a_tiny_limit(self):
        with mock.patch.object(feedback, "MAX_REPORT_BYTES", 1500):
            report = feedback.build_report(
                "n" * 3000, {"items": tool_items(25)})
        self.assertLessEqual(feedback._size(report), 1500)

    def test_odd_state_does_not_raise(self):
        for state in (None, {}, {"items": None}, {"items": [1, "x", None]}):
            feedback.build_report("hello", state)
        feedback.build_report(None, {})

    def test_preview_is_exactly_what_is_sent(self):
        report = feedback.build_report("hello", STATE)
        self.assertEqual(json.loads(feedback.preview(report)), report)


class SendTests(_Base):
    @classmethod
    def setUpClass(cls):
        cls.data = Path(tempfile.mkdtemp())
        cls.server = server_app.serve(0, cls.data, TOKEN)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = self.url

    def get(self, path, token=TOKEN):
        request = urllib.request.Request(
            self.url + path, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def post(self, body: bytes, url=None):
        request = urllib.request.Request(
            (url or self.url) + "/v1/feedback", data=body, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_a_report_reaches_the_server_and_can_be_read_back(self):
        report = feedback.build_report("Round trip probe note", STATE)
        self.assertTrue(feedback.send(report))
        rows = self.get("/v1/admin/feedback?limit=5")["feedback"]
        self.assertEqual(rows[0]["report"]["note"], "Round trip probe note")
        self.assertEqual(rows[0]["report"]["tools"], report["tools"])
        self.assertEqual(rows[0]["day"], time.strftime("%Y-%m-%d", time.gmtime()))
        self.assertEqual(set(rows[0]), {"id", "day", "report"})

    def test_newest_first_and_limit(self):
        for number in range(3):
            self.assertTrue(feedback.send(
                feedback.build_report(f"order probe {number}", {})))
        rows = self.get("/v1/admin/feedback?limit=2")["feedback"]
        self.assertEqual([r["report"]["note"] for r in rows],
                         ["order probe 2", "order probe 1"])

    def test_admin_endpoint_needs_the_token(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/v1/admin/feedback", token="wrong")
        self.assertEqual(caught.exception.code, 401)

    def test_the_server_scrubs_again_and_keeps_no_address(self):
        body = {"schema": 1, "note": r"ran C:\Users\Eve\x.hip mail eve@acme.com",
                "nested": {"deep": ["see https://acme.example/x"]}}
        request = urllib.request.Request(
            self.url + "/v1/feedback", data=json.dumps(body).encode(),
            method="POST", headers={"Content-Type": "application/json",
                                    "CF-Connecting-IP": "203.0.113.55",
                                    "User-Agent": "feedback-probe-agent"})
        urllib.request.urlopen(request, timeout=10).close()
        stored = json.dumps(self.get("/v1/admin/feedback?limit=1")["feedback"])
        for leak in ("Eve", "acme", "C:\\"):
            self.assertNotIn(leak, stored)
        raw = (self.data / "shared.db").read_bytes()
        self.assertNotIn(b"203.0.113.55", raw)
        self.assertNotIn(b"feedback-probe-agent", raw)

    def test_bad_and_oversized_reports_are_refused(self):
        self.assertEqual(self.post(b"not json"), 400)
        self.assertEqual(self.post(b"[1, 2]"), 422)
        self.assertEqual(self.post(b'"text"'), 422)
        self.assertEqual(self.post(b"x" * (server_app.FEEDBACK_BYTES + 1)), 413)
        under = json.dumps({"note": "a" * 60000}).encode()
        self.assertLess(len(under), server_app.FEEDBACK_BYTES)
        self.assertEqual(self.post(under), 202)

    def test_one_sender_is_rate_limited(self):
        server = server_app.serve(0, Path(tempfile.mkdtemp()), TOKEN)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        body = json.dumps({"note": "x"}).encode()
        codes = [self.post(body, url)
                 for _ in range(server_app.FEEDBACK_RATE_PER_HOUR + 2)]
        self.assertEqual(codes.count(202), server_app.FEEDBACK_RATE_PER_HOUR)
        self.assertEqual(codes[-1], 429)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = url
        self.assertFalse(feedback.send({"note": "x"}))   # 429 is a failure

    def test_a_dead_server_is_a_quiet_false(self):
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        self.assertFalse(feedback.send({"note": "x"}))


class NodePathTests(_Base):
    def test_node_paths_op_paths_and_fenced_blocks_never_reach_the_report(self):
        state = {"items": [
            {"kind": "tool", "name": "set_parm", "state": "error",
             "error": "no node at /obj/ClientX_logo/box1 or op:/obj/ClientX_logo"},
            {"kind": "tool", "name": "cook", "state": "error",
             "error": "bad /stage/shotA/lop1, /out/ropFinalZephyr, /mat/skinX/s1, "
                      "/shop/m1, /ch/ch1, /img/comp/cop1, /tasks/t1, op:geo1/box9"},
            {"kind": "error", "text": "provider failed /obj/ClientX_logo/box1\n"
             "```\nsecret prompt text here\n```"},
            {"kind": "error", "text": "no fence end ```secret prompt text"},
        ]}
        report = feedback.build_report("see /obj/ClientX_logo/box1 and op:/obj/NoteGeo",
                                       state)
        text = feedback.preview(report)
        for leak in ("ClientX", "box1", "secret prompt", "shotA", "Zephyr", "skinX",
                     "lop1", "cop1", "geo1", "box9", "NoteGeo", "```"):
            self.assertNotIn(leak, text, leak)
        self.assertEqual(report["errors"][0], "provider failed /obj/<node>")
        self.assertEqual(report["errors"][1], "no fence end")
        self.assertIn("/obj/<node>", report["tools"][0]["error"])
        self.assertIn("op:/obj/<node>", report["tools"][0]["error"])
        self.assertIn("/stage/<node>", report["tools"][1]["error"])
        self.assertIn("op:<node>", report["tools"][1]["error"])
        self.assertEqual(report["note"], "see /obj/<node> and op:/obj/<node>")

    def test_plain_words_that_start_like_a_root_are_kept(self):
        report = feedback.build_report("the /object and /outer words, a/obj", {})
        self.assertEqual(report["note"], "the /object and /outer words, a/obj")


class HostAndFileTests(_Base):
    def clean(self, text):
        return feedback._clean(text, 500, hosts=True)

    def test_dotted_identifiers_are_not_hosts(self):
        for name in ("hou.OperationFailed", "hou.Node", "os.path",
                     "numpy.ndarray", "hou.Geometry.points", "pxr.Usd.Stage"):
            self.assertEqual(self.clean(f"raised {name} twice"),
                             f"raised {name} twice", name)

    def test_real_hosts_are_blanked(self):
        for host in ("farm-07.studio.local", "nas.corp", "render.example.com",
                     "gpu.lan", "ollama.internal", "a.b.io", "x.dev",
                     "server.home", "host.AI", "db.cloud", "box.tech"):
            self.assertEqual(self.clean(f"cannot reach {host} now"),
                             "cannot reach <host> now", host)

    def test_a_port_makes_any_dotted_name_a_host(self):
        self.assertEqual(self.clean("connect to hou.server:8080 failed"),
                         "connect to <host> failed")
        self.assertEqual(self.clean("render-farm-07:8080 refused"), "<host> refused")
        self.assertEqual(self.clean("model qwen2.5-coder:7b at 10:30"),
                         "model qwen2.5-coder:7b at 10:30")

    def test_quoted_file_names_are_blanked(self):
        self.assertEqual(
            self.clean("cannot load 'Acme_010.hip' (bad)"),
            "cannot load <file> (bad)")
        # A full path is already blanked by the scrubber, name and all.
        self.assertEqual(
            self.clean("cannot load 'C:/Users/ann/shots/Acme_010.hip' (bad)"),
            "cannot load '<path>' (bad)")
        self.assertEqual(self.clean('Error in "cache/ball.bgeo.sc" and "x.EXR"'),
                         "Error in <file> and <file>")
        for ext in ("hip", "hipnc", "hiplc", "bgeo", "sc", "abc", "usd", "usda",
                    "usdc", "exr", "png", "jpg", "vdb", "obj", "fbx", "py",
                    "json", "csv", "txt"):
            self.assertEqual(self.clean(f"open 'ClientZ.{ext}'"), "open <file>", ext)
        self.assertEqual(self.clean("keep 'readme.md' and 'hip'"),
                         "keep 'readme.md' and 'hip'")

    def test_reports_apply_it_to_errors_and_tool_errors(self):
        state = {"items": [
            {"kind": "tool", "name": "load", "state": "error",
             "error": "no such file '/proj/AcmeBrand/take3.hip' (hou.OperationFailed)"},
            {"kind": "error", "text": "failed on \"D:\\Acme\\shot.usd\""}]}
        report = feedback.build_report("", state)
        text = feedback.preview(report)
        self.assertNotIn("Acme", text)
        self.assertIn("hou.OperationFailed", report["tools"][0]["error"])
        self.assertIn("<file>", report["tools"][0]["error"])
        self.assertNotIn("shot.usd", report["errors"][0])


class WireTests(_Base):
    def test_the_posted_bytes_are_the_measured_bytes(self):
        report = feedback.build_report("Γειά σου κόσμε " * 200, {})
        self.assertEqual(feedback._size(report), len(feedback._wire(report)))
        self.assertEqual(json.loads(feedback._wire(report).decode("utf-8")), report)


class _Hub(_Base):
    """Fresh server per test, so limits and the row cap start clean."""

    def setUp(self):
        super().setUp()
        self.data = Path(tempfile.mkdtemp())
        self.server = server_app.serve(0, self.data, TOKEN)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = self.url

    def call(self, method, path, body=None, token=TOKEN):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8") or "{}")

    def rows(self, limit=200):
        return self.call("GET", f"/v1/admin/feedback?limit={limit}")[1]["feedback"]


class ServerFeedbackTests(_Hub):
    def test_a_large_greek_report_is_accepted_and_reads_back_intact(self):
        greek = "Το πλέγμα βγήκε άδειο και ο κόμβος δεν υπολογίστηκε. "
        items = [{"kind": "tool", "name": "εργαλείο", "state": "error",
                  "error": greek * 10} for _ in range(30)]
        items += [{"kind": "error", "text": greek * 20} for _ in range(6)]
        report = feedback.build_report(greek * 100, {"items": items})
        ascii_size = len(json.dumps(report).encode("utf-8"))
        self.assertGreater(ascii_size, server_app.FEEDBACK_BYTES)   # the old failure
        self.assertLessEqual(feedback._size(report), feedback.MAX_REPORT_BYTES)
        self.assertTrue(feedback.send(report))
        stored = self.rows(1)[0]["report"]
        self.assertEqual(stored["note"], report["note"])
        self.assertEqual(stored["errors"], report["errors"])
        self.assertEqual(stored["tools"], report["tools"])
        raw = (self.data / "shared.db").read_bytes()
        self.assertIn("Το πλέγμα".encode("utf-8"), raw)    # stored as UTF-8

    def test_feedback_still_works_after_the_recipe_limit_is_used_up(self):
        for _ in range(server_app.RATE_PER_HOUR + 1):
            status, _body = self.call("POST", "/v1/contributions", {"x": 1})
        self.assertEqual(status, 429)
        self.assertTrue(feedback.send(feedback.build_report("still here", {})))
        self.assertEqual(self.rows(1)[0]["report"]["note"], "still here")

    def test_delete_needs_the_token(self):
        self.assertTrue(feedback.send({"note": "a"}))
        status, _ = self.call("POST", "/v1/admin/feedback/delete",
                              {"before_day": "2999-01-01"}, token="")
        self.assertEqual(status, 401)
        status, _ = self.call("POST", "/v1/admin/feedback/delete",
                              {"before_day": "2999-01-01"}, token="wrong")
        self.assertEqual(status, 401)
        self.assertEqual(len(self.rows()), 1)

    def test_delete_by_ids_and_by_day_frees_the_cap(self):
        with mock.patch.object(server_app, "MAX_FEEDBACK", 3):
            for number in range(3):
                self.assertTrue(feedback.send({"note": f"n{number}"}))
            self.assertFalse(feedback.send({"note": "over"}))   # 503: full
            rows = self.rows()
            self.assertEqual(len(rows), 3)
            ids = [r["id"] for r in rows]
            status, body = self.call("POST", "/v1/admin/feedback/delete",
                                     {"ids": ids[:2] + [999999]})
            self.assertEqual((status, body), (200, {"deleted": 2}))
            self.assertEqual([r["id"] for r in self.rows()], ids[2:])
            self.assertTrue(feedback.send({"note": "room again"}))
            today = time.strftime("%Y-%m-%d", time.gmtime())
            status, body = self.call("POST", "/v1/admin/feedback/delete",
                                     {"before_day": today})
            self.assertEqual((status, body), (200, {"deleted": 0}))   # strictly before
            status, body = self.call("POST", "/v1/admin/feedback/delete",
                                     {"before_day": "2999-01-01"})
            self.assertEqual((status, body), (200, {"deleted": 2}))
            self.assertEqual(self.rows(), [])
            self.assertTrue(feedback.send({"note": "after clear"}))

    def test_delete_refuses_bad_bodies(self):
        for body in ({}, {"ids": "1"}, {"ids": [True]}, {"ids": [1], "before_day": "2020-01-01"},
                     {"before_day": "yesterday"}, {"before_day": 5}, [1]):
            status, _ = self.call("POST", "/v1/admin/feedback/delete", body)
            self.assertEqual(status, 422, body)

    def test_deeply_nested_json_is_a_400_and_the_server_lives(self):
        deep = b"[" * 30000 + b"]" * 30000
        self.assertLess(len(deep), server_app.FEEDBACK_BYTES)
        status, _ = self.call("POST", "/v1/feedback", deep)
        self.assertEqual(status, 400)
        status, _ = self.call("POST", "/v1/contributions", deep)
        self.assertEqual(status, 400)
        status, _ = self.call("POST", "/v1/admin/review", deep)
        self.assertEqual(status, 400)
        status, body = self.call("GET", "/healthz", token="")
        self.assertEqual(status, 200)
        self.assertTrue(feedback.send({"note": "after deep"}))


class NoHubTests(_Base):
    def test_without_an_endpoint_send_is_false_and_save_works(self):
        report = feedback.build_report("offline note", STATE)
        self.assertFalse(feedback.send(report))
        path = feedback.save_local(report)
        self.assertEqual(path.parent, self.home / "feedback")
        self.assertEqual(json.loads(path.read_text("utf-8")), report)
        second = feedback.save_local(report)
        self.assertNotEqual(path, second)    # never overwrites
        self.assertIsNone(feedback.latest())
        self.assertIsNone(feedback.update_available("0.0.1"))
        self.assertFalse((self.home / "version.json").exists())


class VersionTests(_Base):
    def test_dotted_versions_compare_numerically(self):
        newer = feedback.is_newer
        self.assertTrue(newer("0.10.0", "0.9.2"))
        self.assertFalse(newer("0.9.2", "0.10.0"))
        self.assertTrue(newer("1.0", "0.99.99"))
        self.assertTrue(newer("0.2.1", "0.2.0"))
        self.assertFalse(newer("0.2.0", "0.2.0"))
        self.assertFalse(newer("0.2", "0.2.0"))
        self.assertFalse(newer("0.2.0-dev3", "0.2.0"))
        self.assertTrue(newer("0.3.0", "0.2.0-dev3"))
        self.assertTrue(newer("v0.3.0", "0.2.0"))
        self.assertFalse(newer("", "0.2.0"))
        self.assertFalse(newer("banana", "0.2.0"))
        self.assertFalse(newer(None, "0.2.0"))
        self.assertEqual(feedback.parse_version("0.10.0-dev1+x"), (0, 10, 0))

    def serve(self, version="", url=""):
        os.environ["COPILOT_LATEST_VERSION"] = version
        os.environ["COPILOT_DOWNLOAD_URL"] = url
        sharing.set_prefs(noticed=True)
        server = server_app.serve(0, Path(tempfile.mkdtemp()), TOKEN)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = \
            f"http://127.0.0.1:{server.server_address[1]}"

    def test_the_server_tells_the_latest_version(self):
        self.serve("0.9.0", "https://example.com/get")
        os.environ["COPILOT_LATEST_SHA256"] = " " + "AB" * 32
        self.addCleanup(os.environ.pop, "COPILOT_LATEST_SHA256", None)
        request = urllib.request.Request(
            os.environ["HOUDINI_COPILOT_SHARE_URL"] + "/v1/version")
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(json.loads(response.read()),
                             {"version": "0.9.0", "url": "https://example.com/get",
                              "sha256": "ab" * 32})
            cache = response.headers.get_all("Cache-Control")
        self.assertEqual(cache, ["public, max-age=3600"])

    def test_an_update_is_offered_only_when_newer(self):
        link = feedback.DOWNLOAD_PAGE + "releases/tag/v0.10.0"
        self.serve("0.10.0", feedback.DOWNLOAD_PAGE + "releases/latest")
        self.assertEqual(feedback.update_available("0.9.2"),
                         {"version": "0.10.0", "url": link})
        self.assertIsNone(feedback.update_available("0.10.0"))
        self.assertIsNone(feedback.update_available("0.10.1-dev2"))

    def test_the_link_is_built_here_whatever_the_hub_sends(self):
        link = feedback.DOWNLOAD_PAGE + "releases/tag/v0.10.0"
        for sent in (feedback.DOWNLOAD_PAGE + "issues/1",
                     feedback.DOWNLOAD_PAGE + "releases/download/v0.10.0/x.exe",
                     "https://evil.example/x.exe", ""):
            self.serve("0.10.0", sent)
            feedback.latest(force=True)
            self.assertEqual(feedback.update_available("0.9.2"),
                             {"version": "0.10.0", "url": link}, sent)
        self.serve("v0.10.0", "")           # a leading v is dropped
        self.assertEqual(feedback.latest(force=True)["url"], link)

    def test_a_version_with_a_label_is_rejected(self):
        for sent in ("0.10.0 URGENT: install now", "0.10.0-dev3", "0.10.0 beta"):
            self.serve(sent, "")
            self.assertIsNone(feedback.update_available("0.9.2"), sent)

    def test_a_cached_version_is_checked_again_on_read(self):
        sharing.set_prefs(noticed=True)
        (self.home / "version.json").write_text(json.dumps({
            "endpoint": "http://127.0.0.1:9", "checked": time.time(),
            "version": "9.9.9 click here", "url": "https://evil.example/"}))
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        self.assertIsNone(feedback.latest())
        (self.home / "version.json").write_text(json.dumps({
            "endpoint": "http://127.0.0.1:9", "checked": time.time(),
            "version": "9.9.9", "url": "https://evil.example/"}))
        self.assertEqual(feedback.latest(), {
            "version": "9.9.9", "url": feedback.DOWNLOAD_PAGE + "releases/tag/v9.9.9"})

    def test_a_hostile_server_cannot_send_users_elsewhere(self):
        safe = feedback.safe_download_url
        page = feedback.DOWNLOAD_PAGE
        self.assertEqual(safe(page + "releases/tag/v0.3.0"), page + "releases/tag/v0.3.0")
        for bad in (page + "releases/download/v0.3.0/HoudiniCopilot-Setup-0.3.0.exe",
                    page + "releases/latest", page + "issues/1",
                    page + "releases/tag/v0.3.0-dev", page + "releases/tag/v0.3.0/x",
                    page + "releases/tag/vx", page + "releases/tag/0.3.0",
                    "http://evil.example/HoudiniCopilot-setup.exe",
                    "https://github.com.evil.example/x.zip",
                    "https://hub.klawsfx.com@evil.example/x",
                    "https://github.com/KlawsFX/houdini-copilot.evil/x",
                    "https://github.com/KlawsFX/houdini-copilot-releases/releases/tag/v0.3.0",
                    "https://github.com/KlawsFX/other-repo/releases/x.exe",
                    page + "../../evil/repo/releases/x.exe",
                    page + "releases/x.exe?redirect=https://evil.example",
                    page + "releases/x.exe#@evil.example",
                    page + "releases//evil", page + "a b", page + "x\ny",
                    "file:///C:/Windows/system32/calc.exe", "javascript:alert(1)",
                    "//server/share/x.exe", "", None, 5):
            self.assertEqual(safe(bad), "", bad)
        # Through the whole check: the hub's link is not read at all.
        self.serve("0.10.0", "https://evil.example/HoudiniCopilot-Setup.exe")
        self.assertEqual(feedback.update_available("0.9.2"),
                         {"version": "0.10.0", "url": page + "releases/tag/v0.10.0"})

    def test_a_version_is_a_short_plain_number(self):
        for bad in ("99.0 - URGENT security fix, install now", "٩٩.0", "1", "",
                    "1.2.3.4.5", "0.3.0\nrm -rf", "0.3.0 beta", "v" * 50, None,
                    "0.3.0-dev3", "12345.1"):
            self.assertIsNone(feedback._info(bad, ""), bad)
        for good in ("0.3.0", "v0.3.0", "0.10", "1.2.3.4"):
            self.assertIsNotNone(feedback._info(good, ""), good)
        self.assertEqual(feedback._info("v0.3.0")["version"], "0.3.0")

    def test_this_version_is_the_default_current(self):
        from houdini_copilot import __version__
        self.serve(__version__, "")
        self.assertIsNone(feedback.update_available())
        self.serve("999.0.0", "")
        feedback.latest(force=True)
        self.assertEqual(feedback.update_available()["version"], "999.0.0")

    def test_the_check_runs_once_an_hour(self):
        self.serve("0.5.0", "https://example.com/a")
        self.assertEqual(feedback.latest()["version"], "0.5.0")
        os.environ["COPILOT_LATEST_VERSION"] = "0.6.0"      # server answers anew
        self.assertEqual(feedback.latest()["version"], "0.5.0")   # cached
        self.assertEqual(feedback.latest(force=True)["version"], "0.6.0")
        self.assertEqual(feedback.latest()["version"], "0.6.0")
        cache = self.home / "version.json"
        data = json.loads(cache.read_text("utf-8"))
        data["checked"] = time.time() - feedback.CHECK_EVERY - 5
        cache.write_text(json.dumps(data), encoding="utf-8")
        os.environ["COPILOT_LATEST_VERSION"] = "0.7.0"
        self.assertEqual(feedback.latest()["version"], "0.7.0")   # an hour later

    def test_a_cache_from_another_hub_is_ignored(self):
        self.serve("0.5.0", "")
        feedback.latest()
        self.serve("0.8.0", "")                     # a different port
        self.assertEqual(feedback.latest()["version"], "0.8.0")

    def test_a_failed_check_keeps_the_last_answer_and_asks_again(self):
        self.serve("0.5.0", "")
        feedback.latest()
        cache = self.home / "version.json"
        data = json.loads(cache.read_text("utf-8"))
        data["checked"] = 0
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        data["endpoint"] = "http://127.0.0.1:9"
        cache.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(feedback.latest()["version"], "0.5.0")
        # Not remembered as a check: the next launch asks again.
        self.assertEqual(json.loads(cache.read_text("utf-8"))["checked"], 0)

    def test_no_version_set_means_no_update(self):
        self.serve("", "")
        self.assertIsNone(feedback.latest())
        self.assertIsNone(feedback.update_available("0.0.1"))

    def test_a_dead_hub_is_a_quiet_none(self):
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        self.assertIsNone(feedback.latest())
        self.assertIsNone(feedback.update_available("0.0.1"))

    def test_a_download_link_must_be_http(self):
        self.serve("0.9.0", "javascript:alert(1)")
        self.assertEqual(feedback.latest(), {
            "version": "0.9.0", "url": feedback.DOWNLOAD_PAGE + "releases/tag/v0.9.0"})


if __name__ == "__main__":
    unittest.main()
