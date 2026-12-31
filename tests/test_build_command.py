"""The Build command without a window (headless_build), with a fake CLI and a
fake Houdini.

    .venv/Scripts/python.exe -m unittest tests.test_build_command -v
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

from houdini_copilot import headless, headless_build, runner, turns  # noqa: E402

# Reads one message a line, as --input-format stream-json sends them.
CLI = '''
import json, os, sys, time
def emit(data):
    print(json.dumps(data), flush=True)
def said():
    return json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
first = said()
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "first": first}) + "\\n")
emit({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t1", "name": "mcp__houdini__create_node", "input": {}}]}})
emit({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t1", "content": "ok", "is_error": False}]}})
heard = ""
if os.environ.get("FAKE_WAIT_NOTE"):
    heard = said()
if os.environ.get("FAKE_HANG"):
    time.sleep(60)
emit({"type": "result", "subtype": "success", "is_error": False,
      "result": "built. " + heard, "duration_ms": 1, "num_turns": 1,
      "total_cost_usd": 0, "session_id": "x"})
'''


class FakeHoudini:
    calls: list = []

    def __init__(self, *args, **kwargs):
        self.port = 5555

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def value(self, code, expression="1", timeout=0):
        FakeHoudini.calls.append(code)
        if "hipFile.save" in code:
            path = code.split("hou.hipFile.save(")[1].split(",")[0].strip().strip("'\"")
            Path(path).write_text("scene", encoding="utf-8")
        if "context_block" in expression:
            return "[context]\nmode: BUILD\n[/context]"
        if "projectnotes" in expression:
            return ""
        return 1


class BuildCommand(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        cli = self.work / "cli.py"
        cli.write_text(CLI, encoding="utf-8")
        FakeHoudini.calls = []
        for target, name, value in (
                (runner, "WORK_DIR", self.work / "home"),
                (headless, "Houdini", FakeHoudini),
                (turns, "memory", lambda: (32.0, 32.0, 64.0)),
                (headless_build, "NOTE_POLL", 0.05),
                (runner, "find_mcp_command", lambda: [sys.executable, "server.py"]),
                (runner, "find_claude", lambda: [sys.executable, str(cli)])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.log = self.work / "cli.log"
        env = mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log)})
        env.start()
        self.addCleanup(env.stop)
        (self.work / "home").mkdir()
        self.scene = self.work / "shot.hip"
        self.folder = self.work / "shot.copilot"
        self.said: list = []

    def build(self, *extra):
        return headless_build.main([str(self.scene), "a red ball", *extra],
                                   say=self.said.append)

    def sent(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_a_new_scene_is_built_saved_and_its_chat_kept(self):
        self.assertEqual(self.build(), 0, self.said)
        self.assertEqual(self.scene.read_text(), "scene")
        asked = self.sent()[0]
        self.assertIn("a red ball", asked["first"])
        self.assertIn(headless_build.BEGIN, asked["first"])
        self.assertIn("--session-id", asked["argv"])
        self.assertIn("stream-json", asked["argv"])
        self.assertTrue(list(self.folder.glob("*.jsonl")))
        self.assertIn("1 tool calls, 0 errors", "\n".join(self.said))
        self.assertFalse(list(self.folder.glob("before-*")))

    def test_resume_goes_on_and_an_existing_scene_is_copied_first(self):
        self.scene.write_text("the user's", encoding="utf-8")
        self.assertEqual(self.build(), 0)
        before = list(self.folder.glob("before-*.hip"))
        self.assertEqual(before[0].read_text(), "the user's")
        session = (self.folder / "session").read_text()
        self.assertEqual(self.build("--resume"), 0)
        argv = self.sent()[-1]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], session)

    def test_save_as_leaves_the_scene(self):
        self.scene.write_text("the user's", encoding="utf-8")
        other = self.work / "other.hip"
        self.assertEqual(self.build("--save-as", str(other)), 0)
        self.assertEqual(self.scene.read_text(), "the user's")
        self.assertEqual(other.read_text(), "scene")

    def test_a_note_written_while_it_runs_reaches_the_build(self):
        self.folder.mkdir()
        note = self.folder / "note.txt"
        note.write_text("old, already read\n", encoding="utf-8")
        threading.Timer(1.0, lambda: note.write_text(
            "old, already read\nmake it blue\n", encoding="utf-8")).start()
        with mock.patch.dict(os.environ, {"FAKE_WAIT_NOTE": "1"}):
            self.assertEqual(self.build(), 0, self.said)
        reply = self.said[-1]
        self.assertIn("make it blue", reply)
        self.assertNotIn("old, already read", reply)

    def test_the_time_limit_ends_it_and_the_scene_is_saved(self):
        with mock.patch.dict(os.environ, {"FAKE_HANG": "1"}):
            self.assertEqual(self.build("--minutes", "0.02"), 3)
        self.assertEqual(self.scene.read_text(), "scene")
        self.assertIn("time limit", "\n".join(self.said))

    def test_it_waits_while_memory_is_short(self):
        readings = [(1.0, 1.0, 64.0), (32.0, 32.0, 64.0)]
        said = []
        with mock.patch.object(turns, "memory", side_effect=lambda: readings.pop(0)):
            headless_build.wait_for_memory(said.append, poll=0.01)
        self.assertEqual(len(said), 1)
        self.assertIn("waiting for memory", said[0])

    def test_a_missing_attachment_is_refused_before_anything_starts(self):
        self.assertEqual(self.build("--attach", str(self.work / "no.png")), 2)
        self.assertFalse(FakeHoudini.calls)


if __name__ == "__main__":
    unittest.main()
