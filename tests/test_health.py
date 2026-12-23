"""Scene health check: report and headline formatting, caps and thresholds.

The scan itself needs Houdini and is tested in real_health.py; these tests
use hand-made data and run anywhere.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "houdini" / "scripts" / "python"))

from houdini_copilot import health  # noqa: E402


def finding(count, prefix="/obj/geo1/n"):
    shown = min(count, health.MAX_ITEMS)
    return {"count": count,
            "items": [{"path": f"{prefix}{i}", "detail": f"detail {i}"} for i in range(shown)]}


def sample(**counts):
    findings = {kind: {"count": 0, "items": []} for kind in health.KINDS}
    for kind, n in counts.items():
        findings[kind] = finding(n)
    return {"available": True, "error": "", "truncated": False, "scanned": 120,
            "findings": findings,
            "facts": {"nodes": 120, "by_context": {"Object": 4, "Sop": 116}, "locked": 0,
                      "frame_range": [1.0, 240.0], "fps": 24.0, "hip_bytes": 2048},
            "notes": ["cook times are not recorded in this session"]}


class Headline(unittest.TestCase):
    def test_clean_scene(self):
        self.assertEqual(health.headline(sample()), "Nothing wrong found")

    def test_counts_and_plurals(self):
        text = health.headline(sample(errors=3, uncached_sims=1, dead=14))
        self.assertEqual(text, "3 errors, 1 uncached sim, 14 dead nodes")

    def test_one_error_is_singular(self):
        self.assertEqual(health.headline(sample(errors=1)), "1 error")

    def test_long_headline_is_cut_to_four_kinds(self):
        text = health.headline(sample(errors=1, warnings=2, uncached_sims=3, broken_refs=4,
                                      heavy=5, dead=6, time_dependent=7))
        self.assertEqual(text.count(","), 4)
        self.assertTrue(text.endswith("+3 more kinds"))

    def test_informational_kinds_do_not_count_as_problems(self):
        self.assertEqual(health.headline(sample(locked=9, slow=4, recooked=2)),
                         "Nothing wrong found")

    def test_failed_or_missing_scan(self):
        self.assertEqual(health.headline({}), "Houdini is not available")
        self.assertEqual(health.headline({"available": False}), "Houdini is not available")
        self.assertEqual(health.headline({"available": True, "error": "boom"}), "Scan failed")

    def test_is_one_short_line(self):
        text = health.headline(sample(errors=99, warnings=99, uncached_sims=99, dead=99))
        self.assertNotIn("\n", text)
        self.assertLess(len(text), 100)


class Report(unittest.TestCase):
    def test_starts_with_one_line_of_totals(self):
        text = health.report(sample(errors=3, dead=2))
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("Scene health: 3 errors, 2 dead nodes"))
        self.assertIn("120 nodes scanned", first)

    def test_clean_scene_says_so(self):
        text = health.report(sample())
        self.assertIn("nothing wrong found", text.splitlines()[0])
        self.assertNotIn("Nodes with errors", text)

    def test_most_important_first(self):
        text = health.report(sample(**{kind: 1 for kind in health.KINDS}))
        order = [text.index(health.TITLES[k]) for k in health.KINDS]
        self.assertEqual(order, sorted(order))

    def test_items_and_facts_are_shown(self):
        text = health.report(sample(errors=2))
        self.assertIn("/obj/geo1/n0: detail 0", text)
        self.assertIn("frames 1-240 at 24 fps", text)
        self.assertIn("hip file 2.0 KB", text)
        self.assertIn("Sop 116", text)

    def test_total_count_beyond_the_item_cap(self):
        text = health.report(sample(dead=40), limit=10000)
        self.assertIn("Dead branches (no output, not shown or rendered) (40):", text)
        self.assertIn("... 25 more", text)
        self.assertEqual(text.count("/obj/geo1/n"), health.MAX_ITEMS)

    def test_never_longer_than_the_limit(self):
        data = sample(errors=60, warnings=60, uncached_sims=60, dead=60, broken_refs=60)
        for limit in (80, 200, 500, 1000, 3500):
            self.assertLessEqual(len(health.report(data, limit=limit)), limit, limit)

    def test_cut_report_still_starts_with_totals_and_says_it_was_cut(self):
        text = health.report(sample(errors=60, dead=60), limit=600)
        self.assertTrue(text.startswith("Scene health: 60 errors, 60 dead nodes"))
        self.assertIn("cut", text)

    def test_default_limit(self):
        self.assertLessEqual(len(health.report(sample(errors=900, dead=900))), 3500)

    def test_notes_are_included_when_there_is_room(self):
        self.assertIn("cook times are not recorded", health.report(sample(errors=1)))

    def test_truncated_scan_is_marked(self):
        data = sample(errors=1)
        data["truncated"] = True
        self.assertIn("scan cut short", health.report(data).splitlines()[0])

    def test_failed_scan(self):
        self.assertIn("failed", health.report({"available": True, "error": "boom"}))
        self.assertIn("not available", health.report({}))

    def test_malformed_data_does_not_raise(self):
        for data in ({"available": True, "findings": {"errors": {"count": "x"}}},
                     {"available": True, "findings": None, "facts": None},
                     {"available": True, "findings": {"errors": {"count": 1, "items": [{}]}}}):
            self.assertIsInstance(health.report(data), str)
            self.assertIsInstance(health.headline(data), str)

    def test_no_file_contents_or_extra_data_leak(self):
        data = sample(errors=1)
        data["secret"] = "TOPSECRET"
        self.assertNotIn("TOPSECRET", health.report(data))


class Scan(unittest.TestCase):
    def test_without_houdini_it_returns_a_result_and_does_not_raise(self):
        if health.hou is not None:
            self.skipTest("running inside Houdini")
        data = health.scan()
        self.assertFalse(data["available"])
        self.assertEqual(health.headline(data), "Houdini is not available")
        self.assertIsInstance(health.report(data), str)


class Thresholds(unittest.TestCase):
    def test_every_rule_is_well_formed(self):
        for name, rule in health.THRESHOLDS.items():
            with self.subTest(rule=name):
                self.assertIn(rule["kind"], ("min", "max"))
                self.assertGreater(rule["limit"], 0)
                self.assertTrue(rule["types"])
                self.assertTrue(rule["parm"])
                self.assertTrue(rule["label"])
                self.assertIn(rule["category"], ("Sop", "Object"))

    def test_rules_are_indexed_by_type(self):
        self.assertIn(("Sop", "scatter"), health._RULES)
        self.assertIn(("Object", "dopnet"), health._RULES)

    def test_caps(self):
        self.assertEqual(health.MAX_ITEMS, 15)

    def test_sim_and_cache_tables(self):
        for base in ("pyrosolver", "flipsolver", "vellumsolver", "rbdbulletsolver"):
            self.assertIn(base, health.SIM_SOP_TYPES)
        self.assertIn("filecache", health.CACHE_TYPES)


if __name__ == "__main__":
    unittest.main()
