"""Tests for install.py. No network, no venv, no Houdini."""
import importlib.util
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("hc_install", ROOT / "install.py")
inst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inst)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "my repo"
        (self.repo / "houdini").mkdir(parents=True)
        (self.repo / "extras").mkdir()
        (self.repo / "extras" / inst.DESK_NAME).write_text("desk-v1")
        self.prefs = self.tmp / "houdini22.0"
        self.prefs.mkdir()

    def pkg(self, name):
        return self.prefs / "packages" / name

    def snapshot(self, root):
        return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*"))


class TestDiscovery(Base):
    def make_home(self):
        home = self.tmp / "home"
        for d in ["Documents/houdini20.5", "Documents/houdini22.0", "Documents/houdini19.5",
                  "Documents/houdini21.0.1", "OneDrive/Documents/houdini21.0",
                  "houdini21.5", "Library/Preferences/houdini/21.5",
                  "Library/Preferences/houdini/18.0", "Documents/other"]:
            (home / d).mkdir(parents=True)
        (home / "Documents" / "houdini20.0.txt").write_text("x")
        return home

    def names(self, platform, **kw):
        return [p.name for p in inst.discover_prefs(
            self.make_home(), platform=platform, environ={}, **kw)]

    def test_windows_uses_only_documents_folders(self):
        self.assertEqual(self.names("win32"),
                         ["houdini20.5", "houdini21.0", "houdini22.0"])

    def test_windows_uses_the_os_documents_folder(self):
        moved = self.tmp / "D" / "Docs"
        (moved / "houdini22.0").mkdir(parents=True)
        found = inst.discover_prefs(self.tmp / "nope", platform="win32", environ={},
                                    documents=moved)
        self.assertEqual(found, [moved / "houdini22.0"])

    def test_macos_uses_library_preferences_only(self):
        self.assertEqual(self.names("darwin"), ["21.5"])

    def test_linux_uses_home_only(self):
        self.assertEqual(self.names("linux"), ["houdini21.5"])

    def test_pref_dir_variable_is_added_once_if_it_exists(self):
        home = self.make_home()
        custom = self.tmp / "custom-prefs"
        custom.mkdir()
        env = {"HOUDINI_USER_PREF_DIR": str(custom)}
        found = inst.discover_prefs(home, platform="linux", environ=env)
        self.assertEqual(found[-1], custom)
        same = {"HOUDINI_USER_PREF_DIR": str(home / "houdini21.5")}
        found = inst.discover_prefs(home, platform="linux", environ=same)
        self.assertEqual([p.name for p in found], ["houdini21.5"])
        gone = {"HOUDINI_USER_PREF_DIR": str(self.tmp / "missing")}
        self.assertEqual(len(inst.discover_prefs(home, platform="linux", environ=gone)), 1)

    def test_empty_home(self):
        for platform in ("win32", "darwin", "linux"):
            self.assertEqual(inst.discover_prefs(self.tmp / "nope", platform=platform,
                                                 environ={}), [])


class TestPackages(Base):
    def test_contents_forward_slashes(self):
        res = inst.write_copilot_package(self.prefs, self.repo)
        self.assertEqual(res, "created")
        raw = self.pkg(inst.COPILOT_PKG).read_text(encoding="utf-8")
        self.assertNotIn("\\", raw)
        data = json.loads(raw)
        self.assertEqual(data["path"], "$HOUDINI_COPILOT")
        val = data["env"][0]["HOUDINI_COPILOT"]
        self.assertEqual(val["method"], "default")
        self.assertEqual(val["value"], str(self.repo / "houdini").replace("\\", "/"))
        self.assertIn("my repo", val["value"])
        self.assertEqual(len(data["env"]), 1)

    def test_copilot_same_unchanged_different_backed_up(self):
        inst.write_copilot_package(self.prefs, self.repo)
        self.assertEqual(inst.write_copilot_package(self.prefs, self.repo), "unchanged")
        self.assertFalse(self.pkg(inst.COPILOT_PKG + ".bak").exists())
        self.pkg(inst.COPILOT_PKG).write_text('{"old": true}')
        self.assertEqual(inst.write_copilot_package(self.prefs, self.repo), "replaced")
        self.assertEqual(json.loads(self.pkg(inst.COPILOT_PKG + ".bak").read_text()),
                         {"old": True})
        self.assertEqual(json.loads(self.pkg(inst.COPILOT_PKG).read_text()),
                         inst.copilot_package(self.repo))


