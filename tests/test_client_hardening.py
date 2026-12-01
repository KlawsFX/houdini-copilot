"""The client side of the hub connection: what it sends, keeps, follows and
how long it works. Only a stand-in server on 127.0.0.1 is ever contacted.

Run:  .venv/Scripts/python.exe -m unittest tests.test_client_hardening
"""

from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import feedback, runner, sharing, sharing_schema  # noqa: E402


TAG = '"%s"' % ("ab12" * 8)      # the shape the server sends: 32 hex digits


def record(request="Scatter points on a grid", nodes=2):
    out = [{"name": "geo1", "type": "Object/geo", "parent": -1,
            "inputs": [], "parms": {}, "flags": []}]
    for i in range(1, nodes):
        out.append({"name": f"grid{i}", "type": "Sop/grid", "parent": 0,
                    "inputs": [], "parms": {"sizex": 4}, "flags": []})
    return {"schema": 1, "kind": "build", "houdini": "22.0",
            "request": request, "nodes": out}


class Stand:
    """A tiny server: `behave(handler, method)` answers every request, and
    every request is noted in `.seen` as (method, path, headers, body)."""

    def __init__(self, behave):
        self.seen, outer = [], self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.seen.append((self.command, self.path, dict(self.headers), body))
                try:
                    behave(self, self.command)
                except (BrokenPipeError, ConnectionError, OSError):
                    pass

            do_GET = do_POST = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def reply(handler, status=200, body=b"", headers=()):
    handler.send_response(status)
    for key, value in headers:
        handler.send_header(key, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.pack = self.home / "shared" / "pack.jsonl"
        for patch in (mock.patch.object(runner, "WORK_DIR", self.home),
                      mock.patch.object(sharing, "READ_SHARED", True),
                      mock.patch.object(sharing, "pack_path", lambda: self.pack)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.environ.pop, "HOUDINI_COPILOT_SHARE_URL", None)
        sharing.set_prefs(noticed=True)    # the first-run notice has been shown

    def stand(self, behave):
        stand = Stand(behave)
        self.addCleanup(stand.stop)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = stand.url
        return stand

    def write_pack(self, lines, stamped=True):
        self.pack.parent.mkdir(parents=True, exist_ok=True)
        self.pack.write_text(
            "".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        if stamped:
            sharing._stamp_path(self.pack).write_text(sharing._rules(), encoding="utf-8")

    def wait_checked(self, seconds=15):
        """The background re-check of a stale pack has finished."""
        end = time.monotonic() + seconds
        while sharing._checking() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertFalse(sharing._checking())

    def pack_lines(self):
        return [json.loads(x) for x in
                self.pack.read_text(encoding="utf-8").splitlines() if x.strip()]


# ------------------------------------------------------------------ 1: flush

class FlushChecksAgain(Base):
    def test_old_records_are_checked_before_they_are_sent(self):
        stand = self.stand(lambda h, m: reply(h, 200, b"{}"))
        sharing.set_prefs(noticed=True)
        outbox = sharing._dir("outbox")
        outbox.mkdir(parents=True)
        good = record("good one")
        dirty = record("dirty one")
        dirty["nodes"][1]["parms"] = {"snippet": {"expr": "hou.node('/obj/x')", "python": True},
                                      "sizex": 4}
        dirty["surprise"] = "extra key"
        broken = {"schema": 1, "kind": "build", "houdini": "22.0",
                  "request": "broken one", "nodes": [{"name": "only"}]}
        for name, item in (("a", good), ("b", dirty), ("c", broken)):
            (outbox / f"{name}.json").write_text(
                json.dumps({"queued": 1, "record": item}), encoding="utf-8")
            time.sleep(0.02)
        (outbox / "d.json").write_text(json.dumps({"queued": 1}), encoding="utf-8")
        self.assertEqual(sharing.flush(time.time() + 99999), 2)
        posted = [json.loads(s[3]) for s in stand.seen if s[0] == "POST"]
        self.assertEqual([p["request"] for p in posted], ["good one", "dirty one"])
        self.assertNotIn("surprise", posted[1])
        self.assertNotIn("python", json.dumps(posted[1]))
        self.assertEqual(list(outbox.glob("*.json")), [])        # c and d deleted
        sent = sharing._load("sent")
        self.assertEqual(len(sent), 2)
        self.assertNotIn("surprise", json.dumps([s[1] for s in sent]))


# ------------------------------------------------------------- 2: rules stamp

class PackRules(Base):
    def test_a_pack_from_older_rules_is_checked_once_before_search(self):
        bad = record("zorblax scatter", nodes=1)       # one node: not a recipe
        self.write_pack([bad, record("scatter grid fine")], stamped=False)
        self.assertNotIn("scatter grid fine", sharing.search_pack("scatter", path=self.pack))
        self.wait_checked()
        self.assertEqual(sharing.search_pack("zorblax", path=self.pack),
                         "No recipe matches: zorblax")
        self.assertIn("scatter grid fine", sharing.search_pack("scatter", path=self.pack))
        self.assertEqual([r["request"] for r in self.pack_lines()], ["scatter grid fine"])
        self.assertTrue(sharing._stamp_current(self.pack))

    def test_a_new_rules_version_checks_the_pack_again(self):
        self.write_pack([record("alpha grid")])
        self.assertIn("alpha", sharing.search_pack("alpha", path=self.pack))
        with mock.patch.object(sharing_schema, "RULES", 99, create=True):
            self.assertFalse(sharing._stamp_current(self.pack))
            real = sharing_schema.validate
            seen = []

            def strict(rec, *args, **kwargs):
                seen.append(rec["request"])
                raise ValueError("no longer allowed")

            with mock.patch.object(sharing_schema, "validate", strict):
                self.assertNotIn("alpha", sharing.search_pack("alpha", path=self.pack))
                self.wait_checked()
                self.assertEqual(sharing.search_pack("alpha", path=self.pack),
                                 "No recipe matches: alpha")
            self.assertEqual(seen, ["alpha grid"])
            self.assertTrue(sharing._stamp_current(self.pack))
            self.assertEqual(self.pack_lines(), [])
        self.assertIs(sharing_schema.validate, real)

    def test_search_never_reads_a_pack_it_could_not_check(self):
        self.write_pack([record("alpha grid")], stamped=False)
        with mock.patch.object(sharing, "_write_atomic", side_effect=OSError("disk")):
            for _ in range(2):
                self.assertNotIn("alpha", sharing.search_pack("alpha", path=self.pack))
                self.wait_checked()
        self.assertFalse(sharing._stamp_current(self.pack))

    def test_a_stale_stamp_means_no_if_none_match(self):
        body = json.dumps(record("fresh grid")).encode() + b"\n"
        stand = self.stand(lambda h, m: reply(h, 200, body, [("ETag", TAG)]))
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertNotIn("If-None-Match", stand.seen[-1][2])
        self.assertTrue(sharing._stamp_current(self.pack))
        sharing.sync_pack(force=True)
        self.assertEqual(stand.seen[-1][2].get("If-None-Match"), TAG)
        sharing._stamp_path(self.pack).write_text("0", encoding="utf-8")   # old rules
        sharing.sync_pack(force=True)
        self.assertNotIn("If-None-Match", stand.seen[-1][2])
        self.assertTrue(sharing._stamp_current(self.pack))

    def test_a_304_keeps_the_pack_and_its_stamp(self):
        stand = self.stand(lambda h, m: reply(h, 304))
        self.write_pack([record("kept grid")])
        sharing.pack_path().with_suffix(".etag").write_text(TAG)
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual(stand.seen[-1][2].get("If-None-Match"), TAG)
        self.assertIn("kept grid", sharing.search_pack("kept", path=self.pack))


# ------------------------------------------------ 3: time, size, redirects

class PackBounds(Base):
    def test_a_trickling_server_is_given_up_on_and_the_old_pack_kept(self):
        def drip(handler, _method):
            handler.send_response(200)
            handler.send_header("Content-Length", "100000")
            handler.end_headers()
            for _ in range(100):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                time.sleep(0.2)

        self.stand(drip)
        self.write_pack([record("old grid")])
        started = time.monotonic()
        with mock.patch.object(sharing, "PACK_DEADLINE", 1.0):
            self.assertTrue(sharing.sync_pack(force=True))
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual([r["request"] for r in self.pack_lines()], ["old grid"])

    def test_only_one_sync_runs_at_a_time(self):
        release = threading.Event()

        def slow(handler, _method):
            release.wait(10)
            reply(handler, 200, b"")

        stand = self.stand(slow)
        self.write_pack([record("old grid")])
        first = threading.Thread(target=sharing.sync_pack, args=(True,))
        first.start()
        for _ in range(100):
            if stand.seen:
                break
            time.sleep(0.05)
        started = time.monotonic()
        self.assertTrue(sharing.sync_pack(force=True))      # answers at once
        self.assertLess(time.monotonic() - started, 1)
        release.set()
        first.join(10)
        self.assertEqual(len(stand.seen), 1)

    def test_records_and_scan_and_file_size_are_capped(self):
        lines = b"".join(json.dumps(record(f"grid number {i}")).encode() + b"\n"
                         for i in range(300))
        self.stand(lambda h, m: reply(h, 200, lines))
        with mock.patch.object(sharing, "MAX_RECORDS", 40):
            self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual(len(self.pack_lines()), 40)
        junk = b"garbage\n" * 500 + lines
        self.stand(lambda h, m: reply(h, 200, junk))
        with mock.patch.object(sharing, "MAX_SCAN", 100):
            sharing.sync_pack(force=True)              # nothing valid in the first 100
        self.assertEqual(len(self.pack_lines()), 40)   # old pack kept
        self.stand(lambda h, m: reply(h, 200, lines))
        with mock.patch.object(sharing, "PACK_FILE_MAX", 5000):
            sharing.sync_pack(force=True)
        size = self.pack.stat().st_size
        self.assertLessEqual(size, 5000)
        self.assertGreater(size, 0)

    def test_a_gzipped_pack_is_read(self):
        body = gzip.compress(json.dumps(record("zipped grid")).encode())
        self.stand(lambda h, m: reply(h, 200, body, [("Content-Encoding", "gzip")]))
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual([r["request"] for r in self.pack_lines()], ["zipped grid"])

    def test_search_is_quick_on_a_full_pack_and_summarises_only_the_best(self):
        lines = [record(f"scatter points number {i} on a grid", nodes=3)
                 for i in range(sharing.MAX_RECORDS)]
        self.write_pack(lines)
        calls = []
        real = sharing_schema.summarize

        def counting(rec, *args, **kwargs):
            calls.append(1)
            return real(rec, *args, **kwargs)

        started = time.monotonic()
        with mock.patch.object(sharing_schema, "summarize", counting):
            found = sharing.search_pack("scatter grid points", limit=3, path=self.pack)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3, f"search took {elapsed:.2f}s")
        self.assertEqual(len(calls), 3)
        self.assertEqual(found.count("Recipe "), 3)

    def test_search_stops_at_the_record_cap(self):
        self.write_pack([record("filler grid")] * 30 + [record("needle special")])
        with mock.patch.object(sharing, "MAX_RECORDS", 30):
            self.assertIn("No recipe matches", sharing.search_pack("needle", path=self.pack))
        self.assertIn("needle", sharing.search_pack("needle", path=self.pack))


class Redirects(Base):
    def other_site(self):
        hit = Stand(lambda h, m: reply(h, 200, json.dumps(record("from elsewhere")).encode()))
        self.addCleanup(hit.stop)
        return hit

    def test_no_request_to_the_hub_follows_a_redirect_to_another_host(self):
        other = self.other_site()
        away = f"http://localhost:{other.server.server_address[1]}/x"
        self.stand(lambda h, m: reply(h, 302, b"", [("Location", away)]))
        sharing.set_prefs(noticed=True)
        sharing.queue(record("redirected build"))
        self.assertEqual(sharing.flush(time.time() + 99999), 0)        # post
        self.assertEqual(len(sharing._load("outbox")), 1)              # kept
        self.assertFalse(sharing.sync_pack(force=True))                # pack
        self.assertFalse(feedback.send({"note": "x"}))                 # feedback
        self.assertIsNone(feedback.latest(force=True))                 # version
        self.assertEqual(other.seen, [])

    def test_another_scheme_is_refused_too(self):
        self.stand(lambda h, m: reply(h, 301, b"", [("Location", "ftp://127.0.0.1/pack")]))
        self.assertFalse(sharing.sync_pack(force=True))
        self.assertIsNone(feedback.latest(force=True))

    def test_a_plain_same_host_redirect_is_followed(self):
        body = json.dumps(record("moved grid")).encode()

        def behave(handler, _method):
            if handler.path == "/v1/pack":
                reply(handler, 301, b"", [("Location", "/v1/pack2")])
            else:
                reply(handler, 200, body)

        self.stand(behave)
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual([r["request"] for r in self.pack_lines()], ["moved grid"])


# ------------------------------------------------- 4: deadlines, no lock held

def stall(release):
    """A server that never answers: it holds the connection until released."""
    def behave(handler, _method):
        release.wait(60)
    return behave


def trickle_headers(release):
    """A server that sends one header line every 0.2 s, never finishing."""
    def behave(handler, _method):
        handler.wfile.write(b"HTTP/1.1 200 OK\r\n")
        handler.wfile.flush()
        for i in range(300):
            if release.is_set():
                return
            handler.wfile.write(f"X-Slow-{i}: x\r\n".encode())
            handler.wfile.flush()
            time.sleep(0.2)
    return behave


class Deadlines(Base):
    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def timed(self, call):
        started = time.monotonic()
        try:
            return call()
        finally:
            self.last = time.monotonic() - started

    def test_a_stalled_flush_does_not_block_discard_or_opt_out(self):
        stand = self.stand(stall(self.release))
        sharing.set_prefs(noticed=True)
        first = sharing.queue(record("first build"))
        second = sharing.queue(record("second build"))
        result = {}
        with mock.patch.object(sharing, "TIMEOUT", 2.0):
            thread = threading.Thread(
                target=lambda: result.update(
                    sent=self.timed(lambda: sharing.flush(time.time() + 99999))))
            thread.start()
            for _ in range(100):
                if stand.seen:
                    break
                time.sleep(0.05)
            self.assertTrue(stand.seen)                  # the post is in flight
            self.timed(lambda: sharing.discard(second))
            self.assertLess(self.last, 1)
            self.timed(lambda: sharing.set_prefs(share=False))
            self.assertLess(self.last, 1)
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(result["sent"], 0)
        self.assertEqual(sharing._load("sent"), [])
        self.assertEqual(sharing._load("outbox"), [])
        self.assertEqual(len(stand.seen), 1)             # nothing was retried

    def test_flush_returns_by_its_deadline(self):
        self.stand(stall(self.release))
        sharing.queue(record("a build"))
        with mock.patch.object(sharing, "TIMEOUT", 1.0):
            self.assertEqual(self.timed(lambda: sharing.flush(time.time() + 99999)), 0)
        self.assertLess(self.last, 4)
        self.assertEqual(len(sharing._load("outbox")), 1)       # kept for later

    def test_a_trickle_of_header_lines_is_cut_at_the_deadline(self):
        self.stand(trickle_headers(self.release))
        sharing.queue(record("a build"))
        with mock.patch.object(sharing, "TIMEOUT", 1.0):
            self.timed(lambda: sharing.flush(time.time() + 99999))
            self.assertLess(self.last, 4)
        with mock.patch.object(sharing, "PACK_DEADLINE", 1.0):
            self.write_pack([record("old grid")])
            self.assertTrue(self.timed(lambda: sharing.sync_pack(force=True)))
            self.assertLess(self.last, 4)
        self.assertEqual([r["request"] for r in self.pack_lines()], ["old grid"])
        with mock.patch.object(feedback, "TIMEOUT", 1.0):
            self.assertIsNone(self.timed(lambda: feedback.latest(force=True)))
            self.assertLess(self.last, 4)
        with mock.patch.object(sharing, "TIMEOUT", 1.0):
            self.assertFalse(self.timed(lambda: feedback.send({"note": "x"})))
            self.assertLess(self.last, 4)

    def test_open_url_raises_an_oserror_at_the_deadline(self):
        stand = self.stand(stall(self.release))
        request = sharing.urllib.request.Request(stand.url + "/v1/version")
        with self.assertRaises(OSError):
            self.timed(lambda: sharing.open_url(request, timeout=1.0))
        self.assertLess(self.last, 3)

    def test_a_discard_during_the_post_wins(self):
        arrived, go = threading.Event(), threading.Event()

        def slow(handler, _method):
            arrived.set()
            go.wait(10)
            reply(handler, 200, b"{}")

        self.stand(slow)
        sharing.set_prefs(noticed=True)
        local_id = sharing.queue(record("withdrawn build"))
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(sent=sharing.flush(time.time() + 99999)))
        thread.start()
        self.assertTrue(arrived.wait(5))
        sharing.discard(local_id)
        go.set()
        thread.join(10)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(sharing._load("sent"), [])
        self.assertEqual(sharing._load("outbox"), [])

    def test_an_opt_out_during_the_post_wins_and_a_normal_post_is_recorded(self):
        arrived, go = threading.Event(), threading.Event()
        gate = {"wait": True}

        def slow(handler, _method):
            if gate["wait"]:
                arrived.set()
                go.wait(10)
            reply(handler, 200, b"{}")

        self.stand(slow)
        sharing.set_prefs(noticed=True)
        sharing.queue(record("opted out build"))
        thread = threading.Thread(target=lambda: sharing.flush(time.time() + 99999))
        thread.start()
        self.assertTrue(arrived.wait(5))
        sharing.set_prefs(share=False)
        go.set()
        thread.join(10)
        self.assertEqual(sharing._load("sent"), [])
        sharing.set_prefs(share=True)
        gate["wait"] = False
        sharing.queue(record("kept build"))
        self.assertEqual(sharing.flush(time.time() + 99999), 1)
        self.assertEqual(len(sharing._load("sent")), 1)

    def test_two_flushes_never_post_the_same_record_twice(self):
        arrived, go = threading.Event(), threading.Event()

        def slow(handler, _method):
            arrived.set()
            go.wait(10)
            reply(handler, 200, b"{}")

        stand = self.stand(slow)
        sharing.queue(record("only build"))
        thread = threading.Thread(target=lambda: sharing.flush(time.time() + 99999))
        thread.start()
        self.assertTrue(arrived.wait(5))
        self.assertEqual(sharing.flush(time.time() + 99999), 0)
        go.set()
        thread.join(10)
        self.assertEqual(len([s for s in stand.seen if s[0] == "POST"]), 1)


