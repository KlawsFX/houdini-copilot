"""Tests for houdini_copilot.nodemenu, errorwatch and OPmenu.xml (no Houdini)."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
hfs = os.environ.get("HFS")
if hfs and hasattr(os, "add_dll_directory"):
    os.add_dll_directory(str(Path(hfs) / "bin"))
    sys.path.insert(0, str(Path(hfs) / f"python{sys.version_info.major}"
                           f"{sys.version_info.minor}" / "lib" / "site-packages-forced"))
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

try:
    from PySide6 import QtCore
except ImportError:
    try:
        from PySide2 import QtCore
    except ImportError:
        QtCore = None

from houdini_copilot import nodemenu, policy  # noqa: E402

if QtCore is not None:
    from houdini_copilot import errorwatch  # noqa: E402

OPMENU = ROOT / "houdini" / "OPmenu.xml"


class FakeNode:
    def __init__(self, path, errors=()):
        self._path = path
        self._errors = list(errors)

    def path(self):
        return self._path

    def errors(self):
        return self._errors


class Targets(unittest.TestCase):
    def test_lone_click(self):
        a = FakeNode("/obj/a")
        self.assertEqual(nodemenu.targets({"node": a, "items": []}), [a])

    def test_click_outside_selection_acts_on_the_clicked_node_only(self):
        a, b = FakeNode("/obj/a"), FakeNode("/obj/b")
        self.assertEqual(nodemenu.targets({"node": a, "items": [b]}), [a])

    def test_click_inside_selection_takes_all_clicked_first(self):
        a, b, c = FakeNode("/obj/a"), FakeNode("/obj/b"), FakeNode("/obj/c")
        out = nodemenu.targets({"node": b, "items": [a, b, c]})
        self.assertEqual(out, [b, a, c])

    def test_capped_at_eight(self):
        nodes = [FakeNode(f"/obj/n{i}") for i in range(20)]
        self.assertEqual(len(nodemenu.targets({"node": nodes[3], "items": nodes})), 8)

    def test_non_node_items_are_ignored(self):
        a = FakeNode("/obj/a")
        box = object()
        self.assertEqual(nodemenu.targets({"node": a, "items": [a, box]}), [a])

    def test_garbage_does_not_raise(self):
        self.assertEqual(nodemenu.targets({}), [])
        self.assertEqual(nodemenu.targets(None), [])


class HasError(unittest.TestCase):
    def test_clean_and_broken(self):
        ok, bad = FakeNode("/obj/ok"), FakeNode("/obj/bad", ["Syntax error"])
        self.assertFalse(nodemenu.has_error({"node": ok, "items": []}))
        self.assertTrue(nodemenu.has_error({"node": bad, "items": []}))

    def test_error_on_another_selected_node(self):
        ok, bad = FakeNode("/obj/ok"), FakeNode("/obj/bad", ["x"])
        self.assertTrue(nodemenu.has_error({"node": ok, "items": [ok, bad]}))

    def test_never_raises(self):
        class Boom(FakeNode):
            def errors(self):
                raise RuntimeError("gone")
        self.assertFalse(nodemenu.has_error({"node": Boom("/x"), "items": []}))
        self.assertFalse(nodemenu.has_error(None))


class Prompts(unittest.TestCase):
    def test_explain_and_teach(self):
        a, b = FakeNode("/obj/a"), FakeNode("/obj/b")
        mode, text = nodemenu.prompt_for("explain", [a])
        self.assertEqual(mode, policy.ASK)
        self.assertIn("/obj/a", text)
        mode, text = nodemenu.prompt_for("teach", [a, b])
        self.assertEqual(mode, policy.TEACH)
        self.assertIn("/obj/a", text)
        self.assertIn("/obj/b", text)

    def test_fix_quotes_the_error(self):
        bad = FakeNode("/obj/g/w", ["Line 1: syntax error", "second line"])
        mode, text = nodemenu.prompt_for("fix", [bad])
        self.assertEqual(mode, policy.BUILD)
        self.assertIn("/obj/g/w", text)
        self.assertIn("Line 1: syntax error", text)

    def test_fix_trims_long_errors(self):
        bad = FakeNode("/obj/w", ["e" * 2000])
        _, text = nodemenu.prompt_for("fix", [bad])
        self.assertLess(len(text), 600)

    def test_fix_many_lists_each_and_skips_clean(self):
        a = FakeNode("/obj/a", ["boom a"])
        b = FakeNode("/obj/b", ["boom b"])
        ok = FakeNode("/obj/ok")
        _, text = nodemenu.prompt_for("fix", [a, ok, b])
        self.assertIn("/obj/a: boom a", text)
        self.assertIn("/obj/b: boom b", text)
        self.assertNotIn("/obj/ok", text)

    def test_unknown_action(self):
        with self.assertRaises(ValueError):
            nodemenu.prompt_for("nope", [])


class Run(unittest.TestCase):
    def test_failure_shows_a_message(self):
        hou = mock.MagicMock()
        panel = mock.MagicMock()
        panel.open_and_send.side_effect = RuntimeError("no panel")
        with mock.patch.dict(sys.modules, {"hou": hou, "houdini_copilot.panel": panel}), \
                mock.patch.object(sys.modules["houdini_copilot"], "panel", panel, create=True):
            nodemenu.run({"node": FakeNode("/obj/a"), "items": []}, "explain")
        hou.ui.displayMessage.assert_called_once()
        self.assertIn("no panel", hou.ui.displayMessage.call_args[0][0])

    def test_success_sends(self):
        hou = mock.MagicMock()
        panel = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"hou": hou, "houdini_copilot.panel": panel}), \
                mock.patch.object(sys.modules["houdini_copilot"], "panel", panel, create=True):
            nodemenu.run({"node": FakeNode("/obj/a"), "items": []}, "teach")
        panel.open_and_send.assert_called_once()
        self.assertEqual(panel.open_and_send.call_args[0][0], policy.TEACH)
        hou.ui.displayMessage.assert_not_called()


class MenuFile(unittest.TestCase):
    def test_well_formed_and_scripts_call_real_functions(self):
        root = ET.parse(OPMENU).getroot()
        self.assertEqual(root.tag, "menuDocument")
        # Houdini rejects the whole file on one unknown element.
        known = {"menuDocument", "menu", "subMenu", "label", "scriptItem",
                 "scriptCode", "context", "expression", "separatorItem"}
        self.assertEqual({e.tag for e in root.iter()} - known, set())
        scripts = [e.text for e in root.iter("scriptCode")]
        self.assertEqual(len(scripts), 3)
        actions = set()
        for code in scripts:
            self.assertLessEqual(len([l for l in code.splitlines() if l.strip()]), 2)
            m = re.search(r"nodemenu\.(\w+)\(kwargs, \"(\w+)\"\)", code)
            self.assertIsNotNone(m, code)
            self.assertTrue(callable(getattr(nodemenu, m.group(1))))
            actions.add(m.group(2))
        self.assertEqual(actions, {"explain", "fix", "teach"})
        for expr in root.iter("expression"):
            m = re.search(r"nodemenu\.(\w+)\(kwargs\)", expr.text)
            self.assertTrue(callable(getattr(nodemenu, m.group(1))))
            # A failing import must never raise into Houdini's menu code.
            self.assertIn("except Exception", expr.text)
            compile("def _f(kwargs):\n" + "\n".join(
                "    " + line for line in expr.text.strip().splitlines()),
                "expr", "exec")
        ids = [e.get("id") for e in root.iter() if e.get("id")]
        self.assertEqual(len(ids), len(set(ids)))


@unittest.skipIf(QtCore is None, "no Qt binding")
class Watch(unittest.TestCase):
    def setUp(self):
        self.entries = []
        self.network = "/obj"
        self.p1 = mock.patch.object(errorwatch, "scan", lambda p, limit=300: list(self.entries))
        self.p2 = mock.patch.object(errorwatch, "current_network", lambda: self.network)
        self.p1.start()
        self.p2.start()
        self.watch = errorwatch.ErrorWatch()
        self.seen = []
        self.watch.changed.connect(lambda lst: self.seen.append([e["path"] for e in lst]))

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()

    def test_emits_only_on_change(self):
        self.watch.poll()
        self.assertEqual(self.seen, [[]] if self.seen else [])
        self.seen.clear()
        self.entries = [{"path": "/obj/a", "message": "m"}]
        self.watch.poll()
        self.watch.poll()
        self.assertEqual(self.seen, [["/obj/a"]])
        self.entries = []
        self.watch.poll()
        self.assertEqual(self.seen, [["/obj/a"], []])

    def test_dismiss_until_message_changes(self):
        self.entries = [{"path": "/obj/a", "message": "m"}]
        self.watch.poll()
        self.watch.dismiss("/obj/a")
        self.assertEqual(self.seen[-1], [])
        self.watch.poll()
        self.assertEqual(self.seen[-1], [])
        self.entries = [{"path": "/obj/a", "message": "other"}]
        self.watch.poll()
        self.assertEqual(self.seen[-1], ["/obj/a"])

    def test_dismissed_node_returns_after_it_was_fixed(self):
        self.entries = [{"path": "/obj/a", "message": "m"}]
        self.watch.poll()
        self.watch.dismiss("/obj/a")
        self.entries = []
        self.watch.poll()
        self.entries = [{"path": "/obj/a", "message": "m"}]
        self.watch.poll()
        self.assertEqual(self.seen[-1], ["/obj/a"])

    def test_pause(self):
        self.watch.set_paused(True)
        self.entries = [{"path": "/obj/a", "message": "m"}]
        self.watch.poll()
        self.assertEqual(self.seen, [])
        self.watch.set_paused(False)
        self.watch.poll()
        self.assertEqual(self.seen, [["/obj/a"]])

    def test_scan_failure_is_swallowed(self):
        with mock.patch.object(errorwatch, "scan", side_effect=RuntimeError("x")):
            self.watch.poll()

    def test_fix_prompt(self):
        text = errorwatch.fix_prompt({"path": "/obj/a", "message": "bad thing"})
        self.assertIn("/obj/a", text)
        self.assertIn("bad thing", text)


@unittest.skipIf(QtCore is None, "no Qt binding")
class ScanWithoutHoudini(unittest.TestCase):
    def test_never_raises(self):
        self.assertEqual(errorwatch.scan("/obj"), [])
        self.assertIsNone(errorwatch.current_network())


if __name__ == "__main__":
    unittest.main()
