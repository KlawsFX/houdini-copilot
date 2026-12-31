"""Project notes: which folder is the project, where the notes live.

No Houdini. The two functions that ask Houdini ($JOB and the hip file) are
replaced.
Run:  .venv/Scripts/python.exe -m unittest tests.test_projectnotes
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import projectnotes, runner  # noqa: E402


class ProjectNotes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.work = self.tmp / "work"
        self.shot = self.tmp / "shot010"
        self.shot.mkdir()
        self.hip_dir = self.tmp / "hips"
        self.hip_dir.mkdir()
        self.job = ""
        self.hip = ""
        projectnotes._fallback_projects.clear()
        for patcher in (
            mock.patch.object(projectnotes, "_job", lambda: self.job),
            mock.patch.object(projectnotes, "_hip", lambda: self.hip),
            mock.patch.object(runner, "WORK_DIR", self.work),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    # ------------------------------------------------------------ project

    def test_job_wins_over_the_hip_folder(self):
        self.job = str(self.shot)
        self.hip = str(self.hip_dir / "a.hip")
        self.assertEqual(projectnotes.project_dir(), self.shot)

    def test_hip_folder_when_job_is_not_set(self):
        self.hip = str(self.hip_dir / "a.hip")
        self.assertEqual(projectnotes.project_dir(), self.hip_dir)

    def test_unsaved_scene_has_no_project(self):
        self.assertIsNone(projectnotes.project_dir())
        self.assertIsNone(projectnotes.path())
        self.assertIsNone(projectnotes.ensure())
        self.assertEqual(projectnotes.read(), "")
        self.assertEqual(projectnotes.block(), "")
        self.assertEqual(projectnotes.label(), "No project (save the scene first)")

    def test_job_that_is_not_a_folder_falls_back_to_the_hip(self):
        self.job = str(self.tmp / "missing")
        self.hip = str(self.hip_dir / "a.hip")
        self.assertEqual(projectnotes.project_dir(), self.hip_dir)

    def test_home_folder_is_rejected(self):
        self.job = str(Path.home())
        self.hip = str(self.hip_dir / "a.hip")
        self.assertEqual(projectnotes.project_dir(), self.hip_dir)
        self.job = ""
        self.hip = str(Path.home() / "a.hip")
        self.assertIsNone(projectnotes.project_dir())

    def test_drive_root_is_rejected(self):
        root = Path(self.tmp.anchor)
        self.job = str(root)
        self.assertIsNone(projectnotes.project_dir())
        self.hip = str(root / "a.hip")
        self.assertIsNone(projectnotes.project_dir())

    # -------------------------------------------------------------- notes

    def test_path_is_inside_the_project(self):
        self.job = str(self.shot)
        self.assertEqual(projectnotes.path(), self.shot / ".copilot" / "notes.md")

    def test_ensure_creates_the_template_and_it_reads_as_empty(self):
        self.job = str(self.shot)
        target = projectnotes.ensure()
        self.assertEqual(target, self.shot / ".copilot" / "notes.md")
        text = target.read_text(encoding="utf-8")
        for heading in ("Naming", "Units and scale", "Frame range and fps",
                        "Where things are saved", "Do and do not"):
            self.assertIn("## " + heading, text)
        self.assertEqual(projectnotes.read(), "")
        self.assertEqual(projectnotes.block(), "")

    def test_ensure_keeps_existing_notes(self):
        self.job = str(self.shot)
        target = projectnotes.ensure()
        target.write_text("Use meters.", encoding="utf-8")
        self.assertEqual(projectnotes.ensure(), target)
        self.assertEqual(target.read_text(encoding="utf-8"), "Use meters.")

    def test_read_returns_the_notes(self):
        self.job = str(self.shot)
        target = projectnotes.ensure()
        target.write_text("\n  Caches go to $JOB/cache.  \n", encoding="utf-8")
        self.assertEqual(projectnotes.read(), "Caches go to $JOB/cache.")

    def test_read_truncates_like_the_global_notes(self):
        self.job = str(self.shot)
        target = projectnotes.ensure()
        target.write_text("x" * (runner.NOTES_LIMIT + 50), encoding="utf-8")
        text = projectnotes.read()
        self.assertTrue(text.endswith("\n\n(notes truncated)"))
        self.assertEqual(len(text), runner.NOTES_LIMIT + len("\n\n(notes truncated)"))
        short = projectnotes.read(limit=10)
        self.assertEqual(short, "x" * 10 + "\n\n(notes truncated)")

    def test_label_names_the_folder(self):
        self.job = str(self.shot)
        self.assertEqual(projectnotes.label(), "Project notes: shot010")

    # ----------------------------------------------------------- fallback

    def test_read_only_project_falls_back_and_stays_there(self):
        self.job = str(self.shot)
        with mock.patch.object(projectnotes, "_writable", lambda project: False):
            target = projectnotes.path()
        expected_dir = self.work / "projects"
        self.assertEqual(target.parent, expected_dir)
        self.assertEqual(target.suffix, ".md")
        self.assertEqual(len(target.stem), 12)
        # The folder is writable again, but the fallback is kept.
        self.assertEqual(projectnotes.path(), target)
        made = projectnotes.ensure()
        self.assertEqual(made, target)
        self.assertTrue(target.is_file())
        self.assertFalse((self.shot / ".copilot").exists())
        target.write_text("Fallback note.", encoding="utf-8")
        self.assertEqual(projectnotes.read(), "Fallback note.")

    def test_fallback_differs_per_project(self):
        other = self.tmp / "shot020"
        other.mkdir()
        with mock.patch.object(projectnotes, "_writable", lambda project: False):
            self.job = str(self.shot)
            first = projectnotes.path()
            self.job = str(other)
            second = projectnotes.path()
        self.assertNotEqual(first, second)

    def test_ensure_falls_back_when_the_write_fails(self):
        self.job = str(self.shot)
        real_write = Path.write_text

        def write(self_, *args, **kwargs):
            if ".copilot" in self_.parts:
                raise PermissionError("read-only")
            return real_write(self_, *args, **kwargs)

        with mock.patch.object(Path, "write_text", write):
            target = projectnotes.ensure()
        self.assertEqual(target.parent, self.work / "projects")
        self.assertTrue(target.is_file())
        self.assertEqual(projectnotes.path(), target)

    # -------------------------------------------------------------- block

    def test_block_has_the_folder_name_and_never_the_full_path(self):
        self.job = str(self.shot)
        target = projectnotes.ensure()
        target.write_text("Name caches by shot.", encoding="utf-8")
        text = projectnotes.block()
        self.assertEqual(text, "[project] shot010\nName caches by shot.")
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn(str(self.shot), text)

    def test_block_from_the_fallback_does_not_leak_the_path_either(self):
        self.job = str(self.shot)
        with mock.patch.object(projectnotes, "_writable", lambda project: False):
            target = projectnotes.ensure()
        target.write_text("Keep it tidy.", encoding="utf-8")
        text = projectnotes.block()
        self.assertTrue(text.startswith("[project] shot010\n"))
        self.assertNotIn(str(self.tmp), text)


if __name__ == "__main__":
    unittest.main()
