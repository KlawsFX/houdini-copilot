"""The update check against GitHub's releases and the one-click update.

No real network and no real installer: a local http.server stands in for
GitHub and its file servers, and the Setup launcher is a fake.
Run:  .venv/Scripts/python.exe -m unittest tests.test_update
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import feedback, runner, sharing  # noqa: E402

SETUP = b"MZ fake setup " * 5000
SHA = hashlib.sha256(SETUP).hexdigest()
LOCAL = ("127.0.0.1",)


def release(version="0.3.0", size=len(SETUP), digest="sha256:" + SHA, **extra):
    asset = {"name": f"HoudiniCopilot-Setup-{version}.exe", "size": size,
             "browser_download_url": "https://evil.example/x.exe"}
    if digest is not None:
        asset["digest"] = digest
    return {"tag_name": f"v{version}", "draft": False, "prerelease": False,
            "html_url": "https://evil.example/", "assets": [
                {"name": "notes.txt", "size": 5, "digest": "sha256:" + "0" * 64},
                asset], **extra}


class _Fake(http.server.BaseHTTPRequestHandler):
    """GitHub's API, its download redirect and the hub, all on one port."""

    def do_GET(self):
        server = self.server
        server.seen.append((self.path, dict(self.headers)))
        if self.path == "/api":
            if server.api_status != 200:
                self.send_response(server.api_status)
                self.end_headers()
                return
            self._send(json.dumps(server.release).encode())
        elif self.path == "/v1/version":
            self._send(json.dumps({"version": server.hub_version,
                                   "sha256": server.hub_sha}).encode())
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/setup.exe")
            self.end_headers()
        elif self.path == "/redirect-away":
            port = server.server_address[1]
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/setup.exe")
            self.end_headers()
        elif self.path == "/setup.exe":
            self._send(server.setup, content_length=server.content_length)
        else:
            self.send_response(404)
            self.end_headers()

    def _send(self, body: bytes, content_length=True):
        self.send_response(200)
        if content_length:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        patch = mock.patch.object(runner, "WORK_DIR", self.home)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("HOUDINI_COPILOT_SHARE_URL", "HOUDINI_COPILOT_RELEASES_URL"):
            self.addCleanup(os.environ.pop, name, None)
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""
        os.environ["HOUDINI_COPILOT_RELEASES_URL"] = ""
        sharing.set_prefs(noticed=True)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
        server.seen, server.api_status = [], 200
        server.release, server.hub_version = release(), "0.4.0"
        server.hub_sha = ""
        server.setup, server.content_length = SETUP, True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server = server
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def github(self):
        os.environ["HOUDINI_COPILOT_RELEASES_URL"] = self.base + "/api"

    def calls(self, path):
        return sum(1 for seen, _ in self.server.seen if seen == path)


