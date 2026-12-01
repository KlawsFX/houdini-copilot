"""Round trips of "My recipes" in a real Houdini without a window.

    env -u HOME .venv/Scripts/python.exe tests/real_recipes.py -v

Each test builds a network with plain `hou` calls, captures it as a recipe
(sharing.capture), deletes the originals, rebuilds the recipe (recipes.rebuild),
captures the rebuilt network and expects the two recipes to be the same apart
from top-level names and the order nodes are listed in. Not part of
`unittest discover`: it needs a Houdini licence and no Claude tokens.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None

# Run by hython on its own for the undo test.
UNDO_SCRIPT = r'''
import json
import sys
sys.path.insert(0, @@ROOT@@)
import hou
from houdini_copilot import recipes


def node(name, kind, parent=-1, inputs=()):
    return {"name": name, "type": kind, "parent": parent,
            "inputs": [list(i) for i in inputs], "parms": {}, "flags": []}


record = {"schema": 1, "kind": "build", "houdini": "22.0", "request": "undo me",
          "nodes": [node("rocks", "Object/geo"),
                    node("grid1", "Sop/grid", 0),
                    node("scatter1", "Sop/scatter::2.0", 0, [(0, 1, 0)]),
                    node("crate", "Lop/cube"),
                    node("loose", "Sop/box")]}
before = len(hou.undos.undoLabels())
result = recipes.rebuild(record)
labels = list(hou.undos.undoLabels())[:1]
built = sorted(n.path() for n in hou.node("/obj").allSubChildren()) + [
    n.path() for n in hou.node("/stage").children()]
assert len(hou.undos.undoLabels()) == before + 1, list(hou.undos.undoLabels())
hou.undos.performUndo()
print("RESULT " + json.dumps({
    "enabled": hou.undos.areEnabled(), "labels": labels, "built": built,
    "warnings": result["warnings"],
    "left": [n.path() for n in hou.node("/obj").allSubChildren()],
    "stage_left": [n.path() for n in hou.node("/stage").children()]}))
'''


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def value(code: str, expression: str):
    """The bridge says "success" even when the code raised; Houdini.value
    checks the `executed` flag and raises, so a failure is never silent."""
    return houdini.value(code, expression)


def canon(record: dict) -> list:
    """A recipe as comparable data: paths instead of indexes, top-level names
    replaced by their position, nodes sorted so listing order never matters."""
    nodes = record["nodes"]
    tops = [i for i, n in enumerate(nodes) if n["parent"] < 0]
    names = {i: f"<top{tops.index(i)}>" for i in tops}

    def path(index: int) -> str:
        node = nodes[index]
        if node["parent"] < 0:
            return names[index]
        return path(node["parent"]) + "/" + node["name"]

    out = []
    for i, node in enumerate(nodes):
        out.append({
            "path": path(i), "type": node["type"],
            "inputs": sorted([a, path(b), c] for a, b, c in node["inputs"]),
            "parms": node["parms"], "flags": sorted(node["flags"])})
    return sorted(out, key=lambda n: n["path"])


def roundtrip(build: str) -> dict:
    """Run `build` (which must set `created`, the paths to capture) in
    Houdini, then capture, delete, rebuild and capture again."""
    code = (
        "import json\n"
        "from houdini_copilot import recipes, sharing\n"
        + build +
        "\nrec = sharing.capture(created, 'round trip')\n"
        "assert rec is not None, 'sharing.capture returned nothing'\n"
        "for p in created:\n"
        "    hou.node(p).destroy()\n"
        "res = recipes.rebuild(rec)\n"
        "rec2 = sharing.capture(res['created'], 'round trip')\n")
    out = json.loads(value(
        code, "json.dumps({'rec': rec, 'rec2': rec2, 'res': res})"))
    assert out["rec2"] is not None, f"the rebuilt network was not captured: {out['res']}"
    return out


class RecipeRoundTrips(unittest.TestCase):
    def setUp(self):
        value("from houdini_copilot import guard\n"
              "with guard.trusted():\n"
              "    hou.hipFile.clear(suppress_save_prompt=True)", "1")

    def assertSame(self, out: dict):
        self.assertEqual(out["res"]["warnings"], [])
        self.assertEqual(canon(out["rec2"]), canon(out["rec"]))
        self.assertEqual(out["res"]["count"], len(out["rec"]["nodes"]))

    def test_a_geo_with_wiring_vex_expressions_and_flags(self):
        out = roundtrip(r"""