# ------------------------------------------------------------ 5: gzip members

def members(count):
    return gzip.compress(b"", mtime=0) * count


class OneGzipMember(Base):
    def test_many_members_are_refused_quickly(self):
        data = members(80000)
        started = time.monotonic()
        with self.assertRaises(ValueError):
            sharing._gunzip(data, sharing.PACK_MAX_BYTES)
        self.assertLess(time.monotonic() - started, 1)

    def test_a_second_member_is_refused_a_single_one_is_fine(self):
        one = gzip.compress(b"a line\n" * 10)
        self.assertEqual(sharing._gunzip(one, 1000), b"a line\n" * 10)
        with self.assertRaises(ValueError):
            sharing._gunzip(one + one, 1000)
        with self.assertRaises(ValueError):
            sharing._gunzip(one + b"trailing junk", 1000)
        with self.assertRaises(ValueError):
            sharing._gunzip(one[:-5], 1000)
        with self.assertRaises(ValueError):
            sharing._gunzip(b"", 1000)

    def test_a_bomb_is_refused_and_the_deadline_is_checked_in_the_loop(self):
        bomb = gzip.compress(b"0" * 50_000_000)
        with self.assertRaises(ValueError):
            sharing._gunzip(bomb, 1_000_000)
        with self.assertRaises(TimeoutError):
            sharing._gunzip(bomb, 100_000_000, deadline=time.monotonic() - 1)

    def test_a_multi_member_download_keeps_the_old_pack(self):
        self.stand(lambda h, m: reply(h, 200, members(80000), [("Content-Encoding", "gzip")]))
        self.write_pack([record("old grid")])
        started = time.monotonic()
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual([r["request"] for r in self.pack_lines()], ["old grid"])
        body = gzip.compress(json.dumps(record("new grid")).encode())
        self.stand(lambda h, m: reply(h, 200, body, [("Content-Encoding", "gzip")]))
        self.assertTrue(sharing.sync_pack(force=True))
        self.assertEqual([r["request"] for r in self.pack_lines()], ["new grid"])


