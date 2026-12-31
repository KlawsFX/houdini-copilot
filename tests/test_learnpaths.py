"""Learning paths: parsing, the shipped courses, progress and the start prompt.

No Houdini.
Run:  .venv/Scripts/python.exe -m unittest tests.test_learnpaths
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

from houdini_copilot import learnpaths, runner  # noqa: E402

SLUGS = {"houdini-basics", "vex-basics", "pyro-basics", "rbd-basics",
         "vellum-basics", "solaris-karma-basics",
         # The craft of a finished shot, one path per look playbook.
         "layering-an-effect", "set-dressing", "lighting-a-scene",
         "camera-and-lens",
         # Modeling to a finished standard, one path per modeling playbook.
         "hard-surface-modeling", "organic-modeling", "curves-and-profiles",
         "modeling-buildings", "finishing-a-model", "fracture-ready-models"}

GOOD = """\
---
title: Tiny path
level: beginner
summary: One line.
nodes: Sop/box, Sop/scatter
---
## First
Goal: a box.
Concepts: box, transform
Done when: a box exists.

## Second
Goal: many boxes.
Concepts: scatter, copy
Done when: 100 boxes exist.
Exercise: Make a field of boxes.
"""


def body_words(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    return len(text.split("---", 2)[2].split())


class Parsing(unittest.TestCase):
    def test_parses_a_valid_file_and_skips_broken_ones(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "tiny.md").write_text(GOOD, encoding="utf-8")
        (folder / "nofront.md").write_text("## Lesson\nGoal: x\n", encoding="utf-8")
        (folder / "notitle.md").write_text(
            "---\nlevel: beginner\n---\n## A\nGoal: x\n", encoding="utf-8")
        (folder / "badlevel.md").write_text(
            "---\ntitle: T\nlevel: expert\n---\n## A\nGoal: x\n", encoding="utf-8")
        (folder / "nolessons.md").write_text(
            "---\ntitle: T\nlevel: beginner\n---\nJust text.\n", encoding="utf-8")
        found = learnpaths.all_paths(folder)
        self.assertEqual([p["slug"] for p in found], ["tiny"])
        path = found[0]
        self.assertEqual(path["title"], "Tiny path")
        self.assertEqual(path["level"], "beginner")
        self.assertEqual(path["summary"], "One line.")
        self.assertEqual(path["nodes"], ["Sop/box", "Sop/scatter"])
        self.assertEqual(len(path["lessons"]), 2)
        first, second = path["lessons"]
        self.assertEqual(first["title"], "First")
        self.assertEqual(first["goal"], "a box.")
        self.assertEqual(first["concepts"], ["box", "transform"])
        self.assertEqual(first["done_when"], "a box exists.")
        self.assertEqual(first["exercise"], "")
        self.assertEqual(second["exercise"], "Make a field of boxes.")

    def test_get_by_slug(self):
        self.assertIsNotNone(learnpaths.get("pyro-basics"))
        self.assertIsNone(learnpaths.get("nope"))


class Shipped(unittest.TestCase):
    def test_all_the_paths_exist(self):
        self.assertEqual({p["slug"] for p in learnpaths.all_paths()}, SLUGS)

    def test_every_path_is_well_formed(self):
        for path in learnpaths.all_paths():
            slug = path["slug"]
            self.assertIn(path["level"], ("beginner", "intermediate"), slug)
            self.assertTrue(path["summary"], slug)
            self.assertNotIn("\n", path["summary"])
            self.assertTrue(path["nodes"], slug)
            for node in path["nodes"]:
                self.assertRegex(node, r"^[A-Z][A-Za-z]+/[a-z0-9_:]+$", slug)
            lessons = path["lessons"]
            self.assertTrue(5 <= len(lessons) <= 7, f"{slug}: {len(lessons)} lessons")
            for index, lesson in enumerate(lessons):
                where = f"{slug} lesson {index + 1}"
                self.assertTrue(lesson["title"], where)
                self.assertTrue(lesson["goal"], where)
                self.assertTrue(4 <= len(lesson["concepts"]) <= 8,
                                f"{where}: {len(lesson['concepts'])} concepts")
                self.assertTrue(lesson["done_when"], where)
                if index == len(lessons) - 1:
                    self.assertTrue(lesson["exercise"], where + " has no exercise")
                else:
                    self.assertEqual(lesson["exercise"], "", where)

    def test_word_counts_and_style(self):
        for file in sorted(learnpaths.FOLDER.glob("*.md")):
            words = body_words(file)
            self.assertTrue(150 <= words <= 450, f"{file.name}: {words} words")
            self.assertNotIn("—", file.read_text(encoding="utf-8"), file.name)


class Progress(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(runner, "WORK_DIR", Path(tempfile.mkdtemp()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_starts_at_zero_and_first_lesson(self):
        self.assertEqual(learnpaths.progress("vex-basics"), 0)
        self.assertEqual(learnpaths.next_lesson("vex-basics"), 0)

    def test_mark_done_and_next_lesson(self):
        learnpaths.mark_done("vex-basics", 0)
        learnpaths.mark_done("vex-basics", 1)
        learnpaths.mark_done("vex-basics", 1)       # twice counts once
        self.assertEqual(learnpaths.progress("vex-basics"), 2)
        self.assertEqual(learnpaths.next_lesson("vex-basics"), 2)
        self.assertTrue((runner.WORK_DIR / "learnpaths.json").is_file())

    def test_skipping_a_lesson_keeps_it_as_next(self):
        learnpaths.mark_done("vex-basics", 1)
        self.assertEqual(learnpaths.next_lesson("vex-basics"), 0)

    def test_finishing_every_lesson_ends_the_path(self):
        total = len(learnpaths.get("rbd-basics")["lessons"])
        for index in range(total):
            learnpaths.mark_done("rbd-basics", index)
        self.assertEqual(learnpaths.progress("rbd-basics"), total)
        self.assertIsNone(learnpaths.next_lesson("rbd-basics"))

    def test_bad_input_changes_nothing(self):
        learnpaths.mark_done("vex-basics", 99)
        learnpaths.mark_done("vex-basics", -1)
        learnpaths.mark_done("no-such-path", 0)
        self.assertEqual(learnpaths.progress("vex-basics"), 0)
        self.assertEqual(learnpaths.progress("no-such-path"), 0)
        self.assertIsNone(learnpaths.next_lesson("no-such-path"))

    def test_reset_one_or_all(self):
        learnpaths.mark_done("vex-basics", 0)
        learnpaths.mark_done("pyro-basics", 0)
        learnpaths.reset("vex-basics")
        self.assertEqual(learnpaths.progress("vex-basics"), 0)
        self.assertEqual(learnpaths.progress("pyro-basics"), 1)
        learnpaths.reset()
        self.assertEqual(learnpaths.progress("pyro-basics"), 0)

    def test_a_damaged_progress_file_reads_as_nothing_done(self):
        (runner.WORK_DIR / "learnpaths.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(learnpaths.progress("vex-basics"), 0)
        learnpaths.mark_done("vex-basics", 0)
        self.assertEqual(learnpaths.progress("vex-basics"), 1)

    def test_overview_shows_progress(self):
        learnpaths.mark_done("vex-basics", 0)
        text = learnpaths.overview()
        self.assertIn("VEX basics (beginner), 1 of 6 lessons done", text)
        self.assertIn("[x] 1.", text)
        self.assertIn("[ ] 2.", text)


class StartPrompt(unittest.TestCase):
    def test_contains_the_lesson_and_forbids_the_chain(self):
        path = learnpaths.get("pyro-basics")
        lesson = path["lessons"][2]
        text = learnpaths.start_prompt("pyro-basics", 2)
        self.assertIn(path["title"], text)
        self.assertIn(lesson["title"], text)
        self.assertIn(lesson["goal"], text)
        for concept in lesson["concepts"]:
            self.assertIn(concept, text)
        self.assertIn(lesson["done_when"], text)
        low = text.lower()
        self.assertIn("plan", low)
        self.assertIn("confirm", low)
        self.assertIn("do not reveal the completion check", low)
        self.assertIn("node chain", low)

    def test_last_lesson_includes_the_exercise(self):
        path = learnpaths.get("rbd-basics")
        last = len(path["lessons"]) - 1
        text = learnpaths.start_prompt("rbd-basics", last)
        self.assertIn(path["lessons"][last]["exercise"], text)
        self.assertNotIn("The exercise:", learnpaths.start_prompt("rbd-basics", 0))

    def test_unknown_lesson_gives_nothing(self):
        self.assertEqual(learnpaths.start_prompt("nope", 0), "")
        self.assertEqual(learnpaths.start_prompt("rbd-basics", 99), "")


if __name__ == "__main__":
    unittest.main()