geo = hou.node('/obj').createNode('geo', 'rocks')
grid = geo.createNode('grid', 'grid1')
grid.parm('sizex').set(12)
scatter = geo.createNode('scatter::2.0', 'scatter1')
scatter.setInput(0, grid)
scatter.parm('npts').set(40)
scatter.parm('seed').setExpression('$F + 3')
wrangle = geo.createNode('attribwrangle', 'size_it')
wrangle.setInput(0, scatter)
wrangle.parm('snippet').set('f@pscale = fit01(rand(@ptnum), 0.1, 0.3);\nv@Cd = {1, 0, 0};')
box = geo.createNode('box', 'rock')
box.parm('sizex').set(0.5)
copy = geo.createNode('copytopoints::2.0', 'copy1')
copy.setInput(0, box)
copy.setInput(1, wrangle)
out_null = geo.createNode('null', 'OUT')
out_null.setInput(0, copy)
out_null.setDisplayFlag(True)
out_null.setRenderFlag(True)
grid.setTemplateFlag(True)
wrangle.bypass(True)
created = [geo.path()]
""")
        self.assertSame(out)
        nodes = {n["name"]: n for n in out["rec2"]["nodes"]}
        self.assertEqual(nodes["scatter1"]["parms"]["npts"], 40)
        self.assertEqual(nodes["scatter1"]["parms"]["seed"], {"expr": "$F + 3"})
        self.assertIn("fit01(rand(@ptnum)", nodes["size_it"]["parms"]["snippet"])
        self.assertIn("bypass", nodes["size_it"]["flags"])
        self.assertIn("template", nodes["grid1"]["flags"])
        self.assertEqual(sorted(f for f in nodes["OUT"]["flags"]), ["display", "render"])
        self.assertNotIn("display", nodes["copy1"]["flags"])
        # The box feeds the first input of copytopoints, the wrangle the second.
        index = {n["name"]: i for i, n in enumerate(out["rec2"]["nodes"])}
        wires = sorted(nodes["copy1"]["inputs"])
        self.assertEqual(wires, [[0, index["rock"], 0], [1, index["size_it"], 0]])

    def test_a_stage_chain(self):
        out = roundtrip(r"""
stage = hou.node('/stage')
cube = stage.createNode('cube', 'crate')
move = stage.createNode('xform', 'move')
move.setInput(0, cube)
move.parm('tx').set(2.5)
move.parm('ty').setExpression('$F * 0.1')
ball = stage.createNode('sphere', 'ball')
merge = stage.createNode('merge', 'combine')
merge.setInput(0, move)
merge.setInput(1, ball)
merge.setDisplayFlag(True)
created = [n.path() for n in (cube, move, ball, merge)]
""")
        self.assertSame(out)
        self.assertTrue(all(n["type"].startswith("Lop/") for n in out["rec2"]["nodes"]))
        self.assertEqual(sorted(out["res"]["created"]),
                         ["/stage/ball", "/stage/combine", "/stage/crate", "/stage/move"])
        move = next(n for n in out["rec2"]["nodes"] if n["name"] == "move")
        self.assertEqual(move["parms"]["ty"], {"expr": "$F * 0.1"})

    def test_a_python_expression_stays_python(self):
        out = roundtrip(r"""