class TestRetireOldPackage(Base):
    def old(self, target):
        pkg = self.pkg(inst.OLD_PKG)
        pkg.parent.mkdir(exist_ok=True)
        pkg.write_text(json.dumps({"env": [{"FXHOUDINIMCP": {
            "value": str(target).replace("\\", "/"), "method": "default"}}],
            "path": "$FXHOUDINIMCP"}))
        return pkg

    def bak(self):
        return self.pkg(inst.OLD_PKG + ".bak")

    def test_sibling_is_retired(self):
        pkg = self.old(self.repo.parent / "fxhoudinimcp" / "houdini")
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo)[0], "retired")
        self.assertFalse(pkg.exists())
        self.assertTrue(self.bak().exists())

    def test_vendor_is_retired_and_old_bak_overwritten(self):
        self.old(self.repo / "vendor" / "fxhoudinimcp" / "houdini")
        self.bak().write_text("older")
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo)[0], "retired")
        self.assertNotEqual(self.bak().read_text(), "older")
        self.assertFalse(self.pkg(inst.OLD_PKG).exists())

    def test_foreign_path_untouched(self):
        pkg = self.old(self.tmp / "elsewhere" / "fxhoudinimcp" / "houdini")
        before = pkg.read_text()
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo)[0], "foreign")
        self.assertEqual(pkg.read_text(), before)
        self.assertFalse(self.bak().exists())

    def test_garbage_file_untouched(self):
        pkg = self.pkg(inst.OLD_PKG)
        pkg.parent.mkdir()
        pkg.write_text("not json")
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo)[0], "foreign")
        self.assertEqual(pkg.read_text(), "not json")

    def test_dry_run_untouched(self):
        self.old(self.repo.parent / "fxhoudinimcp" / "houdini")
        before = self.snapshot(self.tmp)
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo,
                                                    dry_run=True)[0], "retired")
        self.assertEqual(self.snapshot(self.tmp), before)

    def test_missing_file_is_noop(self):
        before = self.snapshot(self.tmp)
        self.assertEqual(inst.retire_old_fx_package(self.prefs, self.repo)[0], "none")
        self.assertEqual(self.snapshot(self.tmp), before)

    def test_install_retires_and_uninstall_leaves_old_file(self):
        # main() runs against the real repo folder (ROOT), not self.repo
        self.old(ROOT.parent / "fxhoudinimcp" / "houdini")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(inst.main(["--prefs", str(self.prefs), "--skip-venv"]), 0)
        self.assertIn("Retired the old fxhoudinimcp package file", buf.getvalue())
        self.assertTrue(self.bak().exists())
        self.old(ROOT.parent / "fxhoudinimcp" / "houdini")
        inst.uninstall_prefs(self.prefs, ROOT)
        self.assertTrue(self.pkg(inst.OLD_PKG).exists())


class TestDesktop(Base):
    def dst(self):
        return self.prefs / "desktop" / inst.DESK_NAME

    def test_copy_then_unchanged(self):
        self.assertEqual(inst.copy_desktop(self.prefs, self.repo), "copied")
        self.assertEqual(self.dst().read_text(), "desk-v1")
        self.assertEqual(inst.copy_desktop(self.prefs, self.repo), "unchanged")

    def test_newer_existing_not_overwritten(self):
        self.dst().parent.mkdir()
        self.dst().write_text("user edit")
        src = self.repo / "extras" / inst.DESK_NAME
        os.utime(src, (1000, 1000))
        self.assertEqual(inst.copy_desktop(self.prefs, self.repo), "kept-newer")
        self.assertEqual(self.dst().read_text(), "user edit")

    def test_older_existing_overwritten(self):
        self.dst().parent.mkdir()
        self.dst().write_text("old")
        os.utime(self.dst(), (1000, 1000))
        self.assertEqual(inst.copy_desktop(self.prefs, self.repo), "copied")
        self.assertEqual(self.dst().read_text(), "desk-v1")


