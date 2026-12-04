"""The user's asset libraries: listing, lookup, prompt text, and what is
(and is not) shared.

No Houdini; hou is faked.
Run:  .venv/Scripts/python.exe -m unittest tests.test_assetlibs -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import assetlibs, policy, runner, sharing  # noqa: E402

FILES = (
    "oak/oak_tree_01.fbx",
    "oak/oak_tree_02.fbx",
    "pine/PineTall03.usd",
    "pine/pine_small.bgeo.sc",
    "rocks/cliff_a/cliff_a.usd",          # a component folder: one asset
    "rocks/cliff_a/payload.usdc",
    "rocks/cliff_a/geo/geo.usdc",
    "rocks/cliff_a/textures/cliff_a_diffuse.exr",
    "fx/smoke.0001.vdb",
    "fx/smoke.0002.vdb",
    "fx/smoke.0003.vdb",
    "textures/bark.fbx",                  # texture folders are not walked
    "readme.txt",
    ".hidden/secret.fbx",
)


def make_library(folder: Path) -> Path:
    root = folder / "Nature Pack"
    for rel in FILES:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return root


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.index = self.folder / "home" / "assets.json"
        self.root = make_library(self.folder)

    def add(self, **kwargs) -> str:
        return assetlibs.add(self.root, index=self.index, **kwargs)


class ScanTests(Base):
    def test_only_asset_files_are_listed_by_name(self):
        rows, clipped = assetlibs.scan(self.root)
        self.assertFalse(clipped)
        self.assertEqual(
            [(name, rel, fmt, frames) for name, rel, fmt, frames in rows],
            [("smoke", "fx/smoke.0001.vdb", "vdb", 3),
             ("oak_tree_01", "oak/oak_tree_01.fbx", "fbx", 1),
             ("oak_tree_02", "oak/oak_tree_02.fbx", "fbx", 1),
             ("pine_small", "pine/pine_small.bgeo.sc", "bgeo", 1),
             ("PineTall03", "pine/PineTall03.usd", "usd", 1),
             ("cliff_a", "rocks/cliff_a/cliff_a.usd", "usd", 1)])

    def test_a_scan_opens_no_file(self):
        with mock.patch("builtins.open", side_effect=AssertionError("opened")):
            rows, _clipped = assetlibs.scan(self.root)
        self.assertEqual(len(rows), 6)

    def test_a_large_folder_is_clipped(self):
        with mock.patch.object(assetlibs, "MAX_ASSETS", 2):
            rows, clipped = assetlibs.scan(self.root)
        self.assertTrue(clipped)
        self.assertEqual(len(rows), 2)

    def test_a_stopped_scan_lists_nothing(self):
        self.assertEqual(self.add(stop=lambda: True), "")
        self.assertEqual(assetlibs.load(self.index), {})


class StorageTests(Base):
    def test_a_library_is_listed_with_its_counts(self):
        lib_id = self.add()
        lib = assetlibs.load(self.index)[lib_id]
        self.assertEqual(lib["name"], "Nature Pack")
        self.assertEqual(lib["count"], 6)
        self.assertEqual(lib["formats"], {"vdb": 1, "fbx": 2, "bgeo": 1, "usd": 2})
        self.assertEqual(lib["groups"], {"fx": 1, "oak": 2, "pine": 2, "rocks": 1})
        self.assertTrue(assetlibs.ready(self.index))

    def test_scanning_again_keeps_the_name_and_notes(self):
        lib_id = self.add()
        assetlibs.update(lib_id, "Trees and rocks", "Centimetres: scale 0.01.",
                         index=self.index)
        (self.root / "oak" / "oak_tree_03.fbx").write_bytes(b"x")
        self.assertEqual(self.add(), lib_id)
        lib = assetlibs.load(self.index)[lib_id]
        self.assertEqual((lib["name"], lib["notes"], lib["count"]),
                         ("Trees and rocks", "Centimetres: scale 0.01.", 7))

    def test_removing_forgets_the_library_and_leaves_the_files(self):
        lib_id = self.add()
        assetlibs.remove(lib_id, index=self.index)
        self.assertEqual(assetlibs.load(self.index), {})
        self.assertFalse(assetlibs.ready(self.index))
        self.assertEqual(assetlibs.catalog(lib_id, self.index), [])
        self.assertTrue((self.root / "oak" / "oak_tree_01.fbx").exists())

    def test_a_missing_folder_or_a_damaged_file_is_not_fatal(self):
        self.assertEqual(assetlibs.add(self.folder / "nope", index=self.index), "")
        self.index.parent.mkdir(parents=True, exist_ok=True)
        self.index.write_text("{not json", encoding="utf-8")
        self.assertEqual(assetlibs.load(self.index), {})
        self.assertEqual(assetlibs.prompt_section(self.index), "")
        self.assertIn("no asset libraries", assetlibs.find("oak", index=self.index))


class FindTests(Base):
    def setUp(self):
        super().setUp()
        self.lib_id = self.add()
        self.where = str(self.root).replace("\\", "/")

    def find(self, *args, **kwargs) -> str:
        return assetlibs.find(*args, index=self.index, **kwargs)

    def test_an_asset_is_found_with_its_full_path_and_how_to_load_it(self):
        text = self.find("oak trees")
        self.assertIn("2 of 2 matching assets", text)
        self.assertIn(f"{self.where}/oak/oak_tree_01.fbx", text)
        self.assertIn("(library: Nature Pack)", text)
        self.assertIn("fbx: a `file` SOP", text)
        self.assertNotIn("pine", text)

    def test_names_are_split_into_words(self):
        self.assertIn("PineTall03.usd", self.find("tall pine"))
        self.assertIn("`reference` LOP", self.find("tall pine"))
        self.assertIn("first of 3 numbered files", self.find("smoke"))

    def test_a_format_or_a_library_narrows_the_search(self):
        text = self.find("pine", format="USD")
        self.assertIn("PineTall03", text)
        self.assertNotIn("pine_small", text)
        self.assertIn("format must be one of", self.find("pine", format="max"))
        self.assertIn("No library is called that", self.find("pine", library="cars"))
        self.assertIn("PineTall03", self.find("pine", library="nature"))

    def test_partial_matches_are_marked(self):
        text = self.find("oak sports car")
        self.assertIn("no asset matches every word", text)
        self.assertIn("oak_tree_01", text)
        self.assertIn("No asset matches", self.find("spaceship"))

    def test_no_query_says_what_the_libraries_hold(self):
        text = self.find()
        self.assertIn("Nature Pack: 6 assets", text)
        self.assertIn("oak 2", text)
        self.assertNotIn(self.where, text)

    def test_the_limit_is_respected(self):
        self.assertIn("1 of 2 matching", self.find("oak", limit=1))
        self.assertIn("2 of 2 matching", self.find("oak", limit="many"))

    def test_notes_and_a_shown_workflow_come_before_the_standard_node(self):
        assetlibs.update(self.lib_id, notes="Centimetres: scale by 0.01.",
                         index=self.index)
        libraries = assetlibs.load(self.index)
        libraries[self.lib_id]["workflows"]["fbx"] = {
            "summary": "- file1 (Sop/file)\n- xform1 (Sop/xform) <- file1",
            "parms": ["file1.file"]}
        assetlibs.save(libraries, self.index)
        text = self.find("oak")
        self.assertIn("the user's notes: Centimetres: scale by 0.01.", text)
        self.assertIn("fbx: the user showed how", text)
        self.assertIn("xform1 (Sop/xform) <- file1", text)
        self.assertIn("The asset's file path goes in: file1.file", text)
        self.assertNotIn("fbx: a `file` SOP", text)
        assetlibs.forget_workflow(self.lib_id, "fbx", index=self.index)
        self.assertIn("fbx: a `file` SOP", self.find("oak"))

    def test_every_format_has_a_way_in(self):
        self.assertEqual(set(assetlibs.IMPORT), set(assetlibs.FORMATS.values()))


class PromptTests(Base):
    def test_no_library_no_section_and_no_tool(self):
        self.assertEqual(assetlibs.prompt_section(self.index), "")
        with mock.patch.object(assetlibs, "index_path", lambda: self.index):
            self.assertFalse(runner.assets_ready())
            self.assertNotIn("mcp__library__find_assets", runner.knowledge_tools())

    def test_the_section_names_the_libraries_but_no_folder(self):
        lib_id = self.add()
        assetlibs.update(lib_id, notes="Y up.\nMetres.", index=self.index)
        text = assetlibs.prompt_section(self.index)
        self.assertIn("## The user's asset libraries", text)
        self.assertIn("mcp__library__find_assets", text)
        self.assertIn("- Nature Pack: 6 assets", text)
        self.assertIn("The user's notes: Y up. Metres.", text)
        self.assertNotIn(str(self.folder.name), text)
        self.assertLess(len(text), assetlibs.SECTION_CAP + 200)

    def test_the_tool_is_offered_once_a_library_is_listed(self):
        self.add()
        with mock.patch.object(assetlibs, "index_path", lambda: self.index):
            self.assertTrue(runner.assets_ready())
            if runner.find_library_command() is None:
                self.skipTest("no .venv with mcp")
            self.assertIn("mcp__library__find_assets", runner.knowledge_tools())
            for mode in (policy.ASK, policy.BUILD):
                args = runner.build_args(mode, Path("m.json"), "sid", False)
                self.assertIn("mcp__library__find_assets",
                              args[args.index("--allowedTools") + 1].split(","))
        with mock.patch.object(runner, "WORK_DIR", self.index.parent):
            config = json.loads(runner.write_mcp_config(
                8123, runner.find_mcp_command()).read_text("utf-8"))
        self.assertEqual(
            config["mcpServers"]["library"]["env"]["HOUDINI_COPILOT_ASSETS"],
            str(self.index))

    def test_many_libraries_stay_inside_the_budget(self):
        libraries = {}
        for number in range(assetlibs.MAX_LIBRARIES):
            libraries[f"id{number}"] = {
                "name": f"Library {number:02d}", "root": f"D:/a/{number}",
                "notes": "n" * 2000, "count": 10, "formats": {"usd": 10},
                "groups": {f"g{i}": i + 1 for i in range(30)}}
        assetlibs.save(libraries, self.index)
        text = assetlibs.prompt_section(self.index)
        self.assertLess(len(text), assetlibs.SECTION_CAP + 200)
        self.assertIn("more libraries; find_assets searches all of them", text)


# ------------------------------------------------------------------ sharing

RECIPE = {
    "schema": 1, "kind": "build", "houdini": "22.0",
    "request": "Line the road with oak_tree_02 and PineTall03.usd, plus a tree.",
    "nodes": [
        {"name": "trees", "type": "Object/geo", "parent": -1, "inputs": [],
         "parms": {}, "flags": ["display"]},
        {"name": "file1", "type": "Sop/file", "parent": 0, "inputs": [],
         "parms": {}, "flags": []},
        {"name": "xform1", "type": "Sop/xform", "parent": 0,
         "inputs": [[0, 1, 0]], "parms": {"scale": 0.01},
         "flags": ["display", "render"]},
    ]}


class SharingTests(Base):
    def setUp(self):
        super().setUp()
        self.lib_id = self.add()
        patch = mock.patch.object(assetlibs, "index_path", lambda: self.index)
        patch.start()
        self.addCleanup(patch.stop)
        for path in sharing._dir("outbox").glob("*.json"):
            path.unlink()

    def outbox(self) -> str:
        return "\n".join(path.read_text("utf-8")
                         for path in sharing._dir("outbox").glob("*.json"))

    def test_listing_a_library_queues_nothing(self):
        self.assertEqual(self.outbox(), "")

    def test_asset_names_are_blanked(self):
        self.assertEqual(
            assetlibs.blank_names("Use oak_tree_02, PineTall03.usd and a tree."),
            "Use <asset>, <asset> and a tree.")
        self.assertEqual(assetlibs.blank_names("Scatter 50 points"),
                         "Scatter 50 points")

    def test_a_shared_recipe_never_names_an_asset_or_the_library(self):
        sharing.queue(dict(RECIPE))
        sent = self.outbox()
        self.assertIn("Sop/xform", sent)          # the workflow goes
        self.assertIn("<asset>", sent)
        for leak in ("oak_tree_02", "PineTall03", "Nature Pack",
                     self.folder.name):
            self.assertNotIn(leak, sent)


# ----------------------------------------------------------------- workflow

class Parm:
    def __init__(self, name, value):
        self._name, self._value = name, value

    def name(self):
        return self._name

    def eval(self):
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


class Category:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class Type:
    def __init__(self, category, name):
        self._category, self._name = Category(category), name

    def category(self):
        return self._category

    def name(self):
        return self._name


class Node:
    def __init__(self, path, type_, parms=(), parent=None):
        self._path, self._type, self._parms = path, type_, list(parms)
        self._parent = parent

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def type(self):
        return self._type

    def parms(self):
        return self._parms

    def parent(self):
        return self._parent

    def isLockedHDA(self):
        return True

    def allSubChildren(self, recurse_in_locked_nodes=False):
        return []


class Hou:
    def __init__(self, nodes):
        self._nodes = {node.path(): node for node in nodes}

    def node(self, path):
        return self._nodes.get(path)


class WorkflowTests(Base):
    def setUp(self):
        super().setUp()
        self.lib_id = self.add()
        self.where = str(self.root).replace("\\", "/")
        geo = Node("/obj/tree", Type("Object", "geo"))
        self.nodes = [
            Node("/obj/tree/file1", Type("Sop", "file"), [
                Parm("file", self.where.upper() + "\\oak\\oak_tree_01.fbx"),
                Parm("missingframe", 0),
                Parm("broken", RuntimeError("no value"))], geo),
            Node("/obj/tree/xform1", Type("Sop", "xform"), [
                Parm("scale", 0.01), Parm("note", "D:/elsewhere/a.fbx")], geo),
        ]
        patch = mock.patch.object(assetlibs, "index_path", lambda: self.index)
        patch.start()
        self.addCleanup(patch.stop)

    def test_file_parameters_inside_the_library_are_found(self):
        self.assertEqual(assetlibs.file_parms(self.nodes, self.where),
                         [("file1", "file", "fbx")])
        self.assertEqual(assetlibs.file_parms(self.nodes, "D:/other"), [])

    def test_a_shown_workflow_is_kept_with_the_library_and_as_a_recipe(self):
        record = json.loads(json.dumps(RECIPE))
        with mock.patch.object(sharing, "capture", return_value=record) as capture, \
                mock.patch.object(sharing, "keep") as keep:
            said = assetlibs.capture_workflow(
                self.lib_id, [n.path() for n in self.nodes], Hou(self.nodes),
                index=self.index)
        self.assertEqual(said, "Learned how to bring in fbx assets from 2 nodes.")
        paths, request = capture.call_args[0]
        self.assertEqual(paths, ["/obj/tree/file1", "/obj/tree/xform1"])
        self.assertEqual(request, "Bring fbx assets from an asset library into Houdini")
        keep.assert_called_once_with(record)
        workflow = assetlibs.load(self.index)[self.lib_id]["workflows"]["fbx"]
        self.assertEqual(workflow["parms"], ["file1.file"])
        self.assertIn("xform1 (Sop/xform) <- file1", workflow["summary"])
        self.assertNotIn("Request:", workflow["summary"])
        self.assertNotIn(self.where, json.dumps(workflow))
        self.assertIn("The user showed how to bring in: fbx",
                      assetlibs.prompt_section(self.index))

    def test_one_node_is_enough_and_is_not_shared(self):
        with mock.patch.object(sharing, "capture", return_value=None), \
                mock.patch.object(sharing, "keep") as keep:
            said = assetlibs.capture_workflow(
                self.lib_id, ["/obj/tree/file1"], Hou(self.nodes), index=self.index)
        self.assertIn("from 1 node.", said)
        keep.assert_not_called()
        workflow = assetlibs.load(self.index)[self.lib_id]["workflows"]["fbx"]
        self.assertEqual(workflow["summary"], "- file1 (Sop/file)")

    def test_nodes_that_load_nothing_from_the_library_teach_nothing(self):
        hou = Hou(self.nodes)
        self.assertIn("None of the selected nodes", assetlibs.capture_workflow(
            self.lib_id, ["/obj/tree/xform1"], hou, index=self.index))
        self.assertIn("Select the nodes", assetlibs.capture_workflow(
            self.lib_id, [], hou, index=self.index))
        self.assertEqual(assetlibs.load(self.index)[self.lib_id]["workflows"], {})


if __name__ == "__main__":
    unittest.main()
