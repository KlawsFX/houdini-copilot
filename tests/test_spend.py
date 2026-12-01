"""Spend tracker: prices, per-turn cost and the usage ledger.

No Houdini and no network. Run:  .venv/Scripts/python.exe -m unittest tests.test_spend
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import providers, runner, spend  # noqa: E402

PRICED = {"provider": "openai", "providers": {
    "openai": {"price_in": 2.0, "price_out": 10.0}}}


class SpendTestCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        patch = unittest.mock.patch.object(runner, "WORK_DIR", Path(self._dir.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.ledger = Path(self._dir.name) / "usage.jsonl"


class CostTests(SpendTestCase):
    def test_cost_from_prices(self):
        # 500k in at $2 and 100k out at $10 per million.
        self.assertAlmostEqual(
            spend.cost("openai", 500_000, 100_000, config=PRICED), 2.0)

    def test_reported_cost_wins(self):
        self.assertEqual(
            spend.cost("claude_api", 1000, 1000, reported=0.37, config=PRICED), 0.37)
        self.assertEqual(
            spend.cost("openai", 1000, 1000, reported=0.37, config=PRICED), 0.37)

    def test_claude_subscription_is_always_free(self):
        config = {"provider": "claude", "providers": {
            "claude": {"price_in": 5.0, "price_out": 5.0}}}
        self.assertEqual(spend.cost("claude", 10**6, 10**6, 1.5, config), 0.0)
        self.assertEqual(spend.prices("claude", config), (0.0, 0.0))

    def test_unset_prices_give_zero(self):
        empty = {"provider": "openai", "providers": {}}
        self.assertEqual(spend.prices("openai", empty), (0.0, 0.0))
        self.assertEqual(spend.cost("openai", 10**6, 10**6, config=empty), 0.0)

    def test_bad_saved_prices_count_as_unset(self):
        config = {"providers": {"openai": {"price_in": "x", "price_out": -3}}}
        self.assertEqual(spend.prices("openai", config), (0.0, 0.0))

    def test_prices_come_from_saved_settings(self):
        providers.save(PRICED)
        self.assertEqual(spend.prices("openai"), (2.0, 10.0))
        self.assertEqual(providers.options(providers.load(), "openai")["model"], "")


class LedgerTests(SpendTestCase):
    NOW = datetime(2026, 12, 2, 15, 0)

    def fill(self):
        spend.record("openai", "m", 1000, 100, 1.0, datetime(2026, 12, 2, 9, 0))
        spend.record("deepseek", "m", 2000, 200, 2.0, datetime(2026, 12, 1, 23, 0))
        spend.record("openai", "m", 4000, 400, 4.0, datetime(2026, 11, 28, 12, 0))
        spend.record("openai", "m", 8000, 800, 8.0, datetime(2026, 11, 3, 12, 0))
        spend.record("openai", "m", 16000, 1600, 16.0, datetime(2026, 10, 1, 12, 0))

    def test_totals_across_a_month_boundary(self):
        self.fill()
        data = spend.totals(self.NOW)
        self.assertEqual(data["today"]["cost"], 1.0)
        self.assertEqual(data["today"]["tokens_in"], 1000)
        self.assertEqual(data["today"]["tokens_out"], 100)
        self.assertEqual(data["week"]["cost"], 7.0)        # Dec 2, Dec 1, Nov 28
        self.assertEqual(data["month"]["cost"], 3.0)       # December only
        self.assertEqual(data["all"]["cost"], 31.0)
        self.assertEqual(data["all"]["tokens_in"], 31000)

    def test_per_engine_breakdown_is_this_month(self):
        self.fill()
        engines = spend.totals(self.NOW)["engines"]
        self.assertEqual(sorted(engines), ["deepseek", "openai"])
        self.assertEqual(engines["openai"]["cost"], 1.0)
        self.assertEqual(engines["deepseek"]["tokens_out"], 200)

    def test_subscription_turns_are_not_recorded(self):
        spend.record("claude", "m", 1000, 100, 0.5, self.NOW)
        self.assertFalse(self.ledger.exists())

    def test_corrupt_line_is_skipped(self):
        spend.record("openai", "m", 10, 5, 0.5, self.NOW)
        with open(self.ledger, "a", encoding="utf-8") as handle:
            handle.write("{not json\n[1, 2]\n{\"t\": \"x\"}\n\n")
        spend.record("openai", "m", 10, 5, 0.25, self.NOW)
        data = spend.totals(self.NOW)
        self.assertEqual(data["all"]["cost"], 0.75)

    def test_clear(self):
        self.fill()
        spend.clear()
        self.assertFalse(self.ledger.exists())
        self.assertEqual(spend.totals(self.NOW)["all"]["cost"], 0.0)
        spend.clear()   # nothing to clear is fine

    def test_cap_drops_the_oldest_lines(self):
        with unittest.mock.patch.object(spend, "MAX_LINES", 50), \
                unittest.mock.patch.object(spend, "KEEP_LINES", 40):
            for number in range(51):
                spend.record("openai", "m", number, 0, 0.0, self.NOW)
        lines = self.ledger.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 40)
        data = spend.totals(self.NOW)
        self.assertEqual(data["all"]["tokens_in"], sum(range(11, 51)))

    def test_record_never_raises(self):
        with unittest.mock.patch.object(runner, "WORK_DIR", self.ledger / "nope"):
            self.ledger.write_text("a file, not a folder", encoding="utf-8")
            spend.record("openai", "m", 1, 1, 1.0, self.NOW)

    def test_report_ends_with_the_invoice_line(self):
        self.fill()
        text = spend.report(self.NOW)
        self.assertIn("This month", text)
        self.assertIn("OpenAI", text)
        self.assertTrue(text.splitlines()[-1].startswith("Prices are the ones"))
        self.assertIn("invoice", text.splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