class CheckTests(_Base):
    def test_the_release_is_read_strictly_and_links_are_built(self):
        info = feedback._from_github(release())
        self.assertEqual(info, {
            "version": "0.3.0",
            "url": "https://github.com/KlawsFX/houdini-copilot/releases/tag/v0.3.0",
            "size": len(SETUP), "sha256": SHA})
        self.assertEqual(
            feedback.setup_url("0.3.0"),
            "https://github.com/KlawsFX/houdini-copilot/releases/download/"
            "v0.3.0/HoudiniCopilot-Setup-0.3.0.exe")
        for bad in (release("0.3.0-beta"), {**release(), "tag_name": "0.3.0"},
                    {**release(), "prerelease": True}, {**release(), "draft": True},
                    {**release(), "tag_name": "v0.3.0 install now"}, [], None, "x"):
            self.assertIsNone(feedback._from_github(bad), bad)
        # No Setup asset, or an odd size or digest: the version only.
        for body in (release(digest=None), release(size=-1), release(size="12"),
                     release(size=feedback.MAX_SETUP_BYTES + 1),
                     release(digest="sha1:" + "a" * 40), release(digest="sha256:xyz"),
                     {**release(), "assets": "nope"}):
            self.assertEqual(feedback._from_github(body),
                             feedback._info("0.3.0"), body)

    def test_github_is_asked_with_nothing_about_the_user(self):
        self.github()
        info = feedback.latest()
        self.assertEqual((info["version"], info["size"], info["sha256"]),
                         ("0.3.0", len(SETUP), SHA))
        path, headers = self.server.seen[0]
        self.assertEqual(path, "/api")
        self.assertEqual(headers.get("User-Agent"), "houdini-copilot")
        self.assertEqual(headers.get("Accept"), "application/vnd.github+json")
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("Authorization", headers)
        self.assertEqual(feedback.update_available("0.2.0")["version"], "0.3.0")
        self.assertIsNone(feedback.update_available("0.3.0"))

    def test_a_check_that_worked_is_reused_for_an_hour(self):
        self.github()
        feedback.latest()
        self.server.release = release("0.3.1")
        self.assertEqual(feedback.latest()["version"], "0.3.0")      # cached
        self.assertEqual(self.calls("/api"), 1)
        cache = self.home / "version.json"
        data = json.loads(cache.read_text("utf-8"))
        data["checked"] = time.time() - feedback.CHECK_EVERY - 5
        cache.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(feedback.latest()["version"], "0.3.1")      # an hour later
        self.assertEqual(self.calls("/api"), 2)
        self.assertEqual(feedback.CHECK_EVERY, 3600)

    def test_a_failed_check_is_not_remembered(self):
        self.github()
        self.server.api_status = 403                  # rate limited
        self.assertIsNone(feedback.latest())
        self.assertFalse((self.home / "version.json").exists())
        self.server.api_status = 200
        self.assertEqual(feedback.latest()["version"], "0.3.0")      # asked again
        self.assertEqual(self.calls("/api"), 2)

    def test_a_failure_after_a_success_keeps_the_answer_and_asks_next_time(self):
        self.github()
        feedback.latest()
        cache = self.home / "version.json"
        data = json.loads(cache.read_text("utf-8"))
        data["checked"] = 0
        cache.write_text(json.dumps(data), encoding="utf-8")
        self.server.api_status = 500
        self.assertEqual(feedback.latest()["version"], "0.3.0")
        self.assertEqual(json.loads(cache.read_text("utf-8"))["checked"], 0)
        feedback.latest()
        self.assertEqual(self.calls("/api"), 3)

    def test_the_hub_is_asked_when_github_cannot_be_reached(self):
        os.environ["HOUDINI_COPILOT_RELEASES_URL"] = "http://127.0.0.1:9/api"
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = self.base
        info = feedback.latest()
        self.assertEqual(info, feedback._info("0.4.0"))
        self.assertNotIn("sha256", info)                 # nothing to check a download with

    def test_offline_and_the_notice_stop_every_request(self):
        self.github()
        sharing.set_prefs(offline=True)
        self.assertIsNone(feedback.latest(force=True))
        sharing.set_prefs(offline=False, noticed=False)
        self.assertIsNone(feedback.latest(force=True))
        self.assertEqual(self.server.seen, [])

    def test_a_sandbox_never_asks_github_by_itself(self):
        os.environ.pop("HOUDINI_COPILOT_RELEASES_URL")
        self.assertEqual(feedback.releases_api(), "")
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_HOME": ""}):
            os.environ.pop("HOUDINI_COPILOT_HOME")
            self.assertEqual(feedback.releases_api(), feedback.RELEASES_API)