class TestDryRunAndUninstall(Base):
    def test_dry_run_changes_nothing(self):
        before = self.snapshot(self.tmp)
        self.assertEqual(inst.write_copilot_package(self.prefs, self.repo, dry_run=True), "created")
        self.assertEqual(inst.copy_desktop(self.prefs, self.repo, dry_run=True), "copied")
        self.assertEqual(self.snapshot(self.tmp), before)

    def test_dry_run_replace_keeps_original(self):
        self.pkg(inst.COPILOT_PKG).parent.mkdir()
        self.pkg(inst.COPILOT_PKG).write_text("old")
        inst.write_copilot_package(self.prefs, self.repo, dry_run=True)
        self.assertEqual(self.pkg(inst.COPILOT_PKG).read_text(), "old")
        self.assertFalse(self.pkg(inst.COPILOT_PKG + ".bak").exists())

    def test_uninstall_removes_only_own_files(self):
        inst.write_copilot_package(self.prefs, self.repo)
        inst.copy_desktop(self.prefs, self.repo)
        (self.prefs / "desktop" / "mine.desk").write_text("keep")
        (self.prefs / "packages" / "other.json").write_text("{}")
        removed = inst.uninstall_prefs(self.prefs, self.repo)
        self.assertEqual({p.name for p in removed}, {inst.COPILOT_PKG, inst.DESK_NAME})
        self.assertFalse(self.pkg(inst.COPILOT_PKG).exists())
        self.assertTrue(self.pkg("other.json").exists())
        self.assertTrue((self.prefs / "desktop" / "mine.desk").exists())
        self.assertFalse((self.prefs / "desktop" / inst.DESK_NAME).exists())

    def test_uninstall_leaves_foreign_copilot_file_and_edited_desk(self):
        self.pkg(inst.COPILOT_PKG).parent.mkdir()
        self.pkg(inst.COPILOT_PKG).write_text('{"someone": "else"}')
        (self.prefs / "desktop").mkdir()
        (self.prefs / "desktop" / inst.DESK_NAME).write_text("edited")
        self.assertEqual(inst.uninstall_prefs(self.prefs, self.repo), [])
        self.assertTrue(self.pkg(inst.COPILOT_PKG).exists())
        self.assertTrue((self.prefs / "desktop" / inst.DESK_NAME).exists())

    def test_uninstall_dry_run(self):
        inst.write_copilot_package(self.prefs, self.repo)
        removed = inst.uninstall_prefs(self.prefs, self.repo, dry_run=True)
        self.assertEqual(len(removed), 1)
        self.assertTrue(self.pkg(inst.COPILOT_PKG).exists())


class TestPlanning(Base):
    def test_venv_plan_uv(self):
        cmds = inst.plan_venv_commands(self.repo, uv="uv")
        self.assertEqual(cmds[0][1][:2], ["uv", "venv"])
        self.assertIn("--require-hashes", cmds[1][1])

    def test_venv_plan_fallback_and_too_old(self):
        cmds = inst.plan_venv_commands(self.repo, uv=None, py_version=(3, 12))
        self.assertEqual(cmds[0][1][1:3], ["-m", "venv"])
        self.assertIn("--require-hashes", cmds[1][1])
        with self.assertRaises(inst.InstallError):
            inst.plan_venv_commands(self.repo, uv=None, py_version=(3, 9))

    def test_packages_come_from_the_locked_list_only(self):
        for kw in ({"uv": "uv"}, {"uv": None, "py_version": (3, 12)}):
            cmds = inst.plan_venv_commands(self.repo, have_venv=True, **kw)
            self.assertEqual(len(cmds), 1)
            self.assertEqual(cmds[0][1][-3:], [
                "--require-hashes", "-r", str(self.repo / inst.LOCK)])

    def test_every_locked_package_has_a_version_and_a_checksum(self):
        text = (ROOT / inst.LOCK).read_text(encoding="utf-8")
        entries = re.split(r"\n(?=[a-z])", re.sub(r"(?m)^ *#.*\n", "", text).strip())
        names = {re.match(r"[a-z0-9-]+", entry).group() for entry in entries}
        self.assertTrue({"mcp", "httpx", "pydantic", "pydantic-core", "pywin32"} <= names)
        self.assertRegex(text, r"(?m)^mcp==1\.")          # the v1 FastMCP API
        for entry in entries:
            self.assertRegex(entry, r"^[a-z0-9-]+==[0-9][^ ]* ")
            self.assertRegex(entry, r"--hash=sha256:[0-9a-f]{64}")
        self.assertNotRegex(text, r"https?://|git\+|file:|--index-url")