geo = hou.node('/obj').createNode('geo', 'langs')
box = geo.createNode('box', 'box1')
box.parm('sizex').setExpression('hou.frame() * 0.5 + 1', hou.exprLanguage.Python)
box.parm('sizey').setExpression('$F * 2', hou.exprLanguage.Hscript)
created = [geo.path()]
""")
        self.assertSame(out)
        parms = {n["name"]: n["parms"] for n in out["rec"]["nodes"]}["box1"]
        self.assertEqual(parms["sizex"], {"expr": "hou.frame() * 0.5 + 1", "python": True})
        self.assertEqual(parms["sizey"], {"expr": "$F * 2"})          # HScript has no flag
        kinds = value(
            "b = hou.node(%r + '/box1')" % out["res"]["created"][0],
            "[b.parm(n).expressionLanguage().name() for n in ('sizex', 'sizey')]")
        self.assertEqual(kinds, ["Python", "Hscript"])

    def test_nested_subnets(self):
        out = roundtrip(r"""
geo = hou.node('/obj').createNode('geo', 'nest')
box = geo.createNode('box', 'start')
outer = geo.createNode('subnet', 'outer')
outer.setInput(0, box)
inner = outer.createNode('subnet', 'inner')
ball = inner.createNode('sphere', 'ball')
move = inner.createNode('xform', 'move')
move.setInput(0, ball)
move.parm('tx').set(3)
move.setDisplayFlag(True)
tail = outer.createNode('null', 'tail')
tail.setInput(0, inner)
tail.setDisplayFlag(True)
geo.createNode('null', 'end').setInput(0, outer)
created = [geo.path()]
""")
        self.assertSame(out)
        paths = {n["name"]: n["parent"] for n in out["rec2"]["nodes"]}
        names = [n["name"] for n in out["rec2"]["nodes"]]
        self.assertEqual(names[paths["move"]], "inner")
        self.assertEqual(names[paths["inner"]], "outer")
        self.assertEqual(names[paths["outer"]], "nest")

    def test_loose_sops_get_a_container_of_their_own(self):
        out = roundtrip(r"""
geo = hou.node('/obj').createNode('geo', 'holder')
grid = geo.createNode('grid', 'grid1')
scatter = geo.createNode('scatter::2.0', 'scatter1')
scatter.setInput(0, grid)
scatter.parm('npts').set(7)
scatter.setDisplayFlag(True)
created = [grid.path(), scatter.path()]
hou.session.keep_geo = geo.path()
""")
        self.assertSame(out)
        self.assertEqual(len(out["res"]["containers"]), 1)
        holder = out["res"]["containers"][0]
        self.assertEqual(sorted(out["res"]["created"]),
                         [holder + "/grid1", holder + "/scatter1"])

    def test_a_parent_path_is_used_when_the_category_fits(self):
        out = json.loads(value(
            "import json\n"
            "from houdini_copilot import recipes\n"
            "rec = {'schema': 1, 'kind': 'build', 'houdini': '22.0', 'request': 'two',"
            " 'nodes': ["
            "{'name': 'grid1', 'type': 'Sop/grid', 'parent': -1, 'inputs': [], 'parms': {}, 'flags': []},"
            "{'name': 'mountain1', 'type': 'Sop/mountain::2.0', 'parent': -1,"
            " 'inputs': [[0, 0, 0]], 'parms': {}, 'flags': []}]}\n"
            "mine = hou.node('/obj').createNode('geo', 'mine')\n"
            "first = recipes.rebuild(rec, '/obj/mine')\n"
            "second = recipes.rebuild(rec, '/stage')\n"      # does not fit: own container
            "res = {'first': first, 'second': second,"
            " 'objs': sorted(c.path() for c in hou.node('/obj').children())}\n",
            "json.dumps(res)"))
        self.assertEqual(out["first"]["created"], ["/obj/mine/grid1", "/obj/mine/mountain1"])
        self.assertEqual(out["first"]["containers"], [])
        self.assertEqual(out["second"]["warnings"], [])
        self.assertEqual(len(out["second"]["containers"]), 1)
        self.assertEqual(len(out["objs"]), 2)
        self.assertEqual(out["first"]["warnings"], [])

    def test_a_default_child_is_reused_not_duplicated(self):
        out = roundtrip(r"""
