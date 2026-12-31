"""Tests for packaging/build.py and packaging/setup.iss. No Inno Setup needed."""
import importlib.util
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
_spec = importlib.util.spec_from_file_location("hc_build", ROOT / "packaging" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

ISS = (ROOT / "packaging" / "setup.iss").read_text(encoding="utf-8")
# The AppId that shipped; changing it breaks upgrades over existing installs.
APP_ID = "6B0E4D3A-8C57-4F21-9A3E-1D72C5B8F094"


class TestSetupScript(unittest.TestCase):
    def test_uv_and_pip_can_follow_folder_links(self):
        """With the guard on, uv and pip stop at such a link (WinError 448)."""
        self.assertRegex(ISS, r"(?m)^RedirectionGuard=no$")
        self.assertRegex(ISS, r"(?m)^PrivilegesRequired=lowest$")


class TestWanted(unittest.TestCase):
    def test_included(self):
        for rel in ("install.py", "docs/user-guide.md", "docs/install.md", "docs/animate.md",
                    "houdini/python_panels/houdini_copilot.pypanel",
                    "tools/mcp/server.py", "LICENSES/README.md",
                    "extras/AI_Workspace.desk", "usd/plane_import.usd"):
            self.assertTrue(build.wanted(rel), rel)

    def test_excluded(self):
        for rel in ("tests/test_install.py", "server/app.py", "README.md",
                    "install.bat", ".gitignore", ".venv/Scripts/python.exe",
                    "out/release/x.exe", "graphify-out/g.json",
                    "docs/reference.md", "docs/images/hero.jpg", "tools/community/review.py",
                    "houdini/scripts/python/houdini_copilot/__pycache__/a.pyc",
                    "tools/mcp/__pycache__/b.cpython-313.pyc", "houdini/x.pyc",
                    ".github/workflows/a.yml"):
            self.assertFalse(build.wanted(rel), rel)


class TestVersion(unittest.TestCase):
    def test_read_version_matches_package(self):
        text = build.VERSION_FILE.read_text(encoding="utf-8")
        m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
        self.assertEqual(build.read_version(), m.group(1))
        self.assertRegex(build.read_version(), r"^\d+\.\d+\.\d+")

    def test_read_version_from_given_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "v.py"
            f.write_text('"""doc"""\n__version__ = \'9.8.7\'\n', encoding="utf-8")
            self.assertEqual(build.read_version(f), "9.8.7")
            f.write_text("x = 1\n", encoding="utf-8")
            with self.assertRaises(build.BuildError):
                build.read_version(f)


class TestStage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.stage = cls.tmp / "stage"
        cls.files = build.stage(ROOT, cls.stage)
        cls.have = {p.relative_to(cls.stage).as_posix()
                    for p in cls.stage.rglob("*") if p.is_file()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_required_paths(self):
        for rel in ("install.py", "docs/install.md", "docs/user-guide.md",
                    "tools/mcp/server.py", "tools/agent/agent.py",
                    "tools/library/server.py", "extras/AI_Workspace.desk",
                    "usd/plane_import.usd", "LICENSES/README.md",
                    "houdini/python_panels/houdini_copilot.pypanel",
                    "houdini/scripts/python/houdini_copilot/__init__.py",
                    "houdini/scripts/python/houdini_copilot/runner.py"):
            self.assertIn(rel, self.have)

    def test_forbidden_paths(self):
        for rel in self.have:
            top = rel.split("/")[0]
            self.assertNotIn(top, {"tests", "server", ".venv", "out", "graphify-out",
                                   ".github"}, rel)
            self.assertNotIn("__pycache__", rel)
            self.assertFalse(rel.startswith("tools/community/"), rel)
            self.assertFalse(rel.startswith(".git"), rel)
        for rel in ("README.md", "install.bat", "docs/reference.md"):
            self.assertNotIn(rel, self.have)

    def test_only_tracked_files_ship(self):
        tracked = set(build.git_lines("ls-files", root=ROOT))
        self.assertLessEqual(self.have, tracked)
        self.assertEqual(self.have, set(self.files))

    def test_stage_is_rebuilt_clean(self):
        junk = self.stage / "houdini" / "leftover.txt"
        junk.write_text("x")
        build.stage(ROOT, self.stage)
        self.assertFalse(junk.exists())


class TestIss(unittest.TestCase):
    def test_app_id_is_fixed(self):
        ids = re.findall(r"^AppId=\{\{([0-9A-Fa-f-]{36})\}?$", ISS, re.M)
        self.assertEqual(ids, [APP_ID])

    def test_files_come_from_the_stage_folder(self):
        self.assertIn(r'#define StageDir "..\out\release\stage"', ISS)
        self.assertIn('Source: "{#StageDir}\\*"; DestDir: "{app}"', ISS)
        self.assertEqual(Path(build.STAGE).relative_to(ROOT).as_posix(),
                         "out/release/stage")

    def test_per_user_no_admin_no_desktop_icon(self):
        self.assertRegex(ISS, r"(?m)^PrivilegesRequired=lowest$")
        self.assertNotIn("admin", ISS.lower().replace("no admin", ""))
        self.assertIn(r"DefaultDirName={localappdata}\Programs\HoudiniCopilot", ISS)
        self.assertNotIn("[Icons]", ISS)
        self.assertNotIn("desktopicon", ISS.lower())
        self.assertRegex(ISS, r"(?m)^AppName=Houdini Copilot$")
        self.assertRegex(ISS, r"(?m)^AppPublisher=KLAWS/FX$")
        self.assertRegex(ISS, r"(?m)^Compression=lzma")

    def test_version_comes_from_the_define(self):
        self.assertIn("AppVersion={#AppVersion}", ISS)
        self.assertIn("OutputBaseFilename=HoudiniCopilot-Setup-{#AppVersion}", ISS)

    def test_uninstall_uses_a_real_install_py_flag(self):
        self.assertIn("'--uninstall'", ISS)
        self.assertIn('"--uninstall"', (ROOT / "install.py").read_text(encoding="utf-8"))

    def test_never_touches_user_data(self):
        deletes = re.findall(r"^Type: \w+; Name: \"([^\"]+)\"", ISS, re.M)
        for name in deletes:
            self.assertTrue(name.startswith("{app}"), name)

    def test_upgrade_removes_old_shipped_folders_but_keeps_venv(self):
        install_delete = ISS.split("[InstallDelete]")[1].split("[Files]")[0]
        for d in ("houdini", "tools", "docs", "extras", "usd", "LICENSES"):
            self.assertIn("{app}\\" + d + '"', install_delete)
        names = re.findall(r'Name: "([^"]+)"', install_delete)
        self.assertFalse([n for n in names if ".venv" in n or "install.log" in n])

    def test_python_search_order(self):
        body = ISS.split("[Code]")[1]
        self.assertIn(r"\Houdini *", body)
        self.assertIn(r"\python3*", body)
        i_h = body.index("FindHoudiniPython;")
        i_py = body.index("'py -3'")
        i_p = body.index("'python'")
        self.assertLess(i_h, i_py)
        self.assertLess(i_py, i_p)
        self.assertIn("SW_HIDE", body)
        self.assertIn(r"{app}\install.log", body)

    def test_stage_folder_ignored_by_git(self):
        self.assertIn("out/", (ROOT / ".gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