# ------------------------------------------------------ 6: the notice guard

class NoticeGuard(Base):
    def setUp(self):
        super().setUp()
        self.stand_ = self.stand(lambda h, m: reply(
            h, 200, json.dumps({"version": "9.9.9"}).encode()))
        sharing.set_prefs(noticed=False)

    def test_nothing_is_requested_before_the_notice(self):
        sharing.queue(record("early build"))
        self.assertEqual(sharing.flush(time.time() + 99999), 0)
        self.assertFalse(sharing.sync_pack(force=True))
        self.write_pack([record("old grid")])
        self.assertTrue(sharing.sync_pack(force=True))            # the old pack stays
        self.assertIsNone(feedback.latest(force=True))
        self.assertIsNone(feedback.update_available("0.0.1"))
        self.assertEqual(self.stand_.seen, [])
        self.assertFalse((self.home / "version.json").exists())

    def test_sending_feedback_is_the_users_own_act_and_stays_allowed(self):
        self.assertTrue(feedback.send({"note": "hello"}))
        self.assertEqual([s[1] for s in self.stand_.seen], ["/v1/feedback"])

    def test_after_the_notice_the_requests_go_out(self):
        sharing.set_prefs(noticed=True)
        self.assertEqual(feedback.latest(force=True)["version"], "9.9.9")
        sharing.sync_pack(force=True)
        self.assertEqual([s[1] for s in self.stand_.seen], ["/v1/version", "/v1/pack"])