net = hou.node('/obj').createNode('dopnet', 'sim')
created = [net.path()]
hou.session.default_kids = sorted(c.name() for c in net.children())
""")
        self.assertSame(out)
        kids = value("1", "hou.session.default_kids")
        rebuilt = out["res"]["created"][0]
        names = value(f"n = hou.node({rebuilt!r})", "sorted(c.name() for c in n.children())")
        self.assertEqual(names, kids)

    def test_an_unknown_type_warns_and_the_rest_is_built(self):
        out = json.loads(value(
            "import json\n"
            "from houdini_copilot import recipes\n"
            "rec = {'schema': 1, 'kind': 'build', 'houdini': '22.0', 'request': 'odd',"
            " 'nodes': ["
            "{'name': 'odd', 'type': 'Object/geo', 'parent': -1, 'inputs': [], 'parms': {}, 'flags': []},"
            "{'name': 'grid1', 'type': 'Sop/grid', 'parent': 0, 'inputs': [],"
            " 'parms': {'rows': 5, 'nosuchparm': 3, 'cols': 'abc'}, 'flags': []},"
            "{'name': 'bogus', 'type': 'Sop/doesnotexist_node', 'parent': 0, 'inputs': [[0, 1, 0]],"
            " 'parms': {}, 'flags': []},"
            "{'name': 'inside', 'type': 'Sop/null', 'parent': 2, 'inputs': [], 'parms': {}, 'flags': []},"
            "{'name': 'scatter1', 'type': 'Sop/scatter::2.0', 'parent': 0,"
            " 'inputs': [[0, 2, 0], [1, 1, 0]], 'parms': {'npts': 9}, 'flags': ['display']}]}\n"
            "res = recipes.rebuild(rec)\n"
            "kids = sorted(c.name() for c in hou.node(res['created'][0]).children())\n"
            "rows = hou.node(res['created'][0] + '/grid1').parm('rows').eval()\n"
            "npts = hou.node(res['created'][0] + '/scatter1').parm('npts').eval()\n",
            "json.dumps({'res': res, 'kids': kids, 'rows': rows, 'npts': npts})"))
        res = out["res"]
        text = "\n".join(res["warnings"])
        self.assertEqual(len(res["created"]), 1)
        self.assertEqual(out["kids"], ["grid1", "scatter1"])
        self.assertEqual(out["rows"], 5)
        self.assertEqual(out["npts"], 9)
        self.assertEqual(res["count"], 3)
        self.assertIn("doesnotexist_node", text)          # the unknown type
        self.assertIn("inside", text)                     # its child is skipped
        self.assertIn("nosuchparm", text)                 # a missing parameter
        self.assertIn("cols", text)                       # a value that does not fit
        self.assertIn("bogus", text)                      # the skipped wire

    def test_one_undo_removes_everything(self):
        """Undo is switched off inside the bridge, so this one runs in its own
        hython, where it is on: one Ctrl+Z must take the whole rebuild away."""
        script = Path(tempfile.mkdtemp()) / "undo_probe.py"
        script.write_text(UNDO_SCRIPT.replace("@@ROOT@@", repr(str(ROOT / "houdini" / "scripts" / "python"))),
                          encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
        run = subprocess.run(
            [headless.find_hython(), str(script)], env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=240,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = [l for l in run.stdout.splitlines() if l.startswith("RESULT ")]
        self.assertTrue(lines, run.stdout[-800:] + run.stderr[-800:])
        out = json.loads(lines[-1][len("RESULT "):])
        self.assertTrue(out["enabled"])
        self.assertEqual(out["warnings"], [])
        self.assertEqual(out["labels"], ["Copilot: rebuild recipe"])
        self.assertEqual(len(out["built"]), 6)       # 3 in the geo, the cube, a new geo and its box
        self.assertEqual(out["left"], [])
        self.assertEqual(out["stage_left"], [])


if __name__ == "__main__":
    unittest.main()
