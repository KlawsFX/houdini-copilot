"""My recipes: listing, searching and deleting the user's kept recipes.

No Houdini. Rebuilding a recipe in a scene is tested in real_recipes.py.
Run:  .venv/Scripts/python.exe -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import recipes, runner, sharing  # noqa: E402


def record(request: str, *types: str) -> dict:
    """A small valid recipe: a container holding one node of each type."""
    nodes = [{"name": "geo1", "type": "Object/geo", "parent": -1,
              "inputs": [], "parms": {}, "flags": ["display"]}]
    for i, node_type in enumerate(types, 1):
        nodes.append({"name": f"node{i}", "type": node_type, "parent": 0,
                      "inputs": [[0, i - 1, 0]] if i > 1 else [],
                      "parms": {"seed": {"expr": "$F"}} if "scatter" in node_type else {},
                      "flags": []})
    return {"schema": 1, "kind": "build", "houdini": "22.0",
            "request": request, "nodes": nodes}


class RecipeListTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for patch in (
                mock.patch.object(runner, "WORK_DIR", self.home),
                mock.patch.object(runner, "SHARED_PACK",
                                  self.home / "shared" / "pack" / "pack.jsonl"),
                mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": ""})):
            patch.start()
            self.addCleanup(patch.stop)

    def keep(self, request: str, *types: str, kept=None) -> str:
        recipe_id = sharing.keep(record(request, *types))
        if kept is not None:
            path = sharing.local_dir() / f"{recipe_id}.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["kept"] = kept
            path.write_text(json.dumps(data), encoding="utf-8")
        return recipe_id

    def test_nothing_kept_is_an_empty_list(self):
        self.assertEqual(recipes.list_local(), [])
        self.assertEqual(recipes.search("anything"), [])

    def test_the_newest_comes_first_with_its_facts(self):
        now = time.time()
        old = self.keep("scatter rocks on a hill", "Sop/grid", "Sop/scatter::2.0",
                        kept=now - 500)
        new = self.keep("a pyro column", "Sop/pyrosolver", "Sop/grid", kept=now)
        items = recipes.list_local()
        self.assertEqual([i["id"] for i in items], [new, old])
        first = items[1]
        self.assertEqual(first["request"], "scatter rocks on a hill")
        self.assertEqual(first["nodes"], 3)
        self.assertEqual(first["types"], ["geo", "grid", "scatter"])
        self.assertAlmostEqual(first["kept"], now - 500, places=3)
        self.assertEqual(first["record"]["nodes"][2]["parms"], {"seed": {"expr": "$F"}})

    def test_unreadable_files_are_skipped(self):
        good = self.keep("a good one", "Sop/box")
        folder = sharing.local_dir()
        (folder / "broken.json").write_text("{not json", encoding="utf-8")
        (folder / "wrong.json").write_text(json.dumps({"kept": 1, "record": {"x": 1}}),
                                           encoding="utf-8")
        (folder / "empty.json").write_text("[]", encoding="utf-8")
        self.assertEqual([i["id"] for i in recipes.list_local()], [good])

    def test_search_needs_every_word_in_the_request_or_the_recipe(self):
        rocks = self.keep("scatter rocks on a hill", "Sop/grid", "Sop/scatter::2.0")
        self.keep("a pyro column", "Sop/pyrosolver")
        both = recipes.search("ROCKS hill")
        self.assertEqual([i["id"] for i in both], [rocks])
        self.assertEqual(recipes.search("rocks pyro"), [])         # words from two recipes
        self.assertEqual([i["id"] for i in recipes.search("pyrosolver")],
                         [i["id"] for i in recipes.list_local() if "pyro" in i["request"]])
        self.assertEqual([i["id"] for i in recipes.search("seed $F")], [rocks])  # in a parm
        self.assertEqual(len(recipes.search("")), 2)
        self.assertEqual(len(recipes.search("   ")), 2)

    def test_search_can_use_a_list_it_was_given(self):
        self.keep("rocks", "Sop/box")
        items = recipes.list_local()
        self.assertEqual(recipes.search("rocks", items), items)
        self.assertEqual(recipes.search("rocks", []), [])

    def test_delete_removes_the_local_copy_only(self):
        keep = self.keep("keep me", "Sop/box")
        drop = self.keep("drop me", "Sop/box")
        recipes.delete(drop)
        self.assertEqual([i["id"] for i in recipes.list_local()], [keep])
        recipes.delete(drop)                      # twice is fine
        recipes.delete("../../escape")           # never leaves the folder
        recipes.delete("")
        self.assertEqual([i["id"] for i in recipes.list_local()], [keep])

    def test_short_type_names(self):
        self.assertEqual(recipes.short_type("Sop/scatter::2.0"), "scatter")
        self.assertEqual(recipes.short_type("Sop/scatter"), "scatter")
        self.assertEqual(recipes.short_type("Sop/labs::boom::1.0"), "boom")
        self.assertEqual(recipes.short_type("Lop/sublayer"), "sublayer")

    def test_rebuild_without_houdini_says_so(self):
        result = recipes.rebuild(record("x", "Sop/box"))
        self.assertEqual(result["created"], [])
        self.assertTrue(result["warnings"])


if __name__ == "__main__":
    unittest.main()
