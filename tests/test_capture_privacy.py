"""What a captured build recipe and a downloaded pack may and may not hold.

No Houdini and no network: `hou` is a minimal fake and urlopen is mocked.
Run:  .venv/Scripts/python.exe -m unittest tests.test_capture_privacy
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "houdini" / "scripts" / "python"
sys.path.insert(0, str(PACKAGE))
os.environ["HOUDINI_COPILOT_HOME"] = tempfile.mkdtemp()
os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""

from houdini_copilot import mytools, sharing, sharing_schema  # noqa: E402

HFS = "C:/Program Files/Side Effects Software/Houdini 22.0.368"
STOCK_LIB = HFS + "/houdini/otls/OPlibSop.hda"
LABS_LIB = "C:/Users/someone/Documents/houdini22.0/packages/sidefx_packages/labs/x.hda"
STUDIO_LIB = "D:/AcmeVFX/otls/jdoe_tools.hda"
CUSTOM_KEY = "acmevfx::jdoe_scatter::1.0"


# ------------------------------------------------------------------- fakes

class OperationFailed(Exception):
    pass


PTYPE = SimpleNamespace(Button="Button", Folder="Folder", FolderSet="FolderSet",
                        Label="Label", Separator="Separator", Ramp="Ramp",
                        Data="Data", String="String", Float="Float")
STYPE = SimpleNamespace(Regular="Regular", FileReference="File",
                        NodeReference="Node", NodeReferenceList="Nodes")
LANG = SimpleNamespace(Python="py", Hscript="hs")


class Category:
    def __init__(self, name):
        self._name, self.types = name, {}

    def name(self):
        return self._name

    def nodeTypes(self):
        return self.types


class Definition:
    def __init__(self, library):
        self.library = library

    def libraryFilePath(self):
        return self.library

    def description(self):
        return "A tool"


class NodeType:
    def __init__(self, category, name, library=None):
        self._category, self._name = category, name
        self._definition = Definition(library) if library else None
        category.types[name] = self

    def category(self):
        return self._category

    def name(self):
        return self._name

    def definition(self):
        return self._definition

    def description(self):
        return self._name


class Template:
    def __init__(self, kind, string_type=None):
        self._kind, self._string = kind, string_type

    def type(self):
        return self._kind

    def stringType(self):
        return self._string


class Parm:
    def __init__(self, name, value, kind="Float", string_type="Regular",
                 expression=None, python=False, spare=False):
        self._name, self.value, self.kind = name, value, kind
        self.string_type, self.expr, self.python = string_type, expression, python
        self.spare = spare

    def isSpare(self):
        return self.spare

    def name(self):
        return self._name

    def parmTemplate(self):
        return Template(self.kind, self.string_type)

    def isAtDefault(self):
        return False

    def expression(self):
        if self.expr is None:
            raise OperationFailed()
        return self.expr

    def expressionLanguage(self):
        return LANG.Python if self.python else LANG.Hscript

    def unexpandedString(self):
        return self.value

    def eval(self):
        return self.value


class Node:
    _ids = 0

    def __init__(self, name, node_type, parent=None, parms=(), inputs=()):
        Node._ids += 1
        self._id, self._name, self._type = Node._ids, name, node_type
        self._parent, self._parms, self.inputs = parent, list(parms), list(inputs)
        self.children = []
        if parent is not None:
            parent.children.append(self)

    def name(self):
        return self._name

    def type(self):
        return self._type

    def parent(self):
        return self._parent

    def sessionId(self):
        return self._id

    def isLockedHDA(self):
        return False

    def allSubChildren(self, recurse_in_locked_nodes=False):
        for child in self.children:
            yield child
            yield from child.allSubChildren()

    def errors(self):
        return ()

    def parms(self):
        return self._parms

    def inputConnections(self):
        return [SimpleNamespace(
            inputNode=lambda s=source: s, inputIndex=lambda i=i: i,
            outputIndex=lambda: 0) for i, source in enumerate(self.inputs)]

    def __getattr__(self, name):
        if name.startswith("is") and name.endswith(("Set", "Bypassed")):
            return lambda: False
        raise AttributeError(name)


class FakeHou:
    parmTemplateType, stringParmType, exprLanguage = PTYPE, STYPE, LANG
    OperationFailed = OperationFailed

    def __init__(self):
        self.sop, self.obj = Category("Sop"), Category("Object")
        self.cats = {"Sop": self.sop, "Object": self.obj}
        self.nodes = {}
        self.text = SimpleNamespace(expandString=lambda _name: HFS)
        NodeType(self.obj, "geo")
        self.root = Node("obj", NodeType(self.obj, "manager"))

    def nodeTypeCategories(self):
        return self.cats

    def applicationVersion(self):
        return (22, 0, 368)

    def node(self, path):
        return self.nodes.get(path)

    def network(self, sop_types, parms_for=None):
        """/obj/<name> with one node per (node name, NodeType, parms, wires)."""
        top = Node("rocks", self.obj.types["geo"], self.root)
        self.nodes["/obj/rocks"] = top
        made = []
        for name, node_type, parms, wires in sop_types:
            made.append(Node(name, node_type, top, parms,
                             [made[w] for w in wires]))
        return top, made


def capture_with(fake, created, request="Make a thing"):
    with unittest.mock.patch.object(sharing, "hou", fake), \
            unittest.mock.patch.object(mytools, "hou", fake):
        return sharing.capture(created, request)


# ------------------------------------------------------------ capture: types

class CustomAssetTypes(unittest.TestCase):
    def setUp(self):
        self.hou = FakeHou()
        self.box = NodeType(self.hou.sop, "box")
        self.scatter2 = NodeType(self.hou.sop, "scatter::2.0")
        self.labs = NodeType(self.hou.sop, "labs::lightning::1.0", LABS_LIB)
        self.hfs_hda = NodeType(self.hou.sop, "sidefx::mirror::1.0", STOCK_LIB)
        self.kine = NodeType(self.hou.sop, "kinefx::skeleton", STOCK_LIB)
        self.custom = NodeType(self.hou.sop, CUSTOM_KEY, STUDIO_LIB)
        self._mytools_home = tempfile.mkdtemp()

    def capture(self, nodes, request="Scatter things"):
        top, _ = self.hou.network(nodes)
        return capture_with(self.hou, [top.name().join(["/obj/", ""])], request)

    def described(self, described):
        """Run with the studio asset described (or not) in My tools."""
        tools = ({f"Sop/{CUSTOM_KEY}": {"label": "Jdoe scatter",
                                        "knowledge": "Scatters points evenly on a surface; put it after the source."}}
                 if described else {})
        return unittest.mock.patch.object(mytools, "load", return_value=tools)

    def nodes(self, rec):
        return rec["nodes"]

    def test_a_studio_asset_never_shows_its_real_name(self):
        parms = [Parm("npts", 50)]
        with self.described(False):
            rec = self.capture([("sc", self.box, [], []),
                                ("kyri", self.custom, parms, [0])])
        text = json.dumps(rec)
        for leak in ("acmevfx", "jdoe", "scatter", "1.0", "::"):
            self.assertNotIn(leak, text)
        types = [n["type"] for n in rec["nodes"]]
        self.assertIn("Sop/custom_asset", types)

    def test_an_undescribed_tool_shows_no_settings(self):
        parms = [Parm("npts", 50), Parm("client", "AcmeVFX hero")]
        with self.described(False):
            rec = self.capture([("sc", self.box, [], []),
                                ("kyri", self.custom, parms, [0])])
        custom = [n for n in rec["nodes"] if n["type"] == "Sop/custom_asset"][0]
        self.assertEqual(custom["parms"], {})

    def test_a_described_tool_is_shown_as_used_with_its_settings(self):
        parms = [Parm("npts", 50), Parm("seed", 7)]
        with self.described(True):
            rec = self.capture([("sc", self.box, [], []),
                                ("kyri", self.custom, parms, [0])])
        custom = [n for n in rec["nodes"] if n["type"] == "Sop/custom_asset"][0]
        self.assertEqual(custom["parms"], {"npts": 50, "seed": 7})
        self.assertEqual(custom["inputs"], [[0, 1, 0]])
        self.assertNotIn("jdoe", json.dumps(rec).lower())
        self.assertNotIn("acmevfx", json.dumps(rec).lower())

    def test_the_inside_of_a_custom_asset_stays_home(self):
        top, made = self.hou.network([("a", self.box, [], []),
                                      ("tool", self.custom, [], [0])])
        inner = Node("secret_inside", self.box, made[1], [Parm("sizex", 3)])
        self.assertIs(inner.parent(), made[1])
        with self.described(True):
            rec = capture_with(self.hou, ["/obj/rocks"])
        self.assertNotIn("secret", json.dumps(rec))
        self.assertEqual(len(rec["nodes"]), 3)      # geo, box, the tool

    def test_stock_types_stay_as_they_are(self):
        with self.described(False):
            rec = self.capture([
                ("a", self.box, [], []), ("b", self.scatter2, [Parm("npts", 5)], [0]),
                ("c", self.labs, [], [1]), ("d", self.hfs_hda, [], [2]),
                ("e", self.kine, [], [3])])
        types = {n["type"] for n in rec["nodes"]}
        self.assertTrue({"Sop/box", "Sop/scatter::2.0", "Sop/labs::lightning::1.0",
                         "Sop/sidefx::mirror::1.0", "Sop/kinefx::skeleton"} <= types,
                        types)
        self.assertNotIn("Sop/custom_asset", types)

    def test_custom_nodes_get_neutral_names_and_stock_ones_keep_theirs(self):
        with self.described(True):
            rec = self.capture([("hero_rocks", self.box, [], []),
                                ("jdoe_scatter1", self.custom, [], [0]),
                                ("jdoe_scatter2", self.custom, [], [1])])
        names = [n["name"] for n in rec["nodes"]]
        self.assertEqual(names, ["rocks", "hero_rocks",
                                 "custom_asset1", "custom_asset2"])
        self.assertNotIn("jdoe", json.dumps(rec))


# ------------------------------------------------- capture: code and values

class CodeAndValues(unittest.TestCase):
    def setUp(self):
        self.hou = FakeHou()
        self.box = NodeType(self.hou.sop, "box")
        self.wrangle = NodeType(self.hou.sop, "attribwrangle")

    def capture(self, parms, request="Wrangle it"):
        top, _ = self.hou.network([("a", self.box, [], []),
                                   ("w", self.wrangle, parms, [0])])
        with unittest.mock.patch.object(mytools, "load", return_value={}):
            rec = capture_with(self.hou, ["/obj/rocks"], request)
        self.assertIsNotNone(rec)
        return rec, {n["name"]: n for n in rec["nodes"]}["w"]["parms"]

    def test_file_names_in_vex_do_not_survive(self):
        code = ('s@f = "renders/acme_job42/out.exr";\n'
                "s@g = 'textures/AcmeLogo.png';\n"
                "f@pscale = rand(@ptnum);")
        rec, parms = self.capture([Parm("snippet", code, "String")])
        self.assertNotIn("acme", json.dumps(rec).lower())
        self.assertNotIn("out.exr", json.dumps(rec))
        self.assertIn("rand(@ptnum)", parms["snippet"])

    def test_absolute_node_paths_in_code_and_expressions_do_not_survive(self):
        code = ('float h = point("/obj/ClientX_shot/geo1", 0, "P", 1);\n'
                "chs('/obj/ClientX_shot/ctrl/mode');\nf@a = h;")
        rec, parms = self.capture([
            Parm("snippet", code, "String"),
            Parm("tx", None, expression='ch("/obj/ClientX_shot/ctrl/tx")'),
            Parm("ty", None, expression="hou.node('/obj/ClientX_shot/geo1').evalParm('x')",
                 python=True),
            Parm("tz", None, expression="point(/obj/ClientX_shot/geo1, 0, P, 1)")])
        text = json.dumps(rec)
        self.assertNotIn("ClientX", text)
        self.assertIn("f@a = h;", parms["snippet"])
        for key in ("tx", "tz"):   # a python one may be dropped whole by the schema
            self.assertIn("expr", parms[key])

    def test_string_parms_that_name_files_or_nodes_are_dropped(self):
        rec, parms = self.capture([
            Parm("file", "renders/acme_job42/out.exr", "String"),
            Parm("path", "/obj/ClientX_shot/geo1", "String"),
            Parm("group", "left_side", "String"),
            Parm("blob", "x", "String", string_type="File")])
        self.assertEqual(parms, {"group": "left_side"})
        self.assertNotIn("acme", json.dumps(rec))

    def test_spare_parameters_are_never_captured(self):
        rec, parms = self.capture([
            Parm("jdoe_acme_scale", 2.5, spare=True),
            Parm("jdoe_note", "left_side", "String", spare=True),
            Parm("seed", 7)])
        self.assertEqual(parms, {"seed": 7})
        self.assertNotIn("jdoe", json.dumps(rec))

    def test_path_like_and_host_like_one_liners_are_dropped(self):
        private = ["/AcmeCorp_Hero/geo/body", "$ACME_ROOT/textures", "~/work/acme",
                   "acme_show/sh010/comp", "D:", r"C:\Acme\x", r"\\srv\share",
                   "studio-gpu01.acme.local:11434", "gpu01.acme.local", "host.example.com"]
        keep = ["piece*", "@name=wall_*", "P Cd N", "0-10", "scatter::2.0", "1.5",
                "left_side", "Cd", "v.x", "a/b", "group1 group2"]
        parms = [Parm(f"p{i}", text, "String") for i, text in enumerate(private + keep)]
        rec, got = self.capture(parms)
        text = json.dumps(rec)
        for leak in ("Acme", "acme", "gpu01", "11434", "example.com"):
            self.assertNotIn(leak, text)
        self.assertEqual(sorted(got.values()), sorted(keep))

    def test_name_and_port_one_liners_are_dropped(self):
        private = ["render-farm-07:8080", "gpu01:11434", "Node7:99"]
        keep = ["qwen2.5-coder:7b", "10:30", "scatter::2.0", "left_side", "a:b", "x:1"]
        parms = [Parm(f"p{i}", text, "String") for i, text in enumerate(private + keep)]
        rec, got = self.capture(parms)
        text = json.dumps(rec)
        for leak in ("render-farm", "gpu01", "11434", "8080", "Node7"):
            self.assertNotIn(leak, text)
        self.assertEqual(sorted(got.values()), sorted(keep))

    def test_a_described_tool_keeps_no_spare_parameters_either(self):
        custom = NodeType(self.hou.sop, CUSTOM_KEY, STUDIO_LIB)
        top, _ = self.hou.network([("a", self.box, [], []), ("t", custom, [
            Parm("npts", 50), Parm("jdoe_hero_scale", 3, spare=True)], [0])])
        tools = {f"Sop/{CUSTOM_KEY}": {
            "label": "Jdoe scatter",
            "knowledge": "Scatters points evenly on a surface; put it after the source."}}
        with unittest.mock.patch.object(mytools, "load", return_value=tools):
            rec = capture_with(self.hou, ["/obj/rocks"])
        node = [n for n in rec["nodes"] if n["type"] == "Sop/custom_asset"][0]
        self.assertEqual(node["parms"], {"npts": 50})

    def test_comments_in_code_do_not_survive(self):
        code = "// for ClientX hero shot\nf@a = 1;\n/* AcmeVFX secret */\n"
        rec, parms = self.capture([Parm("snippet", code, "String")])
        self.assertNotIn("ClientX", json.dumps(rec))
        self.assertNotIn("AcmeVFX", json.dumps(rec))
        self.assertIn("f@a = 1;", parms["snippet"])

    def test_ipv6_addresses_are_scrubbed(self):
        code = 's@host = "2001:db8:85a3::8a2e:370:7334";\ns@l = "fe80::1";\ns@m = "::1";'
        request = "Send to 2001:db8::ff00:42:8329 please"
        rec, _ = self.capture([Parm("snippet", code, "String")], request)
        text = json.dumps(rec)
        for leak in ("2001", "db8", "fe80", "8329", "::1"):
            self.assertNotIn(leak, text)
        self.assertIn("<ip>", text)

    def test_versioned_type_words_are_not_taken_for_addresses(self):
        rec, parms = self.capture(
            [Parm("snippet", "// x\nf@a = 1; // add::2 is mine\n", "String")],
            "use the add::2.0 node and scatter::2.0")
        self.assertIn("scatter::2.0", rec["request"])
        self.assertIn("add::2.0", rec["request"])


# --------------------------------------------------------------------- packs

def wait_until(test, seconds=15):
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        time.sleep(0.02)
    return test()


def good_record(request="Scatter points on a grid"):
    return {"schema": 1, "kind": "build", "houdini": "22.0", "request": request,
            "nodes": [{"name": "geo1", "type": "Object/geo", "parent": -1,
                       "inputs": [], "parms": {}, "flags": []},
                      {"name": "grid1", "type": "Sop/grid", "parent": 0,
                       "inputs": [], "parms": {"sizex": 4}, "flags": []}]}


class Response:
    def __init__(self, data, headers=None):
        self.data, self.headers, self.status = data, headers or {}, 200
        self._io = io.BytesIO(data)

    def read(self, n=-1):
        return self._io.read(n)

    read1 = read

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class PackTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.pack = self.base / "shared" / "pack.jsonl"
        self.patches = [
            unittest.mock.patch.object(sharing, "READ_SHARED", True),
            unittest.mock.patch.object(sharing, "pack_path", lambda: self.pack),
            unittest.mock.patch.object(sharing, "available", lambda: True),
            unittest.mock.patch.object(sharing, "prefs", lambda: {
                "share": True, "noticed": True, "offline": False}),
            unittest.mock.patch.object(sharing, "endpoint", lambda: "http://127.0.0.1:9")]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)

    def sync(self, data: bytes):
        with unittest.mock.patch.object(
                sharing, "open_url", return_value=Response(data)):
            return sharing.sync_pack(force=True)

    def leftovers(self):
        return [p.name for p in self.pack.parent.iterdir()
                if p.name not in (self.pack.name, self.pack.with_suffix(".etag").name,
                                  self.pack.with_suffix(".rules").name)]

    def lines(self):
        return [json.loads(x) for x in self.pack.read_text(encoding="utf-8").splitlines()]

    def test_an_oversized_line_and_a_wrong_typed_record_are_skipped(self):
        huge = b'{"schema": 1, "pad": "' + b"x" * (sharing.MAX_LINE + 10) + b'"}'
        wrong = json.dumps({**good_record(), "nodes": [
            {"name": "a", "type": "Sop/box", "parent": -1, "inputs": 7}, 5]}).encode()
        weird = json.dumps({**good_record(), "nodes": 3}).encode()
        data = b"\n".join([huge, wrong, weird, b"not json", b"[1,2]",
                           json.dumps(good_record("first good")).encode(),
                           json.dumps(good_record("second good")).encode()])
        self.assertTrue(self.sync(data))
        self.assertEqual([r["request"] for r in self.lines()],
                         ["first good", "second good"])
        self.assertEqual(self.leftovers(), [])

    def test_a_pack_with_no_valid_record_keeps_the_old_pack(self):
        self.assertTrue(self.sync(json.dumps(good_record("old one")).encode()))
        before = self.pack.read_text(encoding="utf-8")
        for bad in (b"", b"garbage\n\x00\xff", b'{"schema": 1, "nodes": 3}\n[]'):
            self.assertTrue(self.sync(bad))
            self.assertEqual(self.pack.read_text(encoding="utf-8"), before)
        self.assertEqual(self.leftovers(), [])

    def test_the_first_pack_may_be_empty(self):
        self.assertTrue(self.sync(b""))
        self.assertEqual(self.pack.read_text(encoding="utf-8"), "")

    def test_a_failed_write_leaves_no_partial_file(self):
        self.assertTrue(self.sync(json.dumps(good_record("old one")).encode()))
        before = self.pack.read_text(encoding="utf-8")
        with unittest.mock.patch.object(os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.sync(json.dumps(good_record("new one")).encode())
        self.assertEqual(self.pack.read_text(encoding="utf-8"), before)
        self.assertEqual(self.leftovers(), [])

    def test_search_survives_a_corrupt_pack(self):
        self.pack.parent.mkdir(parents=True)
        corrupt = [b"\xff\xfe\x00 not utf8", b"123", b'"text"', b"null",
                   b'{"request": 5, "nodes": 4}', b'{"nodes": []}',
                   b"x" * (sharing.MAX_LINE + 5),
                   json.dumps(good_record("scatter points on a grid")).encode()]
        self.pack.write_bytes(b"\n".join(corrupt))
        sharing.search_pack("scatter grid", path=self.pack)    # starts the check
        wait_until(lambda: sharing._stamp_current(self.pack))
        found = sharing.search_pack("scatter grid", path=self.pack)
        self.assertIn("Recipe 1", found)
        self.assertIn("scatter points on a grid", found)

    def test_search_survives_a_corrupt_local_recipe(self):
        local = self.pack.parent.parent / "local"
        local.mkdir(parents=True)
        (local / "a.json").write_text('{"record": {"nodes": [{"inputs": 5}]}}')
        (local / "b.json").write_bytes(b"\xff\xfe")
        (local / "c.json").write_text(json.dumps(
            {"record": {**good_record(), "nodes": [{"name": 1}]}}))
        (local / "d.json").write_text(json.dumps({"record": good_record("kept grid")}))
        self.pack.parent.mkdir(parents=True)
        self.pack.write_text("")
        self.assertIn("kept grid", sharing.search_pack("grid", path=self.pack))


if __name__ == "__main__":
    unittest.main()
