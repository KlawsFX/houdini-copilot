"""The user's own tools: storage, described/blocked rules, prompt text.

No Houdini; hou is faked.
Run:  .venv/Scripts/python.exe -m unittest tests.test_mytools -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import mytools, runner  # noqa: E402

HFS = "C:/Program Files/Side Effects Software/Houdini 22.0.1"


# ------------------------------------------------------------------ fakes

class Kind:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class Parm:
    def __init__(self, name, label, kind="Float", children=None):
        self._n, self._l, self._k = name, label, Kind(kind)
        self._c = children or []

    def name(self):
        return self._n

    def label(self):
        return self._l

    def type(self):
        return self._k

    def parmTemplates(self):
        return self._c


class Group:
    def __init__(self, entries):
        self._e = entries

    def entries(self):
        return self._e


class Section:
    def __init__(self, text):
        self._t = text

    def contents(self):
        return self._t


class Definition:
    def __init__(self, path, label="Tool", comment="", help_text=None,
                 inputs=1, parms=None, explode=False):
        self.path, self.label, self.cmt = path, label, comment
        self.help_text, self.inputs = help_text, inputs
        self.parms = parms or []
        self.explode = explode

    def _check(self):
        if self.explode:
            raise RuntimeError("broken definition")

    def libraryFilePath(self):
        self._check()
        return self.path

    def description(self):
        self._check()
        return self.label

    def comment(self):
        self._check()
        return self.cmt

    def maxNumInputs(self):
        self._check()
        return self.inputs

    def sections(self):
        self._check()
        if self.help_text is None:
            return {}
        return {"Help": Section(self.help_text)}

    def parmTemplateGroup(self):
        self._check()
        return Group(self.parms)

    # Things the draft must never touch:
    def nodeTypeCategory(self):
        raise AssertionError("internals read")

    def sections_all_contents(self):
        raise AssertionError("internals read")


class NodeType:
    def __init__(self, definition, desc=""):
        self._d, self._desc = definition, desc

    def definition(self):
        return self._d

    def description(self):
        return self._desc


class Category:
    def __init__(self, types):
        self._t = types

    def nodeTypes(self):
        return self._t


class Text:
    @staticmethod
    def expandString(value):
        return HFS if value == "$HFS" else value


class FakeHou:
    text = Text

    def __init__(self, categories):
        self._c = categories

    def nodeTypeCategories(self):
        return self._c


def fake_hou():
    erode_parms = [
        Parm("sep1", "", "Separator"),
        Parm("erode", "Erode Strength"),
        Parm("note", "A label", "Label"),
        Parm("adv", "Advanced", "Folder", [
            Parm("seed", "Seed", "Int"),
            Parm("deep", "Deep Folder", "Folder", [Parm("hidden", "Too Deep")]),
        ]),
    ]
    dop = {
        "AbsoluteMadman::BABY_ERODE::1.0": NodeType(Definition(
            "D:/Users/me/otls/baby_erode.hda", "Pyro shaping node",
            comment="Shapes smoke.", help_text="Use it after the source.",
            inputs=1, parms=erode_parms)),
        "pyrosolver": NodeType(Definition(HFS + "/houdini/otls/OPlibDop.hda")),
        "gasblast": None,
    }
    dop["gasblast"] = NodeType(None)   # built in: no definition
    sop = {
        "my_scatter::1.0": NodeType(Definition(
            "D:\\Users\\me\\otls\\my_scatter.hda", "My Scatter", inputs=2)),
        "labs_tool": NodeType(Definition(
            "C:/Users/me/Documents/houdini22.0/packages/SideFXLabs/"
            "SIDEFX_PACKAGES/otls/labs.hda", "Labs Tool")),
        "labs_win": NodeType(Definition(
            "C:\\x\\sidefx_packages\\otls\\labs2.hda", "Labs Win")),
        "scene_asset": NodeType(Definition("Embedded", "Scene Asset", inputs=0)),
        "broken": NodeType(Definition("D:/otls/b.hda", explode=True)),
        "sop_hfs": NodeType(Definition(HFS.upper() + "\\houdini\\otls\\x.hda")),
    }
    return FakeHou({"Dop": Category(dop), "Sop": Category(sop)})


BIG = "Use this to do something useful in the network."


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = runner.WORK_DIR
        runner.WORK_DIR = Path(self.tmp.name)

    def tearDown(self):
        runner.WORK_DIR = self._old
        self.tmp.cleanup()


class StorageTests(Base):
    def test_round_trip(self):
        tools = {"Sop/a": {"label": "A", "knowledge": BIG}}
        mytools.save(tools)
        self.assertEqual(mytools.load(), tools)
        self.assertEqual(
            json.loads((runner.WORK_DIR / "tools.json").read_text("utf-8")),
            {"tools": tools})
        self.assertEqual([p.name for p in runner.WORK_DIR.iterdir()],
                         ["tools.json"])

    def test_missing_file_is_empty(self):
        self.assertEqual(mytools.load(), {})

    def test_corrupt_file_is_empty(self):
        (runner.WORK_DIR / "tools.json").write_text("{not json", "utf-8")
        self.assertEqual(mytools.load(), {})
        (runner.WORK_DIR / "tools.json").write_text('["x"]', "utf-8")
        self.assertEqual(mytools.load(), {})
        (runner.WORK_DIR / "tools.json").write_text(
            '{"tools": {"a": 5, "b": {"knowledge": 7}}}', "utf-8")
        self.assertEqual(mytools.load(),
                         {"b": {"label": "", "knowledge": "7"}})

    def test_save_never_raises(self):
        runner.WORK_DIR = Path(self.tmp.name) / "tools.json" / "nope"
        (Path(self.tmp.name) / "tools.json").write_text("x", "utf-8")
        mytools.save({"a": {"label": "", "knowledge": ""}})   # no exception
        mytools.save({"a": object()})                         # not JSON

    def test_set_and_clear(self):
        mytools.set_knowledge("Sop/a", " A ", "  " + BIG + "  ")
        self.assertEqual(mytools.load()["Sop/a"],
                         {"label": "A", "knowledge": BIG})
        mytools.set_knowledge("Sop/a", "A", "   \n ")
        self.assertEqual(mytools.load(), {})

    def test_remove(self):
        mytools.set_knowledge("Sop/a", "A", BIG)
        mytools.set_knowledge("Sop/b", "B", BIG)
        mytools.remove("Sop/a")
        mytools.remove("Sop/missing")
        self.assertEqual(list(mytools.load()), ["Sop/b"])


class DescribedTests(unittest.TestCase):
    def test_threshold(self):
        short = "x" * (mytools.MIN_KNOWLEDGE - 1)
        exact = "x" * mytools.MIN_KNOWLEDGE
        tools = {
            "a": {"label": "", "knowledge": short},
            "b": {"label": "", "knowledge": exact},
            "c": {"label": "", "knowledge": "  " + short + "   "},
            "d": {"label": "", "knowledge": ""},
        }
        self.assertEqual(list(mytools.described(tools)), ["b"])


class InstalledTests(unittest.TestCase):
    def test_filtering_and_order(self):
        keys = [t["key"] for t in mytools.installed(fake_hou())]
        self.assertEqual(keys, [
            "Dop/AbsoluteMadman::BABY_ERODE::1.0",
            "Sop/my_scatter::1.0",
            "Sop/scene_asset",
        ])

    def test_fields_and_no_folder(self):
        items = {t["key"]: t for t in mytools.installed(fake_hou())}
        baby = items["Dop/AbsoluteMadman::BABY_ERODE::1.0"]
        self.assertEqual(baby["file"], "baby_erode.hda")
        self.assertEqual(baby["label"], "Pyro shaping node")
        self.assertFalse(baby["embedded"])
        self.assertEqual(items["Sop/my_scatter::1.0"]["file"], "my_scatter.hda")
        self.assertTrue(items["Sop/scene_asset"]["embedded"])
        for item in items.values():
            self.assertNotIn("/", item["file"])
            self.assertNotIn("\\", item["file"])
        rest = json.dumps([{k: v for k, v in t.items() if k != "key"}
                           for t in items.values()])
        for leak in ("otls", "Users", "D:"):
            self.assertNotIn(leak, rest)

    def test_no_houdini(self):
        saved, mytools.hou = mytools.hou, None
        try:
            self.assertEqual(mytools.installed(), [])
            self.assertEqual(mytools.draft_knowledge("Sop/a"), "")
        finally:
            mytools.hou = saved

    def test_broken_category(self):
        class Bad:
            def nodeTypes(self):
                raise RuntimeError("no")
        h = fake_hou()
        h._c["Bad"] = Bad()
        self.assertEqual(len(mytools.installed(h)), 3)

    def test_unknown_hfs(self):
        class NoText:
            @staticmethod
            def expandString(value):
                raise RuntimeError("no hou.text")
        h = fake_hou()
        h.text = NoText
        keys = [t["key"] for t in mytools.installed(h)]
        self.assertIn("Dop/pyrosolver", keys)   # cannot tell, so it is listed


class DraftTests(unittest.TestCase):
    def test_content(self):
        text = mytools.draft_knowledge(
            "Dop/AbsoluteMadman::BABY_ERODE::1.0", fake_hou())
        lines = text.split("\n")
        self.assertEqual(lines[0], "Pyro shaping node (Dop). 1 input.")
        self.assertIn("Note from the author: Shapes smoke.", text)
        self.assertIn("Help: Use it after the source.", text)
        self.assertIn("Erode Strength (erode)", text)
        self.assertIn("Seed (seed)", text)
        self.assertNotIn("Too Deep", text)
        self.assertNotIn("sep1", text)
        self.assertNotIn("A label", text)
        self.assertIn("When to use it:", text)
        self.assertIn("How to set it up:", text)
        for secret in ("baby_erode.hda", "otls", "D:"):
            self.assertNotIn(secret, text)

    def test_inputs_wording(self):
        self.assertIn("2 inputs.", mytools.draft_knowledge(
            "Sop/my_scatter::1.0", fake_hou()))
        self.assertIn("No inputs.", mytools.draft_knowledge(
            "Sop/scene_asset", fake_hou()))

    def test_caps(self):
        parms = [Parm("p%d" % i, "P %d" % i) for i in range(40)]
        h = FakeHou({"Sop": Category({"big": NodeType(Definition(
            "D:/a.hda", "Big", help_text="h" * 5000, parms=parms))})})
        text = mytools.draft_knowledge("Sop/big", h)
        self.assertEqual(text.count("("), 1 + 25)   # header + 25 parameters
        self.assertIn("p24", text)
        self.assertNotIn("p25)", text)
        self.assertEqual(text.count("h" * 600), 1)
        self.assertNotIn("h" * 601, text)

    def test_unknown_and_broken(self):
        h = fake_hou()
        self.assertEqual(mytools.draft_knowledge("Sop/nope", h), "")
        self.assertEqual(mytools.draft_knowledge("Nope/x", h), "")
        self.assertEqual(mytools.draft_knowledge("nokey", h), "")
        self.assertEqual(mytools.draft_knowledge("Dop/gasblast", h), "")
        text = mytools.draft_knowledge("Sop/broken", h)
        self.assertIn("When to use it:", text)   # survives raising methods


def inst(*keys):
    return [{"key": k, "label": k.split("/")[1], "file": "x.hda",
             "embedded": False} for k in keys]


class BlockedTests(unittest.TestCase):
    def test_blocked(self):
        tools = {"Sop/a": {"label": "A", "knowledge": BIG},
                 "Sop/short": {"label": "S", "knowledge": "tiny"},
                 "Sop/gone": {"label": "G", "knowledge": BIG}}
        self.assertEqual(
            mytools.blocked(inst("Sop/a", "Sop/short", "Sop/c"), tools),
            ["Sop/c", "Sop/short"])
        self.assertEqual(mytools.blocked([], tools), [])


class PromptTests(unittest.TestCase):
    def test_nothing(self):
        self.assertEqual(mytools.prompt_section([], {}), "")
        self.assertEqual(mytools.prompt_section(None, {}), "")
        self.assertEqual(mytools.prompt_section(
            None, {"Sop/a": {"label": "A", "knowledge": "tiny"}}), "")

    def test_described_only(self):
        tools = {"Sop/a": {"label": "Alpha", "knowledge": BIG}}
        text = mytools.prompt_section(None, tools)
        self.assertTrue(text.startswith("## The user's own tools"))
        self.assertIn("- `Sop/a` (Alpha): " + BIG, text)
        self.assertIn("Prefer them", text)
        self.assertIn("The description is all you know", text)
        self.assertIn("Do not open, inspect or edit", text)
        self.assertNotIn("private tools", text)
        self.assertNotIn("not loaded", text)

    def test_not_loaded_mark(self):
        tools = {"Sop/a": {"label": "A", "knowledge": BIG},
                 "Sop/b": {"label": "B", "knowledge": BIG}}
        text = mytools.prompt_section(inst("Sop/a"), tools)
        a_line = [l for l in text.split("\n") if "`Sop/a`" in l][0]
        b_line = [l for l in text.split("\n") if "`Sop/b`" in l][0]
        self.assertNotIn("not loaded", a_line)
        self.assertTrue(b_line.endswith("(not loaded in this scene)"))

    def test_undescribed_only(self):
        text = mytools.prompt_section(inst("Sop/x", "Sop/y"), {})
        self.assertTrue(text.startswith("## The user's own tools"))
        self.assertIn("private tools without a description", text)
        self.assertIn("never create, edit or inspect", text.lower())
        self.assertIn("Houdini will refuse them", text)
        self.assertIn("- `Sop/x`", text)
        self.assertNotIn("Prefer them", text)

    def test_both(self):
        tools = {"Sop/a": {"label": "Alpha", "knowledge": BIG}}
        text = mytools.prompt_section(
            inst("Sop/a", "Sop/b", "Dop/c"), tools)
        self.assertIn("- `Sop/a` (Alpha): " + BIG, text)
        self.assertIn("- `Sop/b`", text)
        self.assertIn("- `Dop/c`", text)
        self.assertLess(text.index("`Sop/a`"), text.index("private tools"))
        self.assertNotIn("not loaded", text)

    def test_item_cap(self):
        tools = {"Sop/a": {"label": "A", "knowledge": "w" * 5000}}
        text = mytools.prompt_section(None, tools)
        self.assertIn("w" * 100, text)
        self.assertNotIn("w" * (mytools.ITEM_CAP + 1), text)
        self.assertLessEqual(len(text.split("\n")[2]) if False else
                             max(len(l) for l in text.split("\n")),
                             mytools.ITEM_CAP + 60)

    def test_list_cap(self):
        tools = {"Sop/t%03d" % i: {"label": "T", "knowledge": "k" * 1400}
                 for i in range(20)}
        text = mytools.prompt_section(None, tools)
        listed = text.count("- `Sop/t")
        self.assertLess(listed, 20)
        self.assertIn("and %d more described tools" % (20 - listed), text)
        body = [l for l in text.split("\n") if l.startswith("- `Sop/t")]
        self.assertLessEqual(sum(len(l) + 1 for l in body), mytools.LIST_CAP)

    def test_blocked_cap(self):
        keys = ["Sop/u%03d" % i for i in range(75)]
        text = mytools.prompt_section(inst(*keys), {})
        self.assertEqual(text.count("- `Sop/u"), 60)
        self.assertIn("- and 15 more", text)


class ShortNameTests(unittest.TestCase):
    def test_variants(self):
        cases = {
            "Dop/AbsoluteMadman::BABY_ERODE::1.0": "baby_erode",
            "Sop/my_scatter::1.0": "my_scatter",
            "Sop/my_scatter::2": "my_scatter",
            "Sop/studio::scatter": "scatter",
            "Sop/Scatter": "scatter",
            "Sop/studio::tool::1.2.3": "tool",
            "scatter": "scatter",
            "": "",
        }
        for key, want in cases.items():
            self.assertEqual(mytools.short_name(key), want, key)


if __name__ == "__main__":
    unittest.main()