class DownloadTests(_Base):
    def setUp(self):
        super().setUp()
        self.folder = self.home / "updates"
        self.info = {**feedback._info("0.3.0"), "size": len(SETUP), "sha256": SHA}
        os.environ["HOUDINI_COPILOT_SHARE_URL"] = self.base
        self.server.hub_version, self.server.hub_sha = "0.3.0", SHA

    def download(self, path="/setup.exe", info=None, **kw):
        return feedback.download_setup(
            info or self.info, folder=self.folder, url=self.base + path,
            hosts=LOCAL, schemes=("http",), **kw)

    def files(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else []

    def test_a_good_download_is_kept_with_progress(self):
        seen = []
        path = self.download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(path, self.folder / "HoudiniCopilot-Setup-0.3.0.exe")
        self.assertEqual(path.read_bytes(), SETUP)
        self.assertEqual(seen[-1], (len(SETUP), len(SETUP)))
        self.assertEqual(self.files(), [path.name])

    def test_nothing_is_fetched_until_the_hub_names_the_same_setup(self):
        for version, sha in (("0.3.0", ""), ("0.3.0", "0" * 64), ("0.2.9", SHA),
                             ("", SHA), (None, None), (7, ["x"])):
            self.server.hub_version, self.server.hub_sha = version, sha
            with self.assertRaises(feedback.UpdateError) as caught:
                self.download()
            self.assertEqual(str(caught.exception), feedback.UNCONFIRMED)
        self.server.hub_version, self.server.hub_sha = "0.3.0", SHA
        for address in ("", "http://127.0.0.1:9"):        # no hub, or it is down
            os.environ["HOUDINI_COPILOT_SHARE_URL"] = address
            with self.assertRaises(feedback.UpdateError):
                self.download()
        self.assertEqual(self.calls("/setup.exe"), 0)
        self.assertEqual(self.files(), [])

    def test_a_wrong_digest_is_deleted(self):
        self.server.setup = SETUP[:-1] + b"!"
        with self.assertRaises(feedback.UpdateError) as caught:
            self.download()
        self.assertEqual(str(caught.exception), feedback.BAD_DIGEST)
        self.assertEqual(self.files(), [])

    def test_no_digest_means_no_download(self):
        info = {k: v for k, v in self.info.items() if k != "sha256"}
        with self.assertRaises(feedback.UpdateError) as caught:
            self.download(info=info)
        self.assertEqual(str(caught.exception), feedback.NO_DIGEST)
        self.assertEqual(self.calls("/setup.exe"), 0)
        self.assertEqual(self.files(), [])

    def test_more_bytes_than_published_are_refused(self):
        self.server.setup = SETUP + b"extra"
        self.server.content_length = False           # no header to catch it early
        with self.assertRaises(feedback.UpdateError):
            self.download()
        self.assertEqual(self.files(), [])
        self.server.content_length = True
        with self.assertRaises(feedback.UpdateError):
            self.download()                          # caught on the header

    def test_the_size_cap_holds(self):
        with self.assertRaises(feedback.UpdateError):
            self.download(cap=len(SETUP) - 1)
        self.assertEqual(self.calls("/setup.exe"), 0)
        too_big = {**self.info, "size": feedback.MAX_SETUP_BYTES + 1}
        with self.assertRaises(feedback.UpdateError):
            self.download(info=too_big)              # no sound size: no checksum use

    def test_redirects_stay_on_the_release_hosts(self):
        self.assertEqual(self.download("/redirect").read_bytes(), SETUP)
        with self.assertRaises(feedback.UpdateError):
            self.download("/redirect-away")          # localhost is another host
        self.assertEqual(self.files(), [])

    def test_the_real_rule_is_https_on_github_hosts_only(self):
        ok = feedback.allowed_url
        for good in (feedback.setup_url("0.3.0"),
                     "https://objects.githubusercontent.com/x?sig=1",
                     "https://release-assets.githubusercontent.com/a/b",
                     "https://github.com:443/KlawsFX/x"):
            self.assertTrue(ok(good), good)
        for bad in ("http://github.com/KlawsFX/x", "https://github.com.evil.example/x",
                    "https://evil.example/github.com", "https://user@github.com/x",
                    "https://github.com:8443/x", "ftp://github.com/x",
                    "https://api.github.com/x", "https://github.com/x y",
                    "https://github.com/x\n", "file:///C:/x.exe", "", None, 5):
            self.assertFalse(ok(bad), bad)
        with self.assertRaises(feedback.UpdateError):  # the default rule refuses http
            feedback.download_setup(self.info, folder=self.folder,
                                    url=self.base + "/setup.exe")
        self.assertEqual(self.calls("/setup.exe"), 0)

    def test_old_downloads_are_cleaned(self):
        self.folder.mkdir(parents=True)
        for name in ("HoudiniCopilot-Setup-0.1.0.exe", "HoudiniCopilot-Setup-0.3.0.exe.part"):
            (self.folder / name).write_bytes(b"old")
        path = self.download()
        self.assertEqual(self.files(), [path.name])
        feedback.clean_downloads(keep=path.name, folder=self.folder)
        self.assertEqual(self.files(), [path.name])
        feedback.clean_downloads(folder=self.folder)
        self.assertEqual(self.files(), [])


class InstallTests(unittest.TestCase):
    def test_only_a_setup_install_on_windows_updates_itself(self):
        root = Path(tempfile.mkdtemp())
        self.assertEqual(feedback.install_kind(root, "Windows"), "other")
        (root / "unins000.exe").write_bytes(b"")
        self.assertEqual(feedback.install_kind(root, "Windows"), "setup")
        self.assertEqual(feedback.install_kind(root, "Darwin"), "other")
        self.assertEqual(feedback.install_kind(root, "Linux"), "other")
        (root / ".git").mkdir()
        self.assertEqual(feedback.install_kind(root, "Windows"), "dev")
        self.assertEqual(feedback.install_kind(ROOT, "Windows"), "dev")  # this checkout

    def test_the_setup_is_started_with_the_exact_arguments(self):
        calls = []
        root = Path("C:/Users/Some One/AppData/Local/Programs/HoudiniCopilot")
        setup = Path("C:/tmp/updates/HoudiniCopilot-Setup-0.3.0.exe")
        result = feedback.launch_setup(setup, root, launcher=lambda c: calls.append(c) or "p")
        self.assertEqual(result, "p")
        self.assertEqual(calls, [[str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES",
                                  "/NORESTART", f"/DIR={root}"]])

    def test_a_launcher_that_fails_is_an_update_error(self):
        def broken(_command):
            raise OSError("access denied")
        with self.assertRaises(feedback.UpdateError):
            feedback.launch_setup("x.exe", "C:/x", launcher=broken)


if __name__ == "__main__":
    unittest.main()
