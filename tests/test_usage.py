"""Token usage in the result event: Claude CLI shapes and odd input.

Run:  .venv/Scripts/python.exe -m unittest tests.test_usage
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import runner  # noqa: E402


def result(**fields) -> dict:
    event = {"type": "result", "subtype": "success", "is_error": False,
             "result": "done", "total_cost_usd": 0.012, "num_turns": 2,
             "duration_ms": 6400}
    event.update(fields)
    return runner.StreamParser()._on_result(event)[0]


class ResultUsageTests(unittest.TestCase):
    def test_cli_usage_counts_new_input_and_not_cache_reads(self):
        out = result(usage={"input_tokens": 2, "cache_creation_input_tokens": 60294,
                            "cache_read_input_tokens": 900000, "output_tokens": 10,
                            "service_tier": "standard"})
        self.assertEqual(out["tokens_in"], 60296)
        self.assertEqual(out["tokens_out"], 10)

    def test_existing_fields_are_unchanged(self):
        out = result(usage={"input_tokens": 1, "output_tokens": 1})
        self.assertEqual((out["text"], out["is_error"], out["duration_ms"],
                          out["cost_usd"], out["turns"]), ("done", False, 6400, 0.012, 2))

    def test_agent_shape_has_only_two_counters(self):
        out = result(usage={"input_tokens": 240, "output_tokens": 60})
        self.assertEqual((out["tokens_in"], out["tokens_out"]), (240, 60))

    def test_missing_usage_is_zero(self):
        out = result()
        self.assertEqual((out["tokens_in"], out["tokens_out"]), (0, 0))
        out = runner.StreamParser()._on_result(
            {"type": "result", "subtype": "error_max_turns", "is_error": True})[0]
        self.assertEqual((out["tokens_in"], out["tokens_out"]), (0, 0))

    def test_malformed_usage_never_raises(self):
        for usage in (None, "lots", 5, [1, 2], {},
                      {"input_tokens": None, "output_tokens": None},
                      {"input_tokens": "12", "output_tokens": "x"},
                      {"input_tokens": True, "output_tokens": [3]},
                      {"input_tokens": -4, "output_tokens": float("nan")}):
            out = result(usage=usage)
            self.assertEqual((out["tokens_in"], out["tokens_out"]), (0, 0), usage)

    def test_partly_bad_usage_keeps_the_good_part(self):
        out = result(usage={"input_tokens": 7, "cache_read_input_tokens": None,
                            "output_tokens": "n/a"})
        self.assertEqual((out["tokens_in"], out["tokens_out"]), (7, 0))

    def test_parser_end_to_end(self):
        line = (b'{"type":"result","subtype":"success","result":"ok",'
                b'"usage":{"input_tokens":3,"output_tokens":4}}\n')
        out = runner.StreamParser().feed(line)[0]
        self.assertEqual((out["tokens_in"], out["tokens_out"]), (3, 4))


if __name__ == "__main__":
    unittest.main()
