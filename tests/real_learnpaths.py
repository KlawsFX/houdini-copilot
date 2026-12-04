"""Checks the learning paths against a real Houdini without a window.

    env -u HOME .venv/Scripts/python.exe tests/real_learnpaths.py -v

Starts one hython (a Houdini licence is used while it runs) and checks that
every node type a path lists in `nodes:` exists. Not part of
`unittest discover`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
from houdini_copilot import learnpaths  # noqa: E402

houdini: headless.Houdini | None = None


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def value(code: str, expression: str):
    return houdini.value(code, expression)


class RealLearnPaths(unittest.TestCase):
    def test_every_node_a_path_names_exists_in_this_houdini(self):
        paths = learnpaths.all_paths()
        self.assertEqual(len(paths), 16, [p["slug"] for p in paths])
        wanted = sorted({node for path in paths for node in path["nodes"]})
        missing = value(
            "names = " + repr(wanted) + "\n"
            "cats = hou.nodeTypeCategories()\n"
            "def exists(key):\n"
            "    cat, _, name = key.partition('/')\n"
            "    if cat not in cats:\n"
            "        return False\n"
            "    types = cats[cat].nodeTypes()\n"
            "    return name in types or any(\n"
            "        t == name or t.startswith(name + '::') or t.split('::')[-2:-1] == [name]\n"
            "        or ('::' in t and t.split('::')[1] == name) for t in types)\n"
            "missing = [n for n in names if not exists(n)]",
            "missing")
        self.assertEqual(missing, [], "paths name node types that do not exist")
        for path in paths:
            self.assertTrue(path["nodes"], path["slug"] + " lists no nodes")


if __name__ == "__main__":
    unittest.main()
