"""Real-Houdini test for the node right-click menu and the error watcher (no window).

    env -u HOME .venv/Scripts/python.exe tests/real_nodemenu.py -v

Starts one hython (uses a Houdini licence while it runs). Not part of
`unittest discover`. Houdini parsing OPmenu.xml needs a UI, so that part is only
checked as well-formed XML here.
"""

from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None

BUILD = (
    "from houdini_copilot import guard\n"
    "with guard.trusted():\n"
    "    hou.hipFile.clear(suppress_save_prompt=True)\n"
    "g = hou.node('/obj').createNode('geo', 'broken')\n"
    "box = g.createNode('box', 'box1')\n"
    "bad = g.createNode('attribwrangle', 'bad')\n"
    "bad.setInput(0, box)\n"
    "bad.parm('snippet').set('@P.y += ;')\n"
    "good = g.createNode('xform', 'good')\n"
    "good.setInput(0, box)\n"
    "for n in (bad, good):\n"
    "    try:\n"
    "        n.cook(force=True)\n"
    "    except hou.Error:\n"
    "        pass\n"
)

KW_BAD = "{'node': hou.node('/obj/broken/bad'), 'items': [hou.node('/obj/broken/bad')]}"
KW_GOOD = "{'node': hou.node('/obj/broken/good'), 'items': [hou.node('/obj/broken/good')]}"
KW_MIXED = ("{'node': hou.node('/obj/broken/good'), 'items': "
            "[hou.node('/obj/broken/good'), hou.node('/obj/broken/bad')]}")


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()
    houdini.value(BUILD, "1")


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def value(code: str, expression: str):
    return houdini.value(code, expression)


class RealNodeMenu(unittest.TestCase):
    def test_scan_finds_the_broken_node_only(self):
        found = value("from houdini_copilot import errorwatch",
                      "errorwatch.scan('/obj/broken')")
        self.assertEqual([f["path"] for f in found], ["/obj/broken/bad"])
        self.assertTrue(found[0]["message"])
        self.assertLessEqual(len(found[0]["message"]), 200)

    def test_scan_of_a_clean_network_and_a_missing_one(self):
        self.assertEqual(value("from houdini_copilot import errorwatch",
                               "errorwatch.scan('/obj')"), [])
        self.assertEqual(value("from houdini_copilot import errorwatch",
                               "errorwatch.scan('/obj/nope')"), [])

    def test_current_network_without_a_ui(self):
        self.assertIsNone(value("from houdini_copilot import errorwatch",
                                "errorwatch.current_network()"))

    def test_has_error(self):
        imp = "from houdini_copilot import nodemenu"
        self.assertTrue(value(imp, f"nodemenu.has_error({KW_BAD})"))
        self.assertFalse(value(imp, f"nodemenu.has_error({KW_GOOD})"))
        self.assertTrue(value(imp, f"nodemenu.has_error({KW_MIXED})"))

    def test_targets_on_real_nodes(self):
        paths = value("from houdini_copilot import nodemenu",
                      f"[n.path() for n in nodemenu.targets({KW_MIXED})]")
        self.assertEqual(paths, ["/obj/broken/good", "/obj/broken/bad"])

    def test_fix_prompt_quotes_the_real_error(self):
        mode, text = value("from houdini_copilot import nodemenu\n"
                           f"kw = {KW_BAD}",
                           "nodemenu.prompt_for('fix', nodemenu.targets(kw))")
        self.assertEqual(mode, "build")
        self.assertIn("/obj/broken/bad", text)
        real = value(f"kw = {KW_BAD}", "kw['node'].errors()[0]")
        self.assertIn(real.strip()[:40], text)

    def test_explain_and_teach_modes(self):
        imp = ("from houdini_copilot import nodemenu\n"
               f"kw = {KW_GOOD}")
        self.assertEqual(value(imp, "nodemenu.prompt_for('explain', nodemenu.targets(kw))")[0],
                         "ask")
        self.assertEqual(value(imp, "nodemenu.prompt_for('teach', nodemenu.targets(kw))")[0],
                         "teach")

    def test_menu_file_is_well_formed(self):
        root = ET.parse(ROOT / "houdini" / "OPmenu.xml").getroot()
        self.assertEqual(root.tag, "menuDocument")
        # Whether Houdini itself accepted the menu needs a UI session; not checked here.


if __name__ == "__main__":
    unittest.main()
