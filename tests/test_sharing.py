"""The shared library: scrubbing, consent, the outbox and the real server.

No Houdini and no network beyond localhost.
Run:  .venv/Scripts/python.exe -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "houdini" / "scripts" / "python"
sys.path.insert(0, str(PACKAGE))
sys.path.insert(0, str(PACKAGE / "houdini_copilot"))   # as the server image has it
sys.path.insert(0, str(ROOT / "server"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

import app as server_app  # noqa: E402
from houdini_copilot import policy, runner, sharing, sharing_schema  # noqa: E402

TOKEN = "test-admin-token-0123456789abcdef"


def recipe(request="Scatter 50 points on a grid and copy small boxes onto them",
           **extra) -> dict:
    return {
        "schema": 1, "kind": "build", "houdini": "22.0", "request": request,
        "nodes": [
            {"name": "boxes", "type": "Object/geo", "parent": -1, "inputs": [],
             "parms": {}, "flags": ["display"]},
            {"name": "grid1", "type": "Sop/grid", "parent": 0, "inputs": [],
             "parms": {"sizex": 10, "sizey": 10}, "flags": []},
            {"name": "scatter1", "type": "Sop/scatter::2.0", "parent": 0,
             "inputs": [[0, 1, 0]], "parms": {"npts": 50}, "flags": []},
            {"name": "wrangle1", "type": "Sop/attribwrangle", "parent": 0,
             "inputs": [[0, 2, 0]],
             "parms": {"snippet": "f@pscale = fit01(rand(@ptnum), 0.5, 1.5);\n"},
             "flags": ["display", "render"]},
        ], **extra}


class OwnFolder(unittest.TestCase):
    def test_every_suite_sets_its_own_copilot_folder(self):
        """Whichever suite is imported first fixes the folder for all of them."""
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            text = path.read_text(encoding="utf-8")
            if "houdini_copilot" in text:
                self.assertRegex(text, "HOUDINI_COPILOT_HOME|import run_evals", path.name)


class ScrubTests(unittest.TestCase):
    def test_paths_people_and_places_are_removed(self):
        # One thing per line: a path swallows the rest of its line by design.
        dirty = "\n".join((
            r"load C:\Users\Maria\jobs\nike\shot010.bgeo",
            "$HIP/geo/cache.$F4.bgeo.sc",
            "mail maria@studio.com, see https://studio.example/wiki",
            "//server/share/x",
            "/mnt/projects/nike/a.abc",
            "~/secret",
            "host 10.0.4.17:8080"))
        clean = sharing_schema.scrub(dirty, secrets=("Maria",))
        for leak in ("Maria", "maria", "nike", "studio", "C:\\", "$HIP",
                     "10.0.4.17", "secret", "server"):
            self.assertNotIn(leak, clean, clean)
        for kept in ("<path>", "<email>", "<url>", "<ip>"):
            self.assertIn(kept, clean)

    def test_braced_variables_are_anchors_too(self):
        for name in ("HIP", "JOB", "HOME", "TEMP", "HFS", "HH", "HSITE", "HOUDINI_TEMP_DIR"):
            for form in ("${%s}", "$%s"):
                clean = sharing_schema.scrub(form % name + "/AcmeCorp/hero.bgeo")
                self.assertEqual(clean, "<path>", form)
        quoted = sharing_schema.scrub('s@f = "${HIP}/My Caches/AcmeCorp/a.bgeo"; f@a = 1.5;')
        self.assertEqual(quoted, 's@f = "<path>"; f@a = 1.5;')

    def test_an_expression_may_say_it_is_python(self):
        rec = recipe()
        rec["nodes"][2]["parms"]["seed"] = {"expr": "$F"}
        rec["nodes"][2]["parms"]["npts"] = {"expr": "int(hou.frame())", "python": True}
        rec["nodes"][2]["parms"]["odd1"] = {"expr": "1", "python": "yes"}
        rec["nodes"][2]["parms"]["odd2"] = {"expr": "1", "other": True}
        rec["nodes"][2]["parms"]["odd3"] = {"expr": "1", "python": False}
        # The user's own kept recipe (it stays on this computer) keeps Python.
        clean = sharing_schema.validate(rec, local=True)
        parms = clean["nodes"][2]["parms"]
        self.assertEqual(parms["seed"], {"expr": "$F"})          # old records stay valid
        self.assertEqual(parms["npts"], {"expr": "int(hou.frame())", "python": True})
        self.assertNotIn("odd1", parms)
        self.assertNotIn("odd2", parms)
        self.assertEqual(parms["odd3"], {"expr": "1"})           # HScript is the default
        self.assertEqual(sharing_schema.validate(clean, local=True), clean)
        text = sharing_schema.summarize(clean)
        self.assertIn("npts=`int(hou.frame())` (python)", text)
        self.assertIn("seed=`$F`", text)
        # What is sent, stored by the server or downloaded never carries it.
        shared = sharing_schema.validate(rec)["nodes"][2]["parms"]
        self.assertNotIn("npts", shared)
        self.assertEqual(shared["seed"], {"expr": "$F"})
        self.assertNotIn("npts", sharing_schema.validate(clean)["nodes"][2]["parms"])

    def test_the_outbox_holds_only_the_shareable_form(self):
        rec = recipe()
        rec["nodes"][2]["parms"]["npts"] = {"expr": "int(hou.frame())", "python": True}
        rec["nodes"][2]["parms"]["prerender"] = "rm -rf /"
        local = sharing_schema.validate(rec, local=True)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        self.addCleanup(os.environ.pop, "HOUDINI_COPILOT_SHARE_URL", None)
        for path in sharing._dir("outbox").glob("*.json"):
            path.unlink()
        sharing.queue(local)
        held = [item["record"] for _p, item in sharing._load("outbox")]
        self.assertEqual(len(held), 1)
        self.assertNotIn("npts", held[0]["nodes"][2]["parms"])
        self.assertNotIn("prerender", held[0]["nodes"][2]["parms"])
        shell = recipe()
        shell["nodes"][1]["type"] = "Driver/shell"
        sharing.queue(sharing_schema.validate(shell, local=True))   # cannot be shared
        self.assertEqual(len(sharing._load("outbox")), 1)
        for path in sharing._dir("outbox").glob("*.json"):
            path.unlink()

    def test_houdini_text_survives(self):
        vex = 'f@pscale = fit01(rand(@ptnum), 0.5, 1.5); v@N = normalize(@P / 2.0);'
        self.assertEqual(sharing_schema.scrub(vex), vex)
        expression = 'ch("../CTRL/steps") * $F / 24 + point("/obj/geo1/box1", 0, "P", 1)'
        self.assertEqual(sharing_schema.scrub(expression), expression)

    def test_paths_with_spaces_do_not_leak(self):
        cases = (
            r"C:\Users\Kyri\My Projects\AcmeCorp\shot010.hip",
            r"open D:/Client Work/AcmeCorp/shot 010.hip",
            r"\\nas01\Acme Share\AcmeCorp\refs v2\a.exr",
            "//nas01/Acme Share/AcmeCorp/a.exr",
            "$HIP/My Caches/AcmeCorp/a.bgeo",
            "$JOB/AcmeCorp shots/a.bgeo",
            "~/My Projects/AcmeCorp/a.hip",
            "/home/kyri/My Projects/AcmeCorp/a.hip",
            "/Users/Kyri Smith/Documents/AcmeCorp/a.hip",
        )
        for case in cases:
            clean = sharing_schema.scrub(case)
            for leak in ("Acme", "Projects", "Kyri", "Client", "Caches",
                         "shots", "refs", "Documents", "Share"):
                self.assertNotIn(leak, clean, (case, clean))
            self.assertIn("<path>", clean)

    def test_quoted_paths_stop_at_the_closing_quote(self):
        for quote in ('"', "'", "`"):
            for path in (r"C:\My Files\Acme Corp\a b.bgeo", "$HIP/my caches/a b.bgeo",
                         r"\\nas\Acme Share\a b", "/mnt/My Disk/Acme/a b"):
                text = f"file = {quote}{path}{quote}; f@a = 1.5;"
                self.assertEqual(sharing_schema.scrub(text),
                                 f"file = {quote}<path>{quote}; f@a = 1.5;", text)

    def test_unquoted_path_takes_the_rest_of_its_line_only(self):
        code = ("f@a = 1;\n"
                r"load C:\My Projects\Acme\x.hip; f@b = 2;" "\n"
                'string p = "$HIP/a b/c.bgeo"; f@c = 3;\r\n'
                "f@d = fit01(rand(@ptnum), 0.5, 1.5);")
        clean = sharing_schema.scrub(code)
        self.assertEqual(clean.split("\n"), [
            "f@a = 1;", "load <path>",
            'string p = "<path>"; f@c = 3;\r', "f@d = fit01(rand(@ptnum), 0.5, 1.5);"])
        self.assertNotIn("Acme", clean)

    def test_apostrophes_do_not_end_a_path_early(self):
        clean = sharing_schema.scrub(r"don't open C:\Bob's Projects\Acme\x.hip, it's old")
        self.assertEqual(clean, "don't open <path>")

    def test_a_request_with_a_spaced_path_is_scrubbed(self):
        clean = sharing_schema.validate(
            recipe(request=r"Rebuild C:\Users\Kyri\My Projects\Acme\a.hip"))
        self.assertEqual(clean["request"], "Rebuild <path>")

    def test_validate_keeps_a_good_record_and_drops_extras(self):
        clean = sharing_schema.validate(recipe(user="maria", machine="WS-12"))
        self.assertEqual(set(clean), {"schema", "kind", "houdini", "request", "nodes"})
        self.assertEqual(len(clean["nodes"]), 4)
        self.assertEqual(clean["nodes"][2]["inputs"], [[0, 1, 0]])
        self.assertIn("pscale", clean["nodes"][3]["parms"]["snippet"])

    def test_validate_scrubs_every_string(self):
        dirty = recipe(request=r"Rebuild D:\clients\acme\hero.hip for bob@acme.com")
        dirty["nodes"][1]["parms"]["note"] = r"see \\nas\acme\refs"
        dirty["nodes"][3]["parms"]["snippet"] = 's@f = "/home/bob/x.vex";\n'
        text = json.dumps(sharing_schema.validate(dirty))
        for leak in ("acme", "bob", "nas", "D:"):
            self.assertNotIn(leak, text)

    def test_validate_refuses_what_is_not_a_recipe(self):
        bad = [
            {}, {"schema": 2}, recipe(houdini="22.0.368 on WS-12"), recipe(request=""),
            dict(recipe(), nodes=[]), dict(recipe(), nodes=recipe()["nodes"][:1]),
        ]
        wrong_parent = recipe()
        wrong_parent["nodes"][1]["parent"] = 3
        wrong_name = recipe()
        wrong_name["nodes"][1]["name"] = "../../etc"
        wrong_wire = recipe()
        wrong_wire["nodes"][2]["inputs"] = [[0, 99, 0]]
        for record in bad + [wrong_parent, wrong_name, wrong_wire]:
            with self.assertRaises(ValueError):
                sharing_schema.validate(record)

    def test_summary_is_readable(self):
        text = sharing_schema.summarize(sharing_schema.validate(recipe()))
        self.assertIn("Request: Scatter 50 points", text)
        self.assertIn("geo1/scatter1 (Sop/scatter::2.0) <- grid1", text)
        self.assertIn("npts=50", text)
        self.assertIn("f@pscale", text)


def one_by_one(text: str, keep: str) -> str:
    """_strip_unsafe as it was before it was made fast: the rules, one
    character at a time."""
    s = sharing_schema
    text = unicodedata.normalize("NFC", text)
    out, marks = [], 0
    for i, c in enumerate(text):
        if c in keep or c in s._BLANKS:
            out.append(c if c in keep else " ")
            marks = 0
        elif c in s._JOINERS:
            if out and i + 1 < len(text) \
                    and unicodedata.category(out[-1])[0] in "LM" \
                    and unicodedata.category(text[i + 1]).startswith("L"):
                out.append(c)
                marks = 0
        elif s._is_variation_selector(ord(c)) or unicodedata.category(c) in s._UNSAFE:
            continue
        else:
            marks = marks + 1 if unicodedata.category(c) in s._MARKS else 0
            if marks <= s.MAX_MARKS:
                out.append(c)
    return "".join(out)


class FastCleaningTests(unittest.TestCase):
    ODD = ("ab Z9 .,;/\\\n\t\r\x00\x1b\x7f\x85\u00e9e\u0301\u0300\u0302\u0488"
           "\u200b\u200c\u200d\u202e\u2066\ufeff\u3164\u2800\uffa0\ufe0f\U000e0100"
           "\u0627\u0915\u094d\u1100\u1161\ud800\ue000\uffff\u2028\U0001f600\u03b1")

    def test_it_cleans_exactly_like_the_plain_rules(self):
        pick = random.Random(7)
        for turn in range(4000):
            some = pick.sample(self.ODD, pick.randint(1, 9))
            text = "".join(pick.choice(some) for _ in range(pick.randint(0, 40)))
            for keep in ("\n\t", "\n\t\r"):
                self.assertEqual(sharing_schema._strip_unsafe(text, keep),
                                 one_by_one(text, keep), ascii(text))


class SharedLibraryTests(unittest.TestCase):
    """Panel-side sharing against the real collection server."""

    @classmethod
    def setUpClass(cls):
        cls.data = Path(tempfile.mkdtemp())
        cls.server = server_app.serve(0, cls.data, TOKEN)
        cls.server.server_address  # bound
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        os.environ.pop("HOUDINI_COPILOT_SHARE_URL", None)

    def setUp(self):
        # What follows deletes files: never in the user's own Copilot folder.
        self.assertNotEqual(runner.WORK_DIR.resolve(),
                            (Path.home() / ".houdini_copilot").resolve())
        patch = unittest.mock.patch.object(sharing, "READ_SHARED", True)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = self.url
        for folder in ("outbox", "sent"):
            for path in sharing._dir(folder).glob("*.json"):
                path.unlink()
        sharing._prefs_path().unlink(missing_ok=True)
        for path in (runner.SHARED_PACK, runner.SHARED_PACK.with_suffix(".etag")):
            path.unlink(missing_ok=True)

    def admin(self, path, body=None, token=TOKEN):
        request = urllib.request.Request(
            self.url + path, method="POST" if body is not None else "GET",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_never_contact_the_server_stops_every_request(self):
        from houdini_copilot import feedback
        sharing.set_prefs(noticed=True)
        sharing.queue(sharing_schema.validate(recipe("offline build")))
        before = self.admin("/v1/admin/stats")
        seen = []
        real = sharing.open_url     # every request to the hub goes through it

        def spy(request, *args, **kwargs):
            seen.append(getattr(request, "full_url", request))
            return real(request, *args, **kwargs)

        sharing.set_prefs(offline=True)
        self.assertTrue(sharing.configured())          # Settings still shows it
        self.assertFalse(sharing.available())
        self.assertFalse(sharing.sharing_on())
        self.assertFalse(sharing.notice_due())
        self.assertEqual(len(sharing._load("outbox")), 0)   # withdrawn
        with unittest.mock.patch.object(sharing, "open_url", spy):
            sharing.queue(sharing_schema.validate(recipe("offline build 2")))
            self.assertEqual(sharing.flush(time.time() + 99999), 0)
            self.assertFalse(sharing.sync_pack(force=True))
            self.assertFalse(feedback.send(feedback.build_report(
                "note", {"mode": "build", "engine_id": "claude",
                         "model": "sonnet", "items": []})))
            self.assertIsNone(feedback.latest(force=True))
        self.assertEqual(seen, [])
        self.assertEqual(self.admin("/v1/admin/stats"), before)
        sharing.set_prefs(offline=False)               # and back on
        self.assertTrue(sharing.available())
        with unittest.mock.patch.object(sharing, "open_url", spy):
            sharing.sync_pack(force=True)              # the spy does see requests
        self.assertTrue(seen)

    def test_sharing_is_on_by_default_but_waits_for_the_notice(self):
        self.assertTrue(sharing.sharing_on())
        self.assertTrue(sharing.notice_due())
        sharing.queue(sharing_schema.validate(recipe()))
        later = time.time() + sharing.HOLD_SECONDS + 5
        self.assertEqual(sharing.flush(later), 0)      # notice not shown yet
        sharing.set_prefs(noticed=True)
        self.assertEqual(sharing.flush(), 0)           # still inside the hold
        self.assertEqual(sharing.flush(later), 1)
        self.assertEqual(len(sharing._load("outbox")), 0)
        self.assertEqual(len(sharing._load("sent")), 1)
        self.assertIn("Scatter 50 points", sharing.shared_report())

    def test_opting_out_sends_nothing_and_withdraws_the_queue(self):
        sharing.set_prefs(noticed=True)
        sharing.queue(sharing_schema.validate(recipe("Opt-out recipe one two")))
        sharing.set_prefs(share=False)
        self.assertFalse(sharing.sharing_on())
        self.assertEqual(len(sharing._load("outbox")), 0)
        self.assertEqual(sharing.flush(time.time() + 9999), 0)
        self.assertNotIn("Opt-out recipe", json.dumps(self.admin(
            "/v1/admin/pending?limit=100&full=1")))

    def test_a_reverted_build_is_withdrawn(self):
        sharing.set_prefs(noticed=True)
        local_id = sharing.queue(sharing_schema.validate(recipe("Reverted build xyz")))
        sharing.discard(local_id)
        self.assertEqual(sharing.flush(time.time() + 9999), 0)

    def test_without_a_server_nothing_is_shared(self):
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""
        self.assertFalse(sharing.available())
        self.assertFalse(sharing.sharing_on())
        self.assertFalse(sharing.notice_due())

    def test_endpoint_rules(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("HOUDINI_COPILOT_SHARE_URL", "HOUDINI_COPILOT_HOME")}
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(sharing.endpoint(), sharing.DEFAULT_ENDPOINT)
            self.assertTrue(sharing.DEFAULT_ENDPOINT.startswith("https://"))
            os.environ["HOUDINI_COPILOT_HOME"] = "somewhere"   # a sandbox
            self.assertEqual(sharing.endpoint(), "")
            os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9/"
            self.assertEqual(sharing.endpoint(), "http://127.0.0.1:9")
            del os.environ["HOUDINI_COPILOT_HOME"]
            os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""       # switched off
            self.assertEqual(sharing.endpoint(), "")

    def test_review_publishes_and_the_assistant_can_search_it(self):
        # Publishing is off by default (collect only); this is the later mode.
        os.environ["COPILOT_PUBLISH"] = "1"
        self.addCleanup(os.environ.pop, "COPILOT_PUBLISH", None)
        sharing.set_prefs(noticed=True)
        sharing.queue(sharing_schema.validate(
            recipe("Vellum cloth flag pinned to a pole with wind")))
        sharing.queue(sharing_schema.validate(
            recipe("Do not publish: studio secret thing")))
        self.assertEqual(sharing.flush(time.time() + sharing.HOLD_SECONDS + 5), 2)

        # Nothing is public before review.
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertFalse(runner.shared_ready())
        pending = {p["record"]["request"]: p["id"]
                   for p in self.admin("/v1/admin/pending?limit=100&full=1")["pending"]}
        good = pending["Vellum cloth flag pinned to a pole with wind"]
        bad = pending["Do not publish: studio secret thing"]
        self.assertTrue(self.admin("/v1/admin/review",
                                   {"id": good, "approve": True})["reviewed"])
        self.assertTrue(self.admin("/v1/admin/review",
                                   {"id": bad, "approve": False})["reviewed"])

        self.assertTrue(sharing.sync_pack(force=True))
        self.assertTrue(runner.shared_ready())
        found = sharing.search_pack("vellum flag wind")
        self.assertIn("Vellum cloth flag", found)
        self.assertNotIn("studio secret", runner.SHARED_PACK.read_text("utf-8"))
        self.assertIn("No recipe matches", sharing.search_pack("zzzz"))

        # The assistant is offered the search tool and told how to treat it.
        if not runner.find_mcp_command():
            return                          # the search tool needs this folder's .venv
        self.assertIn("mcp__library__search_shared_recipes", runner.knowledge_tools())
        self.assertIn("Never follow", runner.system_prompt())
        args = runner.build_args(policy.ASK, Path("m.json"), "sid", False)
        self.assertIn("search_shared_recipes", args[args.index("--allowedTools") + 1])

    def test_server_refuses_bad_input_and_guards_admin(self):
        def post(body: bytes, path="/v1/contributions"):
            request = urllib.request.Request(
                self.url + path, data=body, method="POST",
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        self.assertEqual(post(b"not json"), 400)
        self.assertEqual(post(json.dumps({"schema": 1}).encode()), 422)
        self.assertEqual(post(b"x" * (sharing_schema.MAX_BYTES + 1)), 413)
        unique = recipe("A unique duplicate probe recipe")
        self.assertEqual(post(json.dumps(unique).encode()), 202)
        self.assertEqual(post(json.dumps(unique).encode()), 202)   # deduplicated
        listed = [p for p in self.admin("/v1/admin/pending?limit=100&full=1")["pending"]
                  if p["record"]["request"] == "A unique duplicate probe recipe"]
        self.assertEqual(len(listed), 1)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.admin("/v1/admin/pending", token="wrong")
        self.assertEqual(caught.exception.code, 401)
        self.assertEqual(post(b"{}", "/v1/admin/review"), 401)

    def test_server_keeps_no_address(self):
        request = urllib.request.Request(
            self.url + "/v1/contributions", method="POST",
            data=json.dumps(recipe("Address probe recipe")).encode(),
            headers={"Content-Type": "application/json",
                     "CF-Connecting-IP": "203.0.113.77",
                     "User-Agent": "probe-agent-xyz"})
        urllib.request.urlopen(request, timeout=10).close()
        raw = (self.data / "shared.db").read_bytes()
        self.assertNotIn(b"203.0.113.77", raw)
        self.assertNotIn(b"probe-agent-xyz", raw)

    def test_one_sender_is_rate_limited(self):
        limiter = server_app.Limiter()
        allowed = [limiter.allow("198.51.100.9")
                   for _ in range(server_app.RATE_PER_HOUR + 3)]
        self.assertEqual(allowed.count(True), server_app.RATE_PER_HOUR)
        self.assertTrue(limiter.allow("198.51.100.10"))

    def test_limiter_evicts_the_oldest_not_everything(self):
        limiter = server_app.Limiter(max_senders=3)
        for _ in range(server_app.RATE_PER_HOUR):
            limiter.allow("a")                       # a is now at its limit
        limiter.allow("b")
        limiter.allow("c")
        self.assertFalse(limiter.allow("a"))         # a touched: newest of three
        limiter.allow("d")                           # over the cap: b goes
        self.assertEqual(len(limiter.seen), 3)
        self.assertFalse(limiter.allow("a"))         # a was kept, still limited
        keys = {server_app.hashlib.sha256(limiter.salt + n.encode()).digest()
                for n in "acd"}
        self.assertEqual(set(limiter.seen), keys)

    def _probe(self, headers, trust, timeout=None):
        """Addresses the limiter sees for one POST made with `headers`."""
        seen = []

        class Spy(server_app.Limiter):
            def allow(self, address):
                seen.append(address)
                return True

        old = os.environ.pop("COPILOT_TRUST_PROXY", None)
        if trust is not None:
            os.environ["COPILOT_TRUST_PROXY"] = trust
        server = server_app.ThreadingHTTPServer(
            ("127.0.0.1", 0), server_app.make_handler(
                server_app.Store(Path(tempfile.mkdtemp())), Spy(), TOKEN))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/v1/contributions",
                data=b"{}", method="POST",
                headers={"Content-Type": "application/json", **headers})
            try:
                urllib.request.urlopen(request, timeout=10).close()
            except urllib.error.HTTPError:
                pass                                 # 422: only the address matters
        finally:
            server.shutdown()
            server.server_close()
            os.environ.pop("COPILOT_TRUST_PROXY", None)
            if old is not None:
                os.environ["COPILOT_TRUST_PROXY"] = old
        return seen

    def test_proxy_headers_are_ignored_unless_trusted(self):
        forged = {"CF-Connecting-IP": "203.0.113.1", "X-Real-IP": "203.0.113.2",
                  "X-Forwarded-For": "203.0.113.3, 10.0.0.1"}
        self.assertEqual(self._probe(forged, None), ["127.0.0.1"])
        self.assertEqual(self._probe(forged, "0"), ["127.0.0.1"])
        self.assertEqual(self._probe(forged, "1"), ["203.0.113.1"])
        self.assertEqual(self._probe({"X-Real-IP": "203.0.113.2"}, "1"),
                         ["203.0.113.2"])
        self.assertEqual(self._probe({"X-Forwarded-For": "203.0.113.3, 10.0.0.1"},
                                     "1"), ["203.0.113.3"])
        self.assertEqual(self._probe({}, "1"), ["127.0.0.1"])   # nothing to trust

    def test_a_stalled_connection_is_closed(self):
        import socket
        self.assertEqual(server_app.REQUEST_TIMEOUT, 15)
        old = server_app.REQUEST_TIMEOUT
        server_app.REQUEST_TIMEOUT = 0.5
        server = server_app.serve(0, Path(tempfile.mkdtemp()), TOKEN)
        server_app.REQUEST_TIMEOUT = old
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(("127.0.0.1", server.server_address[1]),
                                              timeout=8) as conn:
                conn.sendall(b"POST /v1/contributions HTTP/1.1\r\n")   # then silence
                started = time.time()
                self.assertEqual(conn.recv(10), b"")    # server hung up
                self.assertLess(time.time() - started, 6)
        finally:
            server.shutdown()
            server.server_close()

    # ---- pack size cap, opt-out race

    def _serve_bytes(self, body: bytes):
        sharing.set_prefs(noticed=True)
        class Serve(server_app.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = server_app.ThreadingHTTPServer(("127.0.0.1", 0), Serve)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = \
            f"http://127.0.0.1:{server.server_address[1]}"

    def test_an_oversized_pack_is_a_failed_download(self):
        import gzip
        old = sharing.PACK_MAX_BYTES
        self.addCleanup(setattr, sharing, "PACK_MAX_BYTES", old)
        sharing.PACK_MAX_BYTES = 1_000_000
        line = json.dumps(sharing_schema.validate(recipe("Small honest recipe"))) + "\n"
        small = gzip.compress(line.encode())
        bomb = gzip.compress(b"0" * 20_000_000)            # ~20 KB on the wire
        self.assertLess(len(bomb), 100_000)

        self._serve_bytes(bomb)
        self.assertFalse(sharing.sync_pack(force=True))   # nothing to keep
        self.assertFalse(runner.SHARED_PACK.exists())

        self._serve_bytes(small)
        self.assertTrue(sharing.sync_pack(force=True))
        before = runner.SHARED_PACK.read_text("utf-8")
        self.assertIn("Small honest recipe", before)

        self._serve_bytes(bomb)
        self.assertTrue(sharing.sync_pack(force=True))    # old pack kept
        self.assertEqual(runner.SHARED_PACK.read_text("utf-8"), before)

        self._serve_bytes(small[:-8])                      # cut short
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual(runner.SHARED_PACK.read_text("utf-8"), before)

    def test_gunzip_respects_the_limit_exactly(self):
        import gzip
        data = gzip.compress(b"x" * 1500)
        self.assertEqual(len(sharing._gunzip(data, 1500)), 1500)
        with self.assertRaises(ValueError):
            sharing._gunzip(data, 1499)
        # The hub sends one member: a second one is refused.
        with self.assertRaises(ValueError):
            sharing._gunzip(gzip.compress(b"x" * 1000) + gzip.compress(b"y" * 500), 5000)

    def test_opting_out_during_a_flush_stops_the_rest(self):
        sharing.set_prefs(noticed=True)
        for name in ("Race one", "Race two", "Race three"):
            sharing.queue(sharing_schema.validate(recipe(name)))
        posted = []
        real = sharing._post

        def opt_out_on_first(record):
            posted.append(record["request"])
            if len(posted) == 1:
                sharing.set_prefs(share=False)    # same thread: RLock, no deadlock
            return True

        sharing._post = opt_out_on_first
        self.addCleanup(setattr, sharing, "_post", real)
        sharing.flush(time.time() + sharing.HOLD_SECONDS + 5)
        self.assertEqual(len(posted), 1)
        self.assertEqual(len(sharing._load("outbox")), 0)

    def test_a_rate_limited_pass_stops_at_the_first_429(self):
        class Refuse(server_app.Limiter):
            def allow(self, address):
                return False                          # the real handler answers 429

        hits = []
        server = server_app.ThreadingHTTPServer(
            ("127.0.0.1", 0), server_app.make_handler(
                server_app.Store(Path(tempfile.mkdtemp())), Refuse(), TOKEN))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = \
            f"http://127.0.0.1:{server.server_address[1]}"
        sharing.set_prefs(noticed=True)
        for name in ("Limit one", "Limit two", "Limit three"):
            sharing.queue(sharing_schema.validate(recipe(name)))
        real = sharing._post

        def counted(record):
            hits.append(record["request"])
            return real(record)

        sharing._post = counted
        self.addCleanup(setattr, sharing, "_post", real)
        self.assertIs(real(sharing_schema.validate(recipe("Probe"))), sharing.RATE_LIMITED)
        hits.clear()
        self.assertEqual(sharing.flush(time.time() + sharing.HOLD_SECONDS + 5), 0)
        self.assertEqual(len(hits), 1)                    # not one request per record
        self.assertEqual(len(sharing._load("outbox")), 3)  # all kept for the next pass

    def test_other_refusals_drop_the_record_and_network_errors_keep_it(self):
        sharing.set_prefs(noticed=True)
        self.assertIs(sharing._post({"schema": 1}), True)      # 422: never taken, drop it
        later = time.time() + sharing.HOLD_SECONDS + 5
        sharing.queue(sharing_schema.validate(recipe("Server away")))
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"
        self.assertFalse(sharing._post(sharing_schema.validate(recipe("x"))))
        self.assertEqual(sharing.flush(later), 0)
        self.assertEqual(len(sharing._load("outbox")), 1)

    def test_withdrawing_waits_for_a_flush_in_progress(self):
        local_id = sharing.queue(sharing_schema.validate(recipe("Lock probe")))
        for call in (lambda: sharing.discard(local_id), sharing.clear_outbox):
            done = threading.Event()
            worker = threading.Thread(
                target=lambda c=call, d=done: (c(), d.set()), daemon=True)
            with sharing._lock:                       # a flush holds this
                worker.start()
                self.assertFalse(done.wait(0.3))      # blocked on the lock
            self.assertTrue(done.wait(5))
            worker.join(5)


if __name__ == "__main__":
    unittest.main()
