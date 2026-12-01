"""Tests for the learner profile. Run: .venv/Scripts/python.exe -m unittest tests.test_profile -v"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp(prefix="copilot-profile-"))

from houdini_copilot import profile, runner, teach  # noqa: E402

PLAN = ("Here is the plan.\n### Plan\n1. **Source** - emit\n2. **Shape** - noise\n"
        "3. **Light** - render\n\n### Step 1: Source\nDo it.\n"
        "**Keywords:** `Pyro Source`, `Attribute Noise`, `@density`\n")


def user(text):
    return {"kind": "user", "text": text}


def mentor(text):
    return {"kind": "assistant", "text": text}


def step(n, words):
    return mentor(f"### Step {n}: x\nGo.\n**Keywords:** {words}")


class KeywordTests(unittest.TestCase):
    def test_bold_and_backticks(self):
        self.assertEqual(profile.keywords_of("**Keywords:** `Pyro Source`, `Attribute Noise`, `@density`"),
                         ["pyro source", "attribute noise", "@density"])

    def test_plain_and_parens_and_dupes(self):
        text = "Keywords: Noise (or Turbulence), noise,  Pop  Net .\nmore"
        self.assertEqual(profile.keywords_of(text), ["noise", "pop net"])

    def test_last_line_wins_and_missing(self):
        self.assertEqual(profile.keywords_of("Keywords: a\ntext\nkeywords: b"), ["b"])
        self.assertEqual(profile.keywords_of("nothing here"), [])

    def test_limits(self):
        self.assertEqual(len(profile.keywords_of("Keywords: a,b,c,d,e,f,g,h")), 6)
        self.assertEqual(profile.keywords_of("Keywords: " + "x" * 41 + ", ok"), ["ok"])


class PassedStepTests(unittest.TestCase):
    def full(self):
        return [
            user("make smoke"), mentor(PLAN),
            user(teach.HELP_PROMPT), mentor("hint"),
            {"kind": "tool", "text": "ignored"},
            user("I finished step 1"), step(2, "`Gas Turbulence`"),
            user(teach.ANSWER_PROMPT), mentor("answer"),
            user("I finished step 2"), step(3, "`Karma`"),
        ]

    def test_full_transcript(self):
        got = profile.passed_steps(self.full())
        self.assertEqual([(g["step"], g["helps"], g["answered"]) for g in got],
                         [(1, 1, False), (2, 0, True)])
        self.assertEqual(got[0]["keywords"], ["pyro source", "attribute noise", "@density"])
        self.assertEqual(got[1]["keywords"], ["gas turbulence"])
        self.assertEqual(got[1]["title"], "Shape")

    def test_refused_step_not_counted(self):
        items = [user("x"), mentor(PLAN), user("I finished step 1"),
                 mentor("Not yet, check your noise.")]
        self.assertEqual(profile.passed_steps(items), [])

    def test_last_step_needs_acceptance(self):
        base = self.full()
        self.assertEqual(len(profile.passed_steps(base)), 2)
        finish = user("I finished the last step (3: Light). Check my scene")
        refused = base + [finish, step(3, "`Karma`")]
        self.assertEqual(len(profile.passed_steps(refused)), 2)
        accepted = base + [finish, mentor("Great work, all done.")]
        got = profile.passed_steps(accepted)
        self.assertEqual([g["step"] for g in got], [1, 2, 3])
        self.assertEqual(got[2]["keywords"], ["karma"])

    def test_new_plan_restarts(self):
        items = self.full() + [mentor(PLAN.replace("Pyro", "Flip")), user(teach.HINT_PROMPT),
                               step(2, "`b`")]
        got = profile.passed_steps(items)
        self.assertEqual([(g["plan"], g["step"]) for g in got], [(1, 1), (1, 2), (2, 1)])
        self.assertEqual(got[2]["helps"], 1)


class StorageTests(unittest.TestCase):
    def setUp(self):
        profile.reset()

    tearDown = setUp

    def test_observe_idempotent(self):
        items = PassedStepTests.full(None)
        self.assertEqual(profile.observe("c1", items), 2)
        self.assertEqual(profile.observe("c1", items), 0)
        longer = items + [user(teach.HELP_PROMPT), step(4, "`z`")]
        self.assertEqual(profile.observe("c1", longer), 0)
        self.assertEqual(profile.observe("c2", items), 2)
        data = json.loads((runner.WORK_DIR / "profile.json").read_text("utf-8"))
        self.assertEqual(data["steps"], 4)
        self.assertEqual(data["topics"]["pyro source"]["helped"], 2)
        self.assertEqual(data["topics"]["gas turbulence"]["answered"], 2)
        self.assertNotIn("unaided", data["topics"]["pyro source"])

    def test_seen_cap(self):
        profile._save({"topics": {}, "steps": 0, "seen": [str(i) for i in range(2005)]})
        profile.observe("c", [user("x"), mentor(PLAN), step(2, "`a`")])
        self.assertEqual(len(profile._load()["seen"]), 2000)

    def test_summary_thresholds(self):
        self.assertEqual(profile.summary(), "")
        topics = {
            "solid": {"unaided": 2, "last": 5},
            "newer": {"unaided": 3, "helped": 1, "last": 9},
            "once": {"unaided": 1, "last": 9},
            "tie": {"unaided": 2, "helped": 2, "last": 9},
            "weak": {"helped": 1, "answered": 1, "last": 7},
            "weak1": {"helped": 1, "last": 8},
        }
        profile._save({"topics": topics, "steps": 9, "seen": []})
        self.assertEqual(profile.summary(),
                         "[learner]\nsolved without help: newer, solid\nneeded help with: weak\n[/learner]")
        self.assertIn("newer", profile.summary(limit=1))
        self.assertNotIn("solid", profile.summary(limit=1))
        profile._save({"topics": {"a": {"helped": 2, "last": 1}}, "steps": 2, "seen": []})
        self.assertEqual(profile.summary(), "[learner]\nneeded help with: a\n[/learner]")

    def test_report_and_reset(self):
        self.assertEqual(profile.report(), profile.EMPTY_REPORT)
        profile.observe("c", PassedStepTests.full(None))
        self.assertIn("Steps completed: 2", profile.report())
        profile.reset()
        self.assertFalse((runner.WORK_DIR / "profile.json").exists())
        self.assertEqual(profile.report(), profile.EMPTY_REPORT)
        profile.reset()  # no file: no error

    def test_corrupt_file(self):
        path = runner.WORK_DIR / "profile.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        for junk in ("{not json", "[1, 2]", '{"topics": 5}'):
            path.write_text(junk, encoding="utf-8")
            self.assertEqual(profile.summary(), "")
            self.assertEqual(profile.report(), profile.EMPTY_REPORT)
            self.assertEqual(profile.observe("c", PassedStepTests.full(None)), 2)
            profile.reset()


if __name__ == "__main__":
    unittest.main()
