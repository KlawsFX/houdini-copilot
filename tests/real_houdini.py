"""Tests against a real Houdini without a window. No Claude sign-in, no tokens.

    .venv/Scripts/python.exe tests/real_houdini.py -v

Starts one hython with the bridge (a Houdini licence is used while it runs)
and checks the things the fakes cannot: that every tool the panel offers
exists in the real bridge, that built networks really cook, that errors are
reported, and that a Build can be reverted. Not part of `unittest discover`,
so the offline suite stays licence-free.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
from houdini_copilot import _tools, policy  # noqa: E402

SERVER_SIDE_ONLY = {"get_houdini_connection_status"} | policy.PROXIES
houdini: headless.Houdini | None = None


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def data(reply: dict) -> dict:
    if reply.get("status") != "success":
        raise AssertionError(f"bridge call failed: {str(reply)[:400]}")
    return reply["data"]


def value(code: str, expression: str):
    return houdini.value(code, expression)


class RealHoudini(unittest.TestCase):
    def setUp(self):
        value("from houdini_copilot import guard\n"
              "with guard.trusted():\n"
              "    hou.hipFile.clear(suppress_save_prompt=True)", "1")

    def test_every_offered_tool_exists_in_the_bridge(self):
        commands = {c.split(".")[-1] for c in houdini.commands()["commands"]}
        offered = set(_tools.ALL_TOOLS) - SERVER_SIDE_ONLY
        self.assertEqual(sorted(offered - commands), [])
        self.assertEqual(sorted(commands - set(_tools.ALL_TOOLS)), [],
                         "the bridge has commands the panel does not know; run tools/gen_tools.py")
        self.assertEqual(sorted(policy.READ_ONLY - set(_tools.ALL_TOOLS)), [])

    def test_a_built_chain_cooks(self):
        geo = data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "chain"}))
        self.assertIn("/obj/chain", str(geo))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/chain", "node_type": "box", "name": "box1"}))
        data(houdini.execute("parameters.set_parameter", {
            "node_path": "/obj/chain/box1", "parm_name": "sizex", "value": 4}))
        data(houdini.execute("vex.create_wrangle", {
            "parent_path": "/obj/chain", "vex_code": "@P.y += 2; f@lift = 2;",
            "name": "lift"}))
        data(houdini.execute("nodes.connect_nodes", {
            "source_path": "/obj/chain/box1", "dest_path": "/obj/chain/lift"}))
        points, lowest, has_attrib = value(
            "g = hou.node('/obj/chain/lift').geometry()",
            "[len(g.points()), min(p.position()[1] for p in g.points()),"
            " g.findPointAttrib('lift') is not None]")
        self.assertEqual(points, 8)
        self.assertAlmostEqual(lowest, 1.5)
        self.assertTrue(has_attrib)
        width = value("g = hou.node('/obj/chain/box1').geometry()",
                      "g.boundingBox().sizevec()[0]")
        self.assertAlmostEqual(width, 4)

    def test_bad_vex_is_reported(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "broken"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/broken", "node_type": "box", "name": "box1"}))
        houdini.execute("vex.create_wrangle", {
            "parent_path": "/obj/broken", "vex_code": "@P.y += ;", "name": "bad"})
        houdini.execute("nodes.connect_nodes", {
            "source_path": "/obj/broken/box1", "dest_path": "/obj/broken/bad"})
        value("n = hou.node('/obj/broken/bad')\ntry:\n    n.cook(force=True)\n"
              "except hou.Error:\n    pass", "1")
        found = data(houdini.execute("viewport.find_error_nodes", {"root_path": "/obj"}))
        self.assertIn("/obj/broken/bad", str(found))

    def test_a_missing_node_is_an_error_not_a_crash(self):
        reply = houdini.execute("nodes.get_node_info", {"node_path": "/obj/nope"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertEqual(houdini.rpc("copilot.health", timeout=5)["status"], "ok")

    def test_context_block(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "ctx"}))
        block = value("from houdini_copilot import context", "context.context_block('build')")
        self.assertIn("mode: BUILD", block)
        self.assertIn("hip:", block)
        self.assertIn("frame:", block)

    def test_a_kept_build_becomes_an_anonymised_recipe(self):
        record = value(
            "import json\n"
            "from houdini_copilot import sharing\n"
            "g = hou.node('/obj').createNode('geo', 'boxes')\n"
            "grid = g.createNode('grid', 'grid1')\n"
            "sc = g.createNode('scatter', 'scatter1')\n"
            "sc.setInput(0, grid)\n"
            "sc.parm('npts').set(50)\n"
            "sc.parm('seed').setExpression('$F')\n"
            "w = g.createNode('attribwrangle', 'size')\n"
            "w.setInput(0, sc)\n"
            "w.parm('snippet').set('f@pscale = rand(@ptnum);\\n"
            "// copied from C:/Users/someone/vex/size.vfl')\n"
            "c = g.createNode('filecache', 'cache1')\n"
            "c.setInput(0, w)\n"
            "c.parm('file').set('D:/clients/acme/cache/boxes.$F4.bgeo.sc')\n"
            "w.setDisplayFlag(True)\n"
            "rec = sharing.capture(['/obj/boxes'], "
            "'Scatter boxes like D:/clients/acme/ref.hip for bob@acme.com')",
            "json.dumps(rec)")
        self.assertIsNotNone(record)
        import json
        text = record
        record = json.loads(record)
        for leak in ("acme", "bob", "someone", "D:/", "C:/"):
            self.assertNotIn(leak, text)
        self.assertEqual(record["houdini"].split(".")[0].isdigit(), True)
        nodes = {n["name"]: n for n in record["nodes"]}
        self.assertEqual(nodes["boxes"]["type"], "Object/geo")
        self.assertEqual(nodes["scatter1"]["parms"]["npts"], 50)
        self.assertEqual(nodes["scatter1"]["parms"]["seed"], {"expr": "$F"})
        self.assertIn("rand(@ptnum)", nodes["size"]["parms"]["snippet"])
        self.assertIn("display", nodes["size"]["flags"])
        self.assertNotIn("file", nodes["cache1"]["parms"])   # file paths stay home
        names = [n["name"] for n in record["nodes"]]
        source = names.index("scatter1")
        self.assertIn([0, source, 0], nodes["size"]["inputs"])
        self.assertIn("<path>", record["request"])

    def test_the_assistant_cannot_touch_the_hip_file(self):
        value("hou.node('/obj').createNode('geo', 'keep')", "1")
        target = str(Path(tempfile.gettempdir()) / "copilot_guard_probe.hip").replace("\\", "/")
        for code in ("hou.hipFile.clear(suppress_save_prompt=True)",
                     f"hou.hipFile.save({target!r})",
                     f"hou.hipFile.load({target!r})",
                     "hou.hscript('mnew -f')",
                     f"hou.hscript('mwrite {target}')"):
            reply = houdini.python(code)
            text = str(reply)
            self.assertIn("does not open, replace", text, code)
            self.assertFalse((reply.get("data") or {}).get("executed"), code)
        self.assertFalse(Path(target).exists())
        self.assertTrue(value("1", "hou.node('/obj/keep') is not None"))
        chained = houdini.python(f"hou.hscript('echo x; mwrite {target}')")
        self.assertIn("does not open, replace", str(chained))
        self.assertFalse(Path(target).exists())
        # The denied scene tools are refused as well, and hscript still works.
        reply = houdini.execute("code.execute_hscript", {"command": "echo hello"})
        self.assertIn("hello", str(reply))

    def test_a_screenshot_cannot_be_written_outside_the_captures_folder(self):
        from houdini_copilot import guard
        outside = Path(tempfile.gettempdir()) / "copilot_escape" / "shot.hip"
        value("from houdini_copilot import guard", "guard.install()")
        names = value(
            "from houdini_copilot_bridge import dispatcher\n"
            "from houdini_copilot import guard",
            "['captures' in guard._marks(dispatcher._handler_registry[c]) "
            "for c in guard.CAPTURE_COMMANDS]")
        self.assertEqual(names, [True, True])
        reply = houdini.execute("viewport.capture_network_editor",
                                {"output_path": str(outside).replace("\\", "/")})
        self.assertFalse(outside.exists(), str(reply)[:300])
        self.assertFalse(outside.parent.exists())
        written = str((reply.get("data") or {}).get("output_path", ""))
        if reply.get("status") == "success":   # a windowless Houdini may have no editor
            self.assertTrue(written.startswith(guard.captures_dir().as_posix()), written)
            self.assertTrue(written.endswith("shot.png"), written)

    def test_personal_tools_are_used_only_when_described(self):
        """A real digital asset: off limits until its owner describes it, and
        its insides never part of what is shared."""
        folder = Path(tempfile.mkdtemp())
        hda = (folder / "copilot_probe_tool.hda").as_posix()
        made = value(
            "import os\n"
            "os.environ['HOUDINI_COPILOT_HOME'] = " + repr(folder.as_posix()) + "\n"
            "import importlib\n"
            "from houdini_copilot import runner, mytools, guard, sharing\n"
            "g = hou.node('/obj').createNode('geo', 'maker')\n"
            "sub = g.createNode('subnet', 'probe')\n"
            "inner = sub.createNode('attribwrangle', 'secret_inside')\n"
            "inner.parm('snippet').set('f@secret_sauce = 42;')\n"
            "asset = sub.createDigitalAsset(name='copilot_probe_tool', "
            "hda_file_name=" + repr(hda) + ", description='Probe Tool', "
            "min_num_inputs=0, max_num_inputs=1)\n"
            "d = asset.type().definition()\n"
            "ptg = d.parmTemplateGroup()\n"
            "ptg.append(hou.FloatParmTemplate('strength', 'Erode Strength', 1))\n"
            "d.setParmTemplateGroup(ptg)\n"
            "tools = mytools.installed()\n"
            "mine = [t for t in tools if t['key'] == 'Sop/copilot_probe_tool']",
            "mine")
        self.assertEqual(len(made), 1, made)
        self.assertEqual(made[0]["file"], "copilot_probe_tool.hda")
        self.assertNotIn(folder.as_posix(), str(made))

        # Not described: named as blocked, and Houdini refuses it both ways.
        count = value(
            "from houdini_copilot import mytools, guard\n"
            "blocked = mytools.blocked(mytools.installed(), {})\n"
            "n = guard.set_blocked(['Sop/copilot_probe_tool'])",
            "['Sop/copilot_probe_tool' in blocked, n]")
        self.assertEqual(count, [True, 1])
        reply = houdini.execute("nodes.create_node", {
            "parent_path": "/obj/maker", "node_type": "copilot_probe_tool",
            "name": "sneaky"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("no description", str(reply))
        reply = houdini.python(
            "hou.node('/obj/maker').createNode('copilot_probe_tool', 'sneaky2')")
        self.assertIn("no description", str(reply))
        left = value("1", "[n.name() for n in hou.node('/obj/maker').children()]")
        self.assertNotIn("sneaky", left)
        self.assertNotIn("sneaky2", left)
        self.assertIn("probe", left)            # the user's own instance stays
        # Ordinary nodes are unaffected while a tool is blocked.
        ok = houdini.execute("nodes.create_node", {
            "parent_path": "/obj/maker", "node_type": "box", "name": "fine"})
        self.assertEqual(ok.get("status"), "success", str(ok)[:300])

        # The starter description uses the interface only.
        draft = value("from houdini_copilot import mytools",
                      "mytools.draft_knowledge('Sop/copilot_probe_tool')")
        self.assertIn("Erode Strength", draft)
        self.assertIn("Probe Tool", draft)
        self.assertNotIn("secret", draft)

        # Described: offered with the description, and allowed.
        section, blocked_now = value(
            "from houdini_copilot import mytools, guard\n"
            "tools = {'Sop/copilot_probe_tool': {'label': 'Probe Tool', "
            "'knowledge': 'Erodes the edges of a pyro source. Put it after the source.'}}\n"
            "inst = mytools.installed()\n"
            "blocked = [b for b in mytools.blocked(inst, tools) if 'probe' in b]\n"
            "guard.set_blocked(mytools.blocked(inst, tools))\n"
            "section = mytools.prompt_section(inst, tools)",
            "[section, blocked]")
        self.assertEqual(blocked_now, [])
        self.assertIn("Sop/copilot_probe_tool", section)
        self.assertIn("Erodes the edges", section)
        self.assertNotIn("secret", section)
        ok = houdini.execute("nodes.create_node", {
            "parent_path": "/obj/maker", "node_type": "copilot_probe_tool",
            "name": "allowed"})
        self.assertEqual(ok.get("status"), "success", str(ok)[:300])

        # Shared recipes show the tool as one node, never what is inside it.
        record = value(
            "import json\n"
            "from houdini_copilot import sharing\n"
            "hou.node('/obj/maker/probe').allowEditingOfContents()\n"
            "rec = sharing.capture(['/obj/maker'], 'Erode a source with my tool')",
            "json.dumps(rec)")
        self.assertNotIn("secret", record)
        import json
        names = [n["name"] for n in json.loads(record)["nodes"]]
        self.assertIn("custom_asset1", names)   # the tool shows under a neutral name
        self.assertNotIn("probe", " ".join(names))
        self.assertNotIn("secret_inside", names)
        value("from houdini_copilot import guard\nguard.set_blocked([])\n"
              "hou.hda.uninstallFile(" + repr(hda) + ")", "1")

    def test_every_node_a_playbook_names_exists_in_this_houdini(self):
        from houdini_copilot import playbooks
        books = playbooks.all_playbooks()
        self.assertGreaterEqual(len(books), 15, [b["slug"] for b in books])
        wanted = sorted({node for book in books for node in book["nodes"]})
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
        self.assertEqual(missing, [], "playbooks name node types that do not exist")
        for book in books:
            self.assertTrue(book["nodes"], book["slug"] + " lists no nodes")
            words = len(book["body"].split())
            self.assertTrue(120 <= words <= 700, f"{book['slug']}: {words} words")

    def test_a_pyro_preset_builds_a_setup_that_burns(self):
        built = data(houdini.execute("workflow.setup_pyro_sim", {
            "preset": "Ground Explosion", "name": "blast"}))
        self.assertEqual(built["preset"], "groundexplosion")
        self.assertEqual(built["geo_path"], "/obj/blast")
        self.assertEqual(len(built["solvers"]), 1)
        self.assertEqual(len(built["look_nodes"]), 1)
        self.assertEqual(built["display_node"], built["look_nodes"][0])
        self.assertTrue(built["source_nodes"])
        solver = built["solvers"][0]["path"]
        flame, density, names, mode = houdini.value(
            "import hou\n"
            "solver = hou.node(" + repr(solver) + ")\n"
            "start = int(solver.evalParm('startframe'))\n"
            "for frame in range(start, start + 10):\n"
            "    hou.setFrame(frame)\n"
            "    geo = solver.geometry()\n"
            "peak = {}\n"
            "for prim in geo.prims():\n"
            "    name = prim.attribValue('name')\n"
            "    if name in ('flame', 'density'):\n"
            "        peak[name] = max(prim.allVoxels())\n"
            "look = hou.node(" + repr(built["look_nodes"][0]) + ").geometry()\n"
            "names = [p.attribValue('name') for p in look.prims()]",
            "[peak.get('flame', 0), peak.get('density', 0), names,"
            " hou.updateModeSetting() == hou.updateMode.AutoUpdate]",
            timeout=300)
        self.assertGreater(flame, 0.1, "the explosion has no fire")
        self.assertGreater(density, 0.1, "the explosion has no smoke")
        self.assertIn("scatter", names, "the look node adds no fire glow")
        self.assertTrue(mode, "Houdini was left in Manual update mode")

    def test_every_pyro_preset_exists_in_this_houdini(self):
        count, missing = value(
            "import hou, hrecipes\n"
            "from houdini_copilot_bridge.handlers import workflow_handlers\n"
            "have = ' '.join(hrecipes.recipeNames([hrecipes.RecipeCategory.tool])).split()\n"
            "presets = workflow_handlers.PYRO_PRESETS\n"
            "missing = [n for n in presets\n"
            "           if 'sidefx::recipe::pyro::' + n not in have]",
            "[len(presets), missing]")
        self.assertGreaterEqual(count, 20)
        self.assertEqual(missing, [])

    def test_a_hand_wired_pyro_solver_is_pointed_at_the_presets(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "byhand"}))
        for dry_run in (True, False):
            built = data(houdini.execute("graph.build_network", {
                "parent_path": "/obj/byhand", "dry_run": dry_run, "nodes": [
                    {"type": "pyroburstsource", "name": "burst"},
                    {"type": "pyrosolver", "name": "solver"}]}))
            self.assertTrue(built["valid"])
            self.assertIn("setup_pyro_sim", built.get("hint", ""))
        plain = data(houdini.execute("graph.build_network", {
            "parent_path": "/obj/byhand", "nodes": [{"type": "box", "name": "box1"}]}))
        self.assertNotIn("hint", plain)

    def test_an_unknown_pyro_preset_builds_nothing(self):
        reply = houdini.execute("workflow.setup_pyro_sim", {
            "preset": "supernova", "name": "nova"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("groundexplosion", str(reply))
        self.assertIsNone(value("import hou", "hou.node('/obj/nova')"))

    # Every setup_*_sim tool must build a network that really simulates: a
    # setup that cooks without errors and does not move is the failure these
    # tests are for.

    SOURCES = {
        "sphere": "s = g.createNode('sphere')\ns.parm('type').set('poly')\n"
                  "s.parm('ty').set(3)\ns.parm('freq').set(4)",
        "grid": "s = g.createNode('grid')\ns.parm('ty').set(2)\n"
                "s.parmTuple('size').set((2, 2))\ns.parm('rows').set(20)\n"
                "s.parm('cols').set(20)",
        "line": "s = g.createNode('line')\ns.parm('originy').set(2)\n"
                "s.parmTuple('dir').set((1, 0, 0))\ns.parm('points').set(20)",
    }

    def _source(self, kind: str = "sphere") -> tuple[str, str]:
        """A small source above the ground: its object and SOP paths."""
        value("import hou\ng = hou.node('/obj').createNode('geo', 'src')\n"
              + self.SOURCES[kind]
              + "\ns.setDisplayFlag(True)\ns.setRenderFlag(True)", "1")
        return "/obj/src", "/obj/src/" + kind + "1"

    def _simulate(self, node_path: str, frames: int) -> dict:
        """Step the simulation frame by frame and measure the first and the
        last frame: loose and mesh points (not the one point each volume
        carries), their heights, the pieces, and each volume's peak value
        and height."""
        return houdini.value(
            "import hou\n"
            "node = hou.node(" + repr(node_path) + ")\n"
            "def measure(geo):\n"
            "    volumes, skip = {}, set()\n"
            "    for prim in geo.prims():\n"
            "        if prim.type() in (hou.primType.Volume, hou.primType.VDB):\n"
            "            skip.update(v.point().number() for v in prim.vertices())\n"
            "        if prim.type() == hou.primType.Volume:\n"
            "            box = prim.boundingBox()\n"
            "            volumes[prim.attribValue('name')] = {\n"
            "                'peak': max(prim.allVoxels()),\n"
            "                'height': box.sizevec()[1], 'top': box.maxvec()[1]}\n"
            "    flat = geo.pointFloatAttribValues('P')\n"
            "    ys = [flat[i * 3 + 1] for i in range(len(flat) // 3) if i not in skip]\n"
            "    pieces = 0\n"
            "    if geo.findPrimAttrib('name') is not None and not volumes:\n"
            "        pieces = len(set(geo.primStringAttribValues('name')))\n"
            "    return {'points': len(ys), 'pieces': pieces, 'volumes': volumes,\n"
            "            'mean': sum(ys) / len(ys) if ys else None,\n"
            "            'lowest': min(ys) if ys else None,\n"
            "            'height': max(ys) - min(ys) if ys else None}\n"
            "out = {}\n"
            "for frame in range(1, " + str(frames) + " + 1):\n"
            "    hou.setFrame(frame)\n"
            "    geo = node.geometry()\n"
            "    if frame == 1:\n"
            "        out['first'] = measure(geo)\n"
            "out['last'] = measure(geo)\n"
            "out['errors'] = [[c.path(), str(c.errors())[:200]]\n"
            "                 for c in node.parent().children() if c.errors()]",
            "out", timeout=400)

    def test_the_rbd_setup_breaks_falls_and_lands(self):
        source, _ = self._source("sphere")
        built = data(houdini.execute("workflow.setup_rbd_sim", {
            "geo_path": source, "name": "rbd"}))
        sim = self._simulate(built["cache_path"], 24)
        self.assertEqual(sim["errors"], [])
        self.assertGreater(sim["first"]["pieces"], 1, "the source was not fractured")
        self.assertLess(sim["last"]["mean"], sim["first"]["mean"] - 0.5,
                        "the pieces did not fall")
        self.assertGreater(sim["last"]["lowest"], -0.05,
                           "the pieces fell through the ground")

    def test_the_flip_setup_pours_fluid_that_the_tank_holds(self):
        _, sop = self._source("sphere")
        built = data(houdini.execute("workflow.setup_flip_sim", {
            "source_geo": sop, "particle_sep": 0.1, "name": "flip"}))
        self.assertTrue(built["source_geo_found"])
        sim = self._simulate(built["cache_path"], 24)
        self.assertEqual(sim["errors"], [])
        self.assertGreater(sim["first"]["points"], 500, "no fluid was emitted")
        self.assertGreater(sim["last"]["points"], sim["first"]["points"],
                           "the source stopped emitting")
        self.assertLess(sim["last"]["lowest"], sim["first"]["lowest"] - 1.0,
                        "the fluid did not fall")
        self.assertGreater(sim["last"]["lowest"], -0.2,
                           "the fluid fell through the floor of the tank")
        self.assertIn("surface", sim["last"]["volumes"])

    def test_every_vellum_setup_falls_and_lands(self):
        cases = (("cloth", "grid", {"bend", "distance"}),
                 ("hair", "line", {"bendtwist", "stretchshear"}),
                 ("softbody", "sphere", {"bend", "distance"}),
                 ("grain", "sphere", set()))
        for kind, shape, wanted in cases:
            with self.subTest(sim_type=kind):
                self.setUp()
                source, sop = self._source(shape)
                built = data(houdini.execute("workflow.setup_vellum_sim", {
                    "geo_path": source, "sim_type": kind, "name": "vel"}))
                self.assertTrue(built["ground_plane"])
                sim = self._simulate(built["cache_path"], 24)
                self.assertEqual(sim["errors"], [])
                self.assertLess(sim["last"]["mean"], sim["first"]["mean"] - 0.5,
                                kind + " did not fall")
                self.assertGreater(sim["last"]["lowest"], -0.05,
                                   kind + " fell through the ground")
                types, source_points = value(
                    "import hou\n"
                    "cons = hou.node(" + repr(built["solver_path"]) + ").geometry(1)\n"
                    "types = sorted(set(cons.primStringAttribValues('type')))"
                    " if cons.findPrimAttrib('type') else []\n"
                    "count = len(hou.node(" + repr(sop) + ").geometry().points())",
                    "[types, count]")
                self.assertTrue(wanted <= set(types), f"{kind}: constraints {types}")
                if kind == "softbody":
                    self.assertGreater(sim["last"]["height"], 1.0,
                                       "the soft body collapsed flat")
                if kind == "grain":
                    self.assertGreater(sim["first"]["points"], source_points,
                                       "the shape was not filled with grains")

    def test_an_unknown_vellum_type_builds_nothing(self):
        source, _ = self._source("grid")
        reply = houdini.execute("workflow.setup_vellum_sim", {
            "geo_path": source, "sim_type": "jelly", "name": "vel"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIsNone(value("import hou", "hou.node('/obj/vel')"))

    def test_the_plain_pyro_setup_makes_smoke_that_rises(self):
        _, sop = self._source("sphere")
        built = data(houdini.execute("workflow.setup_pyro_sim", {
            "source_geo": sop, "name": "smoke"}))
        self.assertEqual(built["approach"], "sop")
        self.assertEqual(built["display_node"], built["look_path"])
        sim = self._simulate(built["cache_path"], 12)
        self.assertEqual(sim["errors"], [])
        first, last = sim["first"]["volumes"], sim["last"]["volumes"]
        self.assertGreater(last["density"]["peak"], 0.1, "the source emits no smoke")
        self.assertGreater(last["density"]["top"], first["density"]["top"] + 1.0,
                           "the smoke did not rise")
        self.assertGreater(last["vel.y"]["peak"], 1.0, "nothing is moving")

    def test_revert_removes_what_a_build_made(self):
        value("from houdini_copilot import checkpoint\n"
              "hou.node('/obj').createNode('geo', 'mine')\n"
              "hou.session.cp = checkpoint.begin()", "1")
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "built"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/built", "node_type": "sphere", "name": "ball"}))
        summary, message, left = value(
            "cp = hou.session.cp\ncp.close()\nsummary = cp.summary()\nmessage = cp.revert()",
            "[summary, message, [c.name() for c in hou.node('/obj').children()]]")
        self.assertEqual(summary, "1 new node")
        self.assertTrue(message.startswith(("Reverted", "Removed")), message)
        self.assertEqual(left, ["mine"], message)

    def test_reverting_an_older_build_undoes_the_later_ones_first(self):
        value("from houdini_copilot import checkpoint\n"
              "hou.node('/obj').createNode('geo', 'mine')\n"
              "hou.session.cps = [checkpoint.begin()]", "1")
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "first"}))
        value("from houdini_copilot import checkpoint\n"
              "hou.session.cps[0].close()\n"
              "hou.session.cps.append(checkpoint.begin())", "1")
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/first", "node_type": "sphere", "name": "ball"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "second"}))
        messages, left = value(
            "hou.session.cps[1].close()\n"
            "messages = [cp.revert() for cp in reversed(hou.session.cps)]",
            "[messages, [c.name() for c in hou.node('/obj').children()]]")
        self.assertTrue(all(m.startswith(("Reverted", "Removed")) for m in messages), messages)
        self.assertEqual(left, ["mine"], messages)

    # What a result costs the model to read (see tests/test_tokens.py).

    def test_a_node_card_lists_parameters_as_rows(self):
        card = data(houdini.execute("graph.get_node_card", {"node_type": "scatter"}))
        self.assertEqual(card["parm_columns"][:4], ["name", "label", "type", "default"])
        rows = {row[0]: row for row in card["parms"]}
        self.assertEqual(rows["npts"][1:4], ["Force Total Count", "Int", 1000])
        self.assertTrue(all(isinstance(row, list) for row in card["parms"]))
        self.assertLessEqual(len(card["help"]), 2600)
        bare = data(houdini.execute("graph.get_node_card", {
            "node_type": "scatter", "include_help": False, "parm_filter": "seed"}))
        self.assertNotIn("help", bare)
        self.assertEqual([row[0] for row in bare["parms"]],
                         ["seed", "overrideprimseed", "primseedattrib"])
        self.assertLess(len(json.dumps(bare)), 600)

    def test_a_long_parameter_list_is_given_in_brief(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "sim"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/sim", "node_type": "pyrosolver", "name": "solver"}))
        everything = data(houdini.execute("parameters.get_parameter_schema", {
            "node_path": "/obj/sim/solver"}))
        self.assertGreater(everything["parameter_count"], 40)
        self.assertIn("filter", everything["note"])
        self.assertFalse(any("min" in p or "menu" in p for p in everything["parameters"]))
        # Before: 600 characters a parameter. Now a name, a label, a type, a default.
        self.assertLess(len(json.dumps(everything)) / everything["parameter_count"], 130)
        few = data(houdini.execute("parameters.get_parameter_schema", {
            "node_path": "/obj/sim/solver", "filter": "divsize"}))
        self.assertNotIn("note", few)
        voxel = {p["name"]: p for p in few["parameters"]}["divsize"]
        self.assertIn("min", voxel)
        self.assertNotIn("num_components", voxel)   # one component: not said

    def test_node_info_lists_only_what_was_changed(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "shape"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/shape", "node_type": "box", "name": "box1"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/shape", "node_type": "null", "name": "OUT"}))
        data(houdini.execute("nodes.connect_nodes", {
            "source_path": "/obj/shape/box1", "dest_path": "/obj/shape/OUT"}))
        data(houdini.execute("parameters.set_parameter", {
            "node_path": "/obj/shape/box1", "parm_name": "sizex", "value": 4}))
        info = data(houdini.execute("nodes.get_node_info", {"node_path": "/obj/shape/box1"}))
        # sizey and sizez are at their default of 1 and are not listed.
        self.assertEqual(info["non_default_parameters"], {"sizex": 4.0})
        self.assertEqual(info["outputs"], ["/obj/shape/OUT"])
        out = data(houdini.execute("nodes.get_node_info", {"node_path": "/obj/shape/OUT"}))
        self.assertEqual(out["inputs"], ["/obj/shape/box1"])

    def test_a_healthy_network_verifies_in_one_short_line_a_node(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "tidy"}))
        for name in ("box", "null"):
            data(houdini.execute("nodes.create_node", {
                "parent_path": "/obj/tidy", "node_type": name, "name": name + "1"}))
        houdini.execute("vex.create_wrangle", {
            "parent_path": "/obj/tidy", "vex_code": "@P.y += ;", "name": "bad"})
        houdini.execute("nodes.connect_nodes", {
            "source_path": "/obj/tidy/box1", "dest_path": "/obj/tidy/bad"})
        value("try:\n    hou.node('/obj/tidy/bad').cook(force=True)\n"
              "except hou.Error:\n    pass", "1")
        report = data(houdini.execute("graph.verify_network", {"parent_path": "/obj/tidy"}))
        nodes = {n["path"]: n for n in report["nodes"]}
        self.assertEqual(sorted(nodes["/obj/tidy/null1"]), ["path", "type"])
        self.assertTrue(nodes["/obj/tidy/bad"]["errors"])
        self.assertEqual(report["error_nodes"], ["/obj/tidy/bad"])
        self.assertFalse(report["healthy"])


if __name__ == "__main__":
    unittest.main()