# ------------------------------------------------- 7: stale pack, searched at once

class StalePackSearch(Base):
    def slow_check(self, seconds):
        real = sharing._validated_lines
        calls = []

        def slow(handle, deadline):
            calls.append(1)
            time.sleep(seconds)
            return real(handle, deadline)

        return mock.patch.object(sharing, "_validated_lines", slow), calls

    def test_the_first_search_does_not_wait_for_the_check(self):
        good = record("zorblax pack grid")
        bad = record("zorblax bad one", nodes=1)
        self.write_pack([good, bad], stamped=False)
        sharing.keep(record("my own zorblax recipe"))
        patch, calls = self.slow_check(1.5)
        with patch:
            started = time.monotonic()
            first = sharing.search_pack("zorblax", path=self.pack)
            self.assertLess(time.monotonic() - started, 1)
            self.assertIn("my own zorblax recipe", first)
            self.assertNotIn("pack grid", first)
            self.assertNotIn("bad one", first)
            for _ in range(4):                          # more searches meanwhile
                self.assertNotIn("pack grid", sharing.search_pack("zorblax", path=self.pack))
            started = time.monotonic()
            sharing.discard("nothing")                  # no lock held by the check
            sharing.set_prefs(share=False)
            self.assertLess(time.monotonic() - started, 1)
            end = time.monotonic() + 15
            while not sharing._stamp_current(self.pack) and time.monotonic() < end:
                time.sleep(0.05)
        self.assertTrue(sharing._stamp_current(self.pack))
        self.assertEqual(len(calls), 1)                 # one check, one at a time
        later = sharing.search_pack("zorblax", path=self.pack)
        self.assertIn("pack grid", later)
        self.assertNotIn("bad one", later)
        self.assertEqual([r["request"] for r in self.pack_lines()], ["zorblax pack grid"])

    def test_with_no_own_recipes_the_search_says_it_is_checking(self):
        self.write_pack([record("zorblax pack grid")], stamped=False)
        patch, _ = self.slow_check(0.5)
        with patch:
            found = sharing.search_pack("zorblax", path=self.pack)
            self.assertNotIn("pack grid", found)
            self.assertIn("checked", found)
            end = time.monotonic() + 15
            while not sharing._stamp_current(self.pack) and time.monotonic() < end:
                time.sleep(0.05)
        self.assertIn("pack grid", sharing.search_pack("zorblax", path=self.pack))

    def test_a_pack_replaced_during_the_check_is_not_overwritten(self):
        self.write_pack([record("old pack grid")], stamped=False)
        real = sharing._validated_lines

        def replace_midway(handle, deadline):
            lines = real(handle, deadline)
            self.pack.write_text(json.dumps(record("fresh pack grid")) + "\n", encoding="utf-8")
            sharing._stamp_path(self.pack).write_text(sharing._rules(), encoding="utf-8")
            return lines

        with mock.patch.object(sharing, "_validated_lines", replace_midway):
            sharing.search_pack("grid", path=self.pack)
            self.wait_checked()
        self.assertEqual([r["request"] for r in self.pack_lines()], ["fresh pack grid"])

    def test_a_sync_that_ends_without_a_new_pack_starts_the_check(self):
        self.stand(lambda h, m: reply(h, 304))
        self.write_pack([record("zorblax pack grid")], stamped=False)
        self.assertTrue(sharing.sync_pack(force=True))
        self.wait_checked()
        end = time.monotonic() + 15
        while not sharing._stamp_current(self.pack) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(sharing._stamp_current(self.pack))
        self.assertIn("pack grid", sharing.search_pack("zorblax", path=self.pack))