class TestUvFallback(Base):
    def make_runner(self, uv_fails):
        calls = []

        def runner(cmd, **kw):
            calls.append(list(cmd))
            res = mock.Mock(returncode=0, stdout="", stderr="")
            if uv_fails and cmd[0] == "uv":
                res.returncode = 1
                res.stderr = "uv broke"
            return res
        return runner, calls

    def test_broken_uv_falls_back_to_venv_and_pip(self):
        (self.repo / ".venv").mkdir()
        runner, calls = self.make_runner(uv_fails=True)
        rep = inst.Report(out=lambda *_: None)
        inst.ensure_venv(self.repo, rep, runner=runner, which=lambda n: "uv")
        self.assertEqual(calls[0][:2], ["uv", "venv"])
        self.assertEqual(calls[1][1:3], ["-m", "venv"])
        self.assertEqual(calls[2][1:4], ["-m", "pip", "install"])
        self.assertFalse((self.repo / ".venv").exists())  # stale folder removed first

    def test_working_uv_is_not_retried(self):
        runner, calls = self.make_runner(uv_fails=False)
        inst.ensure_venv(self.repo, inst.Report(out=lambda *_: None),
                         runner=runner, which=lambda n: "uv")
        self.assertTrue(all(c[0] == "uv" for c in calls))

    def test_failure_without_uv_still_raises(self):
        def runner(cmd, **kw):
            return mock.Mock(returncode=1, stdout="", stderr="no network")
        with self.assertRaises(inst.InstallError):
            inst.ensure_venv(self.repo, inst.Report(out=lambda *_: None),
                             runner=runner, which=lambda n: None)


class TestMain(Base):
    def run_main(self, argv, home=None):
        buf = io.StringIO()
        with redirect_stdout(buf), mock.patch.dict(os.environ, clear=False):
            os.environ.pop("HOUDINI_USER_PREF_DIR", None)
            code = inst.main(argv, home=home)
        return code, buf.getvalue()

    def test_dry_run_returns_zero_and_writes_nothing(self):
        # real repo, temp prefs: dry run must not create packages/
        before = self.snapshot(self.tmp)
        code, out = self.run_main(["--dry-run", "--prefs", str(self.prefs), "--skip-venv"])
        self.assertEqual(code, 0, out)
        self.assertIn("dry run", out)
        self.assertEqual(self.snapshot(self.tmp), before)

    def test_real_install_into_temp_prefs_and_uninstall(self):
        args = ["--prefs", str(self.prefs), "--skip-venv"]
        code, out = self.run_main(args)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.pkg(inst.COPILOT_PKG).exists())
        self.assertTrue((self.prefs / "desktop" / inst.DESK_NAME).exists())
        code, out = self.run_main(args + ["--uninstall"])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.pkg(inst.COPILOT_PKG).exists())

    def test_no_prefs_found_is_readable_error(self):
        code, out = self.run_main(["--skip-venv", "--dry-run"],
                                  home=self.tmp / "emptyhome")
        self.assertEqual(code, 1)
        self.assertIn("ERROR", out)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main()