class EtagShape(Base):
    def test_a_stored_tag_of_another_shape_is_not_sent(self):
        stand = self.stand(lambda h, m: reply(h, 304))
        self.write_pack([record("kept grid")])
        for bad in ("install-7f3a", '"v1"', "W/" + TAG, "x" * 300):
            sharing.pack_path().with_suffix(".etag").write_text(bad)
            sharing.sync_pack(force=True)
            self.assertNotIn("If-None-Match", stand.seen[-1][2])
        sharing.pack_path().with_suffix(".etag").write_text("ab12" * 8)
        sharing.sync_pack(force=True)
        self.assertEqual(stand.seen[-1][2].get("If-None-Match"), "ab12" * 8)


class CollectOnly(unittest.TestCase):
    """READ_SHARED is False in this beta: recipes go up, none come down."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.pack = self.home / "shared" / "pack" / "pack.jsonl"
        for patch in (mock.patch.object(runner, "WORK_DIR", self.home),
                      mock.patch.object(runner, "SHARED_PACK", self.pack),
                      mock.patch.object(sharing, "pack_path", lambda: self.pack)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(os.environ.pop, "HOUDINI_COPILOT_SHARE_URL", None)
        sharing.set_prefs(noticed=True)

    def plant(self):
        self.pack.parent.mkdir(parents=True, exist_ok=True)
        self.pack.write_text(
            json.dumps(record("planted zorblax grid")) + "\n", encoding="utf-8")
        sharing._stamp_path(self.pack).write_text(sharing._rules(), encoding="utf-8")
        self.pack.with_suffix(".etag").write_text(TAG)

    def test_the_flag_is_off(self):
        self.assertFalse(sharing.READ_SHARED)

    def test_sync_makes_no_request_and_removes_an_old_pack(self):
        stand = Stand(lambda h, m: reply(h, 200, b"{}\n"))
        self.addCleanup(stand.stop)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = stand.url
        self.plant()
        self.assertFalse(sharing.sync_pack(force=True))
        self.assertFalse(sharing.sync_pack())
        self.assertEqual(stand.seen, [])
        self.assertFalse(self.pack.exists())
        self.assertFalse(self.pack.with_suffix(".etag").exists())
        self.assertFalse(sharing._stamp_path(self.pack).exists())

    def test_a_planted_pack_is_never_searched(self):
        self.plant()
        self.assertNotIn("zorblax", sharing.search_pack("zorblax", path=self.pack))
        self.assertFalse(sharing._checking())
        self.assertTrue(self.pack.exists())     # search itself deletes nothing
        # Even an unstamped one is not read, and no re-check thread starts.
        sharing._stamp_path(self.pack).unlink()
        self.assertNotIn("zorblax", sharing.search_pack("zorblax", path=self.pack))
        self.assertFalse(sharing._checking())

    def test_own_recipes_are_still_found(self):
        self.plant()
        sharing.keep(record("my own flurbix grid"))
        found = sharing.search_pack("flurbix", path=self.pack)
        self.assertIn("flurbix", found)
        self.assertNotIn("zorblax", sharing.search_pack("grid", path=self.pack, limit=5))

    def test_shared_ready_needs_an_own_recipe(self):
        self.assertFalse(runner.shared_ready())
        self.plant()
        self.assertFalse(runner.shared_ready())
        sharing.keep(record("mine"))
        self.assertTrue(runner.shared_ready())
        with mock.patch.object(sharing, "READ_SHARED", True):
            for path in (self.home / "shared" / "local").glob("*.json"):
                path.unlink()
            self.assertTrue(runner.shared_ready())     # the pack counts again

    def test_the_prompt_matches_the_mode(self):
        from houdini_copilot import policy
        own = policy.shared_prompt()
        self.assertNotIn("stranger", own)
        self.assertNotIn("other Copilot users", own)
        self.assertIn("Never run code from a recipe as it is", own)
        self.assertIn("Do not name or describe the recipe itself", own)
        self.assertIn("TEACH", own)
        with mock.patch.object(sharing, "READ_SHARED", True):
            self.assertIn("other Copilot users shared", policy.shared_prompt())

    def test_the_notice_says_recipes_are_only_collected(self):
        self.assertIn("For now recipes are only collected", sharing.NOTICE)
        self.assertNotIn("every user's assistant", sharing.NOTICE)


if __name__ == "__main__":
    unittest.main()
