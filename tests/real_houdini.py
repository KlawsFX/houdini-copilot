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

SERVER_SIDE_ONLY = {"get_houdini_connection_status", "wait_job", "stop_job"} | policy.PROXIES
# Tools whose bridge command has another name.
COMMANDS = {
    "search_polyhaven": "polyhaven.search",
    "import_polyhaven": "polyhaven.import_asset",
    "generate_3d": "model3d.generate",
    "generate_3d_status": "model3d.status",
    "collect_generation": "fal.collect",
    "look_at": "pictures.look",
    "check_shots_match": "pictures.match_shots",
    "setup_effect": "setup.effect",
    "start_job": "jobs.start",
}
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
        full = set(houdini.commands()["commands"])
        self.assertEqual(sorted(set(COMMANDS.values()) - full), [])
        self.assertEqual(sorted(set(COMMANDS) - set(_tools.ALL_TOOLS)), [])
        commands = {c.split(".")[-1] for c in full - set(COMMANDS.values())}
        offered = set(_tools.ALL_TOOLS) - SERVER_SIDE_ONLY - set(COMMANDS)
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
            # A workflow fits in 700 words; the playbooks that are a table of
            # recipes per scene or shot get 1000, and the two that also carry
            # the look rig's arguments and limits 1100. The character budget
            # (tests.test_look) is the one that counts tokens.
            most = 1100 if book["slug"] in ("lighting-scenes", "cinematography") else 1000
            self.assertTrue(120 <= words <= most, f"{book['slug']}: {words} words")

    def test_the_material_report_reads_values_textures_and_what_stands_out(self):
        folder = Path(tempfile.mkdtemp()).as_posix()
        for name in ("wood_color.jpg", "wood_rough.exr", "wood_n.1001.exr", "grit.exr"):
            Path(folder, name).write_bytes(b"")
        value('''
import voptoolutils
stage = hou.node("/stage")
ball = stage.createNode("sphere", "ball"); ball.parm("primpath").set("/world/ball")
floor = stage.createNode("sopcreate", "floor"); floor.parm("pathprefix").set("/world/floor")
inner = floor.node("sopnet/create")
grid = inner.createNode("grid"); uv = inner.createNode("uvproject"); uv.setInput(0, grid)
out = inner.createNode("output"); out.setInput(0, uv)
crate = stage.createNode("cube", "crate"); crate.parm("primpath").set("/world/crate")
merge = stage.createNode("merge")
for i, node in enumerate((ball, floor, crate)):
    merge.setInput(i, node)
lib = stage.createNode("materiallibrary", "mats"); lib.setInput(0, merge)

def builder(name):
    sub = lib.createNode("subnet", name)
    voptoolutils._setupMtlXBuilderSubnet(
        subnet_node=sub, name=name, mask=voptoolutils.KARMAMTLX_TAB_MASK,
        folder_label="Karma Material Builder", render_context="kma")
    kinds = {c.type().name(): c for c in sub.children()}
    return sub, kinds["mtlxstandard_surface"], kinds["mtlxdisplacement"]

def image(sub, name, file, signature="color3", space=""):
    node = sub.createNode("mtlximage", name)
    node.parm("signature").set(signature); node.parm("file").set(FOLDER + "/" + file)
    if space:
        node.parm("filecolorspace").set(space)
    return node

sub, surface, displace = builder("wood")
surface.setNamedInput("base_color", image(sub, "col", "wood_color.jpg", space="Raw"), 0)
surface.setNamedInput("specular_roughness",
                      image(sub, "rough", "wood_rough.exr", space="srgb_texture"), 0)
bump = sub.createNode("mtlxnormalmap", "bump")
bump.setNamedInput("in", image(sub, "nrm", "wood_n.<UDIM>.exr", "vector3"), 0)
surface.setNamedInput("normal", bump, 0)
displace.setNamedInput("displacement", image(sub, "hgt", "gone_h.exr", "float"), 0)
grit = sub.createNode("kma_hextiled_triplanar", "grit"); grit.parm("file").set(FOLDER + "/grit.exr")
surface.setNamedInput("coat_color", grit, 0)
builder("plain")
sub, surface, displace = builder("pebbles")
displace.setNamedInput("displacement", sub.createNode("mtlxfractal3d", "bumps"), 0)
surface.parmTuple("base_color").set((0.3, 0.3, 0.3)); surface.parm("specular_roughness").set(0.7)
steel = lib.createNode("mtlxstandard_surface", "steel")
steel.parmTuple("base_color").set((0.2, 0.2, 0.2)); steel.parm("metalness").set(0.5)
glass = lib.createNode("mtlxstandard_surface", "glass")
glass.parmTuple("base_color").set((1, 1, 1)); glass.parm("transmission").set(1)
rows = (("wood", "/world/floor"), ("plain", ""), ("pebbles", "/world/ball"), ("steel", ""),
        ("glass", ""))
lib.parm("materials").set(len(rows))
for i, (name, geo) in enumerate(rows, 1):
    lib.parm("matnode%d" % i).set(name); lib.parm("matpath%d" % i).set(name)
    if geo:
        lib.parm("assign%d" % i).set(1); lib.parm("geopath%d" % i).set(geo)
bumped = stage.createNode("karmarendersettings", "as_bump"); bumped.setInput(0, lib)
bumped.parm("truedisplace").set(0)
true = stage.createNode("karmarendersettings", "as_true"); true.setInput(0, lib)
'''.replace("FOLDER", repr(folder)), "1")

        def report(node):
            reply = data(houdini.execute("lops.get_usd_materials", {"node_path": node}))
            return reply, {m["name"]: m for m in reply["materials"]}

        reply, mats = report("/stage/as_bump")
        self.assertEqual((reply["count"], reply["displacement_style"]), (5, "bump"))
        self.assertEqual(reply["without_material"], {"count": 1, "examples": ["/world/crate"]})
        wood = mats["wood"]
        # The shader Karma renders with, not the preview every renderer falls back to.
        self.assertEqual(wood["surface_shader"], "/materials/wood/mtlxstandard_surface")
        self.assertEqual(wood["displacement_shader"], "/materials/wood/mtlxdisplacement")
        self.assertEqual((wood["values"]["base_color"], wood["values"]["roughness"],
                          wood["values"]["metalness"]), ("driven", "driven", 0.0))
        self.assertEqual((wood["bound_to"], wood["geometry"]), (["/world/floor"], 1))
        seen = {t["input"]: (t["file"].rsplit("/", 1)[-1], t["colorspace"], t["found"])
                for t in wood["textures"]}
        self.assertEqual(seen, {
            "base_color": ("wood_color.jpg", "Raw", True),
            "specular_roughness": ("wood_rough.exr", "srgb_texture", True),
            "normal": ("wood_n.<UDIM>.exr", None, True),
            "coat_color": ("grit.exr", None, True),
            "displacement": ("gone_h.exr", None, False)})
        said = " | ".join(wood["notes"])
        for words in ("wood_color.jpg is an 8-bit colour file read as Raw",
                      "wood_rough.exr is read as sRGB colour and feeds specular_roughness",
                      "texture not found on disk", "gone_h.exr", "renders as bump"):
            self.assertIn(words, said)
        self.assertEqual(len(wood["notes"]), 4, wood["notes"])      # the floor has UVs
        # A builder nobody touched: no displacement, though the builder wires the node.
        plain = mats["plain"]
        self.assertNotIn("displacement_shader", plain)
        self.assertEqual(plain["values"], {"base_color": [0.8, 0.8, 0.8], "metalness": 0.0,
                                           "roughness": 0.2, "ior": 1.5, "transmission": 0.0})
        self.assertEqual(len(plain["notes"]), 1)
        self.assertIn("never set", plain["notes"][0])
        # Scale 1 on a ball 2 across; a noise needs no UVs, so none are missed.
        pebbles = " | ".join(mats["pebbles"]["notes"])
        self.assertIn("displacement scale 1 on geometry 2 across", pebbles)
        self.assertNotIn("st primvar", pebbles)
        self.assertEqual(mats["steel"]["surface_shader"], "/materials/steel/steel")
        self.assertIn("metalness 0.5", " | ".join(mats["steel"]["notes"]))
        self.assertEqual(mats["glass"]["notes"], [])

        reply, mats = report("/stage/as_true")
        self.assertEqual(reply["displacement_style"], "true")
        self.assertNotIn("bump", " | ".join(mats["wood"]["notes"]))
        reply, mats = report("/stage/mats")
        self.assertIsNone(reply["displacement_style"])
        # A file texture on geometry without UVs.
        value('hou.node("/stage/mats").parm("geopath3").set("/world/floor")\n'
              'hou.node("/stage/mats").parm("geopath1").set("/world/ball /world/crate")', "1")
        reply, mats = report("/stage/mats")
        self.assertIn("2 bound prim(s) have no st primvar (UVs), such as /world/ball",
                      " | ".join(mats["wood"]["notes"]))
        self.assertEqual(reply["without_material"]["count"], 0)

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

    def test_an_object_has_a_size_where_it_stands(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "moved"}))
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj/moved", "node_type": "box", "name": "box1"}))
        data(houdini.execute("parameters.set_parameter", {
            "node_path": "/obj/moved", "parm_name": "tx", "value": 3}))
        box = data(houdini.execute("geometry.get_bounding_box", {"node_path": "/obj/moved"}))
        self.assertEqual([round(v, 3) for v in box["center"]], [3.0, 0.0, 0.0])
        self.assertEqual(box["space"], "world")

    def test_a_solaris_karma_node_answers_the_render_tools(self):
        # Its tone curve is a ramp, and its category is Lop, not Driver.
        for parent, kind in (("/out", "karma"), ("/stage", "karma")):
            path = f"{parent}/look1"
            data(houdini.execute("nodes.create_node", {
                "parent_path": parent, "node_type": kind, "name": "look1"}))
            info = data(houdini.execute("nodes.get_node_info", {"node_path": path}))
            self.assertEqual(info["node_path"], path)
            settings = data(houdini.execute("rendering.get_render_settings",
                                            {"node_path": path}))
            self.assertIn("picture", settings)
        found = data(houdini.execute("rendering.list_render_nodes", {}))
        paths = [n["path"] for n in found["render_nodes"]]
        self.assertIn("/stage/look1", paths)
        self.assertFalse([p for p in paths if p.startswith("/stage/look1/")])
        reply = houdini.execute("rendering.start_render", {"node_path": "/stage/look1"})
        self.assertIn("start_job", reply["error"]["message"])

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

    def test_geometry_info_reads_what_is_inside_a_volume(self):
        # An empty dust volume and a full one have the same counts: only the
        # value range tells them apart.
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "fog"}))
        data(houdini.execute("graph.build_network", {
            "parent_path": "/obj/fog", "nodes": [
                {"type": "sphere", "name": "ball"},
                {"type": "isooffset", "name": "volume", "inputs": ["ball"]},
                {"type": "vdbfrompolygons", "name": "vdb", "inputs": ["ball"]},
                {"type": "merge", "name": "both", "inputs": ["ball", "volume", "vdb"]}]}))
        info = data(houdini.execute("geometry.get_geometry_info", {
            "node_path": "/obj/fog/both"}))
        kinds = {v["kind"]: v for v in info["volumes"]}
        self.assertEqual(sorted(kinds), ["vdb", "volume"])
        self.assertEqual(kinds["volume"]["max"], 1.0)
        self.assertGreater(kinds["volume"]["voxels"], 0)
        self.assertEqual(kinds["vdb"]["name"], "surface")
        self.assertLess(kinds["vdb"]["min"], 0)        # a signed distance field
        self.assertGreater(kinds["vdb"]["voxels"], 0)
        plain = data(houdini.execute("geometry.get_geometry_info", {
            "node_path": "/obj/fog/ball"}))
        self.assertNotIn("volumes", plain)

    def test_check_model_measures_known_shapes(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "shapes"}))
        data(houdini.execute("graph.build_network", {
            "parent_path": "/obj/shapes", "nodes": [
                {"type": "box", "name": "box"},
                {"type": "blast", "name": "open", "inputs": ["box"],
                 "parms": {"group": "0"}},
                {"type": "reverse", "name": "inside_out", "inputs": ["box"]},
                {"type": "sphere", "name": "tri_sphere",
                 "parms": {"type": 1, "freq": 6}},
                {"type": "polybevel::3.0", "name": "bevelled", "inputs": ["box"],
                 "parms": {"offset": 0.05}},
                {"type": "uvunwrap", "name": "uvs", "inputs": ["bevelled"]},
                {"type": "grid", "name": "grid"}]}))
        # Two points doubled (a seam left unfused) and three faces on one edge.
        value("g = hou.node('/obj/shapes')\n"
              "dup = g.createNode('python', 'doubled')\n"
              "dup.setInput(0, g.node('box'))\n"
              "dup.parm('python').set('''geo = hou.pwd().geometry()\n"
              "f = geo.prim(1)\n"
              "pts = [v.point() for v in f.vertices()]\n"
              "for i in (0, 3):\n"
              "    p = geo.createPoint()\n"
              "    p.setPosition(pts[i].position())\n"
              "    pts[i] = p\n"
              "poly = geo.createPolygon()\n"
              "for p in pts:\n"
              "    poly.addVertex(p)\n"
              "geo.deletePrims([f])\n''')\n"
              "t = g.createNode('python', 'tjunction')\n"
              "t.parm('python').set('''geo = hou.pwd().geometry()\n"
              "P = [(0,0,0),(0,1,0),(1,0,0),(1,1,0),(-1,0,0),(-1,1,0),(0,0,1),(0,1,1)]\n"
              "pts = [geo.createPoint() for p in P]\n"
              "for p, x in zip(pts, P):\n"
              "    p.setPosition(x)\n"
              "for ids in ((0,1,3,2),(0,4,5,1),(0,1,7,6)):\n"
              "    poly = geo.createPolygon()\n"
              "    for i in ids:\n"
              "        poly.addVertex(pts[i])\n''')", "1")

        def check(name):
            return data(houdini.execute("geometry.check_model",
                                        {"node_path": f"/obj/shapes/{name}"}))

        box = check("box")
        self.assertEqual((box["quads"], box["open_edges"], box["closed"],
                          box["inside_out"], box["hard_edges"], box["pieces"]),
                         (6, 0, True, 0, 12, 1))
        self.assertIsNone(box["uv"])
        self.assertTrue(box["issues"][0].startswith("12 hard edges"))
        self.assertFalse(box["clean"])
        self.assertEqual(check("open")["open_edges"], 4)
        self.assertEqual(check("inside_out")["inside_out"], 1)
        sphere = check("tri_sphere")
        self.assertEqual((sphere["tris"], sphere["quads"], sphere["closed"],
                          sphere["hard_edges"]), (sphere["polys"], 0, True, 0))
        bevelled = check("bevelled")
        self.assertEqual((bevelled["hard_edges"], bevelled["closed"],
                          bevelled["degenerate_prims"]), (0, True, 0))
        uvs = check("uvs")
        self.assertEqual((uvs["uv"], uvs["uv_flipped"], uvs["uv_zero"]),
                         ("vertex", 0, 0))
        self.assertEqual(uvs["issues"], [])
        self.assertTrue(uvs["clean"])
        doubled = check("doubled")
        self.assertEqual(doubled["duplicate_points"], 2)
        # The face's three edges touching a copy, and the neighbours' three.
        self.assertEqual(doubled["open_edges"], 6)
        self.assertIn("fuse", doubled["issues"][0])
        tee = check("tjunction")
        self.assertEqual(tee["nonmanifold_edges"], 1)
        self.assertTrue(tee["issues"][0].startswith("1 non-manifold edge"))
        grid = check("grid")
        self.assertEqual((grid["closed"], grid["open_edges"], grid["size"][1]),
                         (False, 36, 0.0))
        self.assertIn("pieces", grid)
        self.assertFalse([key for key in box if key in ("P", "points_list")])

    def test_check_model_reports_surface_detail(self):
        data(houdini.execute("nodes.create_node", {
            "parent_path": "/obj", "node_type": "geo", "name": "detail"}))
        data(houdini.execute("graph.build_network", {
            "parent_path": "/obj/detail", "nodes": [
                {"type": "sphere", "name": "smooth",
                 "parms": {"type": "polymesh", "rows": 60, "cols": 120}},
                {"type": "mountain::2.0", "name": "lumpy", "inputs": ["smooth"],
                 "parms": {"height": 0.2, "elementsize": 0.5}},
                {"type": "mountain::2.0", "name": "grainy", "inputs": ["smooth"],
                 "parms": {"height": 0.02, "elementsize": 0.05}},
                {"type": "box", "name": "box"}]}))

        def check(name):
            return data(houdini.execute("geometry.check_model",
                                        {"node_path": f"/obj/detail/{name}"}))

        smooth, lumpy, grainy = check("smooth"), check("lumpy"), check("grainy")
        # A smooth sphere is about 1 whatever its polygon count; measured
        # 0.99 here, and the saved hero rocks 3.35 and 1.58.
        self.assertAlmostEqual(smooth["surface_detail"], 1.0, delta=0.1)
        self.assertAlmostEqual(smooth["form_detail"], 1.0, delta=0.1)
        self.assertGreater(lumpy["surface_detail"], 2.5)
        self.assertGreater(lumpy["form_detail"], 1.6)
        self.assertGreater(grainy["surface_detail"], 1.8)
        self.assertLess(grainy["form_detail"], 0.7 * grainy["surface_detail"])
        self.assertLess(check("box")["surface_detail"], 1.0)

    def test_check_model_says_what_a_fracture_needs_and_the_fracture_agrees(self):
        value("g = hou.node('/obj').createNode('geo', 'solids')\n"
              "def box(name, t=(0, 0, 0), s=(1, 1, 1)):\n"
              "    b = g.createNode('box', name)\n"
              "    b.parmTuple('t').set(t)\n"
              "    b.parmTuple('size').set(s)\n"
              "    return b\n"
              "def merge(name, *nodes):\n"
              "    m = g.createNode('merge', name)\n"
              "    for i, n in enumerate(nodes):\n"
              "        m.setInput(i, n)\n"
              "    return m\n"
              "box('box')\n"
              "merge('apart', box('a1'), box('a2', (3, 0, 0)))\n"
              "merge('touching', box('t1'), box('t2', (1, .3, .2)))\n"
              "merge('overlap', box('o1'), box('o2', (.5, .3, .2)))\n"
              "merge('nested', box('n1'), box('n2', s=(.3, .3, .3)))\n"
              "u = g.createNode('boolean::2.0', 'union')\n"
              "u.setInput(0, box('u1'))\n"
              "u.setInput(1, box('u2', (.5, .3, .2)))\n"
              "bv = g.createNode('polybevel::3.0', 'bevelled_union')\n"
              "bv.setInput(0, u)\n"
              "bv.parm('offset').set(0.03)\n"
              "box('skin', s=(1, 1, 0.001))\n"
              "c = g.createNode('python', 'figure8')\n"
              "c.parm('python').set('''import math\n"
              "geo = hou.pwd().geometry()\n"
              "poly = geo.createPolygon()\n"
              "poly.setIsClosed(False)\n"
              "for i in range(121):\n"
              "    t = -0.6 + (math.pi + 1.2) * i / 120\n"
              "    p = geo.createPoint()\n"
              "    p.setPosition((math.sin(t), 0, math.sin(t) * math.cos(t)))\n"
              "    poly.addVertex(p)\n''')\n"
              "sw = g.createNode('sweep::2.0', 'crossing_tube')\n"
              "sw.setInput(0, c)\n"
              "sw.parm('surfaceshape').set('tube')\n"
              "sw.parm('radius').set(0.08)\n"
              "sw.parm('endcaptype').set('single')", "1")

        def check(name):
            return data(houdini.execute("geometry.check_model",
                                        {"node_path": f"/obj/solids/{name}"}))

        def row(r):
            return (r["self_intersections"], r["overlapping_pieces"],
                    r["fracture_ready"], r["fracture_blockers"])

        self.assertEqual(row(check("box")), (0, 0, True, []))
        self.assertEqual(row(check("apart")), (0, 0, True, []))
        self.assertEqual(row(check("touching")), (0, 0, True, []))
        self.assertEqual(row(check("bevelled_union")), (0, 0, True, []))
        overlap = check("overlap")
        self.assertEqual(row(overlap), (6, 1, False, ["self_intersections",
                                                      "overlapping_pieces"]))
        self.assertTrue(overlap["issues"][0].startswith("6 polygons cutting"))
        self.assertFalse(overlap["clean"])
        self.assertEqual(row(check("nested")), (0, 1, False, ["overlapping_pieces"]))
        self.assertEqual(overlap["enclosed_pieces"], 0)
        self.assertGreater(overlap["overlaps"][0]["depth"], 0)
        nested = check("nested")
        self.assertEqual(nested["enclosed_pieces"], 1)
        self.assertEqual(len(nested["overlaps"]), 1)
        tube = check("crossing_tube")
        self.assertGreater(tube["self_intersections"], 0)
        self.assertEqual(tube["pieces"], 1)
        self.assertFalse(tube["fracture_ready"])
        skin = check("skin")
        self.assertEqual((skin["thin"], skin["fracture_ready"]), (1, True))
        self.assertLess(len(json.dumps(overlap)), 2500)

        # The real fracture: what check_model calls ready fractures into
        # closed pieces that keep the volume; overlapping solids do not.
        fractured = value(
            "def volume(geo):\n"
            "    v = 0.0\n"
            "    for pr in geo.prims():\n"
            "        p = [x.point().position() for x in pr.vertices()]\n"
            "        for i in range(1, len(p) - 1):\n"
            "            v -= p[0].dot(p[i].cross(p[i + 1])) / 6.0\n"
            "    return v\n"
            "seen = {}\n"
            "for name in ('box', 'bevelled_union', 'overlap', 'nested'):\n"
            "    src = hou.node('/obj/solids/' + name)\n"
            "    f = src.parent().createNode('rbdmaterialfracture', name + '_frac')\n"
            "    f.setInput(0, src)\n"
            "    out = f.geometry(0)\n"
            "    seen[name] = [len(set(out.primStringAttribValues('name'))),"
            " round(volume(out) / volume(src.geometry()), 3)]",
            "seen")
        for name in ("box", "bevelled_union", "overlap", "nested"):
            frac = check(f"{name}_frac")
            pieces, kept = fractured[name]
            if name in ("box", "bevelled_union"):
                self.assertGreater(pieces, 5, name)
                self.assertEqual((frac["open_edges"], frac["nonmanifold_edges"]),
                                 (0, 0), name)
                self.assertAlmostEqual(kept, 1.0, delta=0.03, msg=name)
                # Its pieces touch face to face: still fracture ready.
                self.assertTrue(frac["fracture_ready"], name)
            else:
                self.assertGreater(frac["open_edges"], 0, name)

    def test_check_model_names_the_overlapping_parts_and_counts_what_it_cannot_measure(self):
        value("g = hou.node('/obj').createNode('geo', 'named')\n"
              "def part(name, size, t):\n"
              "    b = g.createNode('box', name + '_box')\n"
              "    b.parmTuple('size').set(size)\n"
              "    b.parmTuple('t').set(t)\n"
              "    w = g.createNode('attribwrangle', name)\n"
              "    w.setInput(0, b)\n"
              "    w.parm('class').set('primitive')\n"
              "    w.parm('snippet').set('s@name = \"' + name + '\";')\n"
              "    return w\n"
              "m = g.createNode('merge', 'parts')\n"
              "m.setInput(0, part('base', (1, 1, 1), (0, 0, 0)))\n"
              "m.setInput(1, part('knob', (.5, .5, .5), (0, .7, 0)))\n"
              "s = g.createNode('sphere', 'ball')\n"
              "s.parmTuple('t').set((5, 0, 0))\n"
              "mixed = g.createNode('merge', 'mixed')\n"
              "mixed.setInput(0, m)\n"
              "mixed.setInput(1, s)\n"
              "mesh = g.createNode('sphere', 'mesh_ball')\n"
              "mesh.parm('type').set(3)", "1")

        def check(name):
            return data(houdini.execute("geometry.check_model",
                                        {"node_path": f"/obj/named/{name}"}))

        # The knob's foot (y 0.45) sinks 0.05 into the base (top at y 0.5).
        parts = check("parts")
        self.assertEqual(parts["overlapping_pieces"], 1)
        pair = parts["overlaps"][0]
        self.assertEqual(sorted(pair["names"]), ["base", "knob"])
        self.assertAlmostEqual(pair["depth"], 0.05, places=3)
        self.assertEqual(parts["unmeasured_prims"], {})
        self.assertFalse([i for i in parts["issues"] if "not polygons" in i or "not a polygon" in i])
        # A true primitive sphere is converted to polygons and measured, and
        # that is said; the names of the other parts survive the conversion.
        mixed = check("mixed")
        self.assertEqual(mixed["unmeasured_prims"], {})
        self.assertEqual(mixed["converted_prims"], {"Sphere": 1})
        self.assertGreater(mixed["polys"], 12)
        self.assertTrue(any("1 Sphere primitive was measured" in n
                            for n in mixed["notes"]), mixed["notes"])
        self.assertEqual(mixed["overlaps"][0]["depth"], pair["depth"])
        self.assertEqual(sorted(mixed["overlaps"][0]["names"]), ["base", "knob"])
        # Polygons only: nothing unmeasured.
        self.assertEqual(check("mesh_ball")["unmeasured_prims"] in ({}, {"Mesh": 1}), True)

    def test_check_model_measures_surface_primitives_as_the_polygons_they_convert_to(self):
        value("g = hou.node('/obj').createNode('geo', 'quadrics')\n"
              "def tube(name, cap):\n"
              "    t = g.createNode('tube', name)\n"
              "    t.parm('type').set('prim')\n"
              "    t.parm('cap').set(cap)\n"
              "    n = g.createNode('name', name + '_named')\n"
              "    n.setInput(0, t)\n"
              "    n.parm('name1').set(name)\n"
              "    return n\n"
              "open_tube = tube('column', 0)\n"
              "closed_tube = tube('base', 1)\n"
              "m = g.createNode('merge', 'both')\n"
              "m.setInput(0, open_tube)\n"
              "m.setInput(1, closed_tube)\n"
              "vol = g.createNode('volume', 'fog')\n"
              "withvol = g.createNode('merge', 'with_volume')\n"
              "withvol.setInput(0, closed_tube)\n"
              "withvol.setInput(1, vol)\n"
              "m.setDisplayFlag(True)", "1")

        def check(name):
            return data(houdini.execute("geometry.check_model",
                                        {"node_path": f"/obj/quadrics/{name}"}))

        state = ("g = hou.node('/obj/quadrics')\n"
                 "geo = g.node('both').geometry()\n"
                 "seen = [len(hou.node('/').allSubChildren()),"
                 " geo.intrinsicValue('primitivecount'), geo.countPrimType('Tube'),"
                 " geo.intrinsicValue('pointcount')]")
        before = value(state, "seen")
        cap = check("base_named")
        self.assertEqual((cap["converted_prims"], cap["closed"], cap["open_edges"]),
                         ({"Tube": 1}, True, 0))
        self.assertEqual(cap["unmeasured_prims"], {})
        self.assertTrue(any("1 Tube primitive was measured" in n for n in cap["notes"]))
        bare = check("column_named")
        self.assertEqual(bare["converted_prims"], {"Tube": 1})
        self.assertGreater(bare["open_edges"], 0)
        self.assertEqual(bare["example_names"]["open_edges"], ["column"])
        both = check("both")
        self.assertEqual(both["converted_prims"], {"Tube": 2})
        self.assertEqual(both["pieces"], 2)
        self.assertEqual(both["example_names"]["open_edges"], ["column"])
        # The scene and the node's own geometry are as they were.
        self.assertEqual(value(state, "seen"), before)
        # A volume cannot be measured, and says so.
        fog = check("with_volume")
        self.assertEqual(fog["unmeasured_prims"], {"Volume": 1})
        self.assertEqual(fog["converted_prims"], {"Tube": 1})

    def test_the_eval_prelude_welds_a_converted_tube_but_not_polygons_left_open(self):
        # model_by_parts_fan-3: capped Tube primitives read 0.37 closed because
        # `convert` leaves the caps unwelded. model_by_parts_fan-1: polygons
        # a `convert` SOP left unwelded are really open and still read open.
        source = (ROOT / "tests" / "evals" / "prelude.py").read_text(encoding="utf-8")
        run = ("_ns = {}\n"
               f"exec(compile({source!r}, 'prelude', 'exec'), _ns)\n"
               "g = hou.node('/obj').createNode('geo', 'welded')\n"
               "def tube(name, x):\n"
               "    t = g.createNode('tube', name)\n"
               "    t.parm('type').set('prim')\n"
               "    t.parm('cap').set(1)\n"
               "    t.parmTuple('t').set((x, 0, 0))\n"
               "    return t\n"
               "m = g.createNode('merge', 'tubes')\n"
               "m.setInput(0, tube('a', 0))\n"
               "m.setInput(1, tube('b', 0))\n"      # on top of the first
               "m.setDisplayFlag(True)\n"
               "m.cook(force=True)\n"
               "prim = [_ns['closed_piece_share'](), len(_ns['topo']().labels)]\n"
               "_ns['_CACHE'].clear()\n"
               "c = g.createNode('convert', 'to_polys')\n"
               "c.setInput(0, m)\n"
               "c.setDisplayFlag(True)\n"
               "c.cook(force=True)\n"
               "poly = [_ns['closed_piece_share'](), len(_ns['topo']().labels)]\n"
               "result = [prim, poly]")
        prim, poly = value(run, "result")
        # Two coincident capped tubes: each is one closed piece, and they are
        # not welded to each other.
        self.assertEqual((prim[0], prim[1]), (1.0, 2))
        # The same tubes as polygons from a convert SOP: caps left unwelded.
        self.assertLess(poly[0], 1.0)
        self.assertGreater(poly[1], 2)

    def test_check_model_says_when_it_measured_less_than_the_object_shows(self):
        value("g = hou.node('/obj').createNode('geo', 'shown')\n"
              "a = g.createNode('box', 'inner')\n"
              "b = g.createNode('box', 'extra')\n"
              "b.parmTuple('t').set((5, 0, 0))\n"
              "m = g.createNode('merge', 'all')\n"
              "m.setInput(0, a)\n"
              "m.setInput(1, b)\n"
              "out = g.createNode('null', 'OUT')\n"
              "out.setInput(0, m)\n"
              "out.setDisplayFlag(True)", "1")

        def check(path):
            return data(houdini.execute("geometry.check_model", {"node_path": path}))

        inner = check("/obj/shown/inner")
        self.assertEqual(inner["displayed"], {"path": "/obj/shown/OUT",
                                              "points": 16, "prims": 12})
        self.assertEqual(inner["prims"], 6)
        self.assertIn("/obj/shown/inner is not what the object shows: "
                      "/obj/shown/OUT has 12 primitives against 6 measured here",
                      inner["notes"])
        # The display node, and a null after it, are the same geometry.
        self.assertNotIn("displayed", check("/obj/shown/OUT"))
        self.assertEqual(check("/obj/shown/OUT")["notes"], [])
        self.assertNotIn("displayed", check("/obj/shown/all"))
        # The object itself measures what it shows.
        whole = check("/obj/shown")
        self.assertEqual((whole["node_path"], whole["prims"]), ("/obj/shown/OUT", 12))
        self.assertTrue(any("is an object" in n for n in whole["notes"]))

    def test_check_model_changes_nothing_and_is_fast(self):
        value("g = hou.node('/obj').createNode('geo', 'dense')\n"
              "s = g.createNode('sphere', 'ball')\n"
              "s.parm('type').set(2)\n"
              "s.parm('rows').set(400)\n"
              "s.parm('cols').set(500)\n"
              "s.setDisplayFlag(True)\n"
              "s.setSelected(True, clear_all_selected=True)\n"
              "s.cook(force=True)", "1")
        state = ("import hashlib\n"
                 "s = hou.node('/obj/dense/ball')\n"
                 "geo = s.geometry()\n"
                 "seen = [len(hou.node('/').allSubChildren()),"
                 " [n.path() for n in hou.selectedNodes()],"
                 " s.isDisplayFlagSet(), s.isGenericFlagSet(hou.nodeFlag.Render),"
                 " s.parm('rows').eval(), geo.intrinsicValue('vertexcount'),"
                 " sorted(a.name() for a in geo.vertexAttribs() + geo.pointAttribs()"
                 " + geo.primAttribs() + geo.globalAttribs()),"
                 " hashlib.md5(geo.pointFloatAttribValuesAsString('P')).hexdigest(),"
                 " s.needsToCook(), hou.hipFile.hasUnsavedChanges()]")
        before = value(state, "seen")
        import time
        started = time.time()
        report = data(houdini.execute("geometry.check_model",
                                      {"node_path": "/obj/dense/ball"}))
        seconds = time.time() - started
        self.assertEqual(value(state, "seen"), before)
        self.assertGreaterEqual(report["polys"], 199_000)
        self.assertEqual((report["open_edges"], report["pieces"]), (0, 1))
        self.assertLess(seconds, 3.0)
        self.assertLess(len(json.dumps(report)), 2000)

    def test_the_check_scatter_tells_a_beginners_scatter_from_a_dressed_one(self):
        value("""
geo = hou.node("/obj").createNode("geo", "set")
grid = geo.createNode("grid"); grid.parmTuple("size").set((40, 40)); grid.parm("rows").set(60); grid.parm("cols").set(60)
mount = geo.createNode("mountain"); mount.setInput(0, grid); mount.parm("height").set(2)
ground = geo.createNode("null", "GROUND"); ground.setInput(0, mount)
even = geo.createNode("scatter", "even"); even.setInput(0, ground); even.parm("npts").set(400)
box = geo.createNode("box")
lift = geo.createNode("xform"); lift.setInput(0, box); lift.parm("ty").set(0.7)
plain = geo.createNode("copytopoints::2.0", "plain"); plain.setInput(0, lift); plain.setInput(1, even); plain.parm("pack").set(1)
loose = geo.createNode("scatter", "loose"); loose.setInput(0, ground); loose.parm("npts").set(600); loose.parm("relaxpoints").set(0)
dress = geo.createNode("attribwrangle", "dress"); dress.setInput(0, loose)
dress.parm("snippet").set(
    "float r = rand(@ptnum);\\n"
    "float cls = r < 0.02 ? 3.0 : (r < 0.2 ? 1.0 : 0.3);\\n"
    "f@pscale = cls * fit01(rand(@ptnum + 11), 0.7, 1.4);\\n"
    "i@variant = int(rand(@ptnum + 7) * 3);\\n"
    "vector axis = normalize(set(rand(@ptnum + 1) - 0.5, 0, rand(@ptnum + 2) - 0.5));\\n"
    "p@orient = qmultiply(quaternion(radians(rand(@ptnum + 5) * 8), axis),"
    " quaternion(radians(rand(@ptnum + 3) * 360), {0, 1, 0}));\\n"
    "@P.y -= 0.02 * f@pscale;\\n"
    "if (noise(@P * 0.15) < 0.45) removepoint(0, @ptnum);")
shapes = geo.createNode("merge")
for i, kind in enumerate(("box", "sphere", "tube")):
    shape = geo.createNode(kind)
    base = geo.createNode("matchsize"); base.setInput(0, shape); base.parm("justify_y").set(1)
    tag = geo.createNode("attribwrangle"); tag.setInput(0, base); tag.parm("class").set(1)
    tag.parm("snippet").set("i@variant = %d;" % i)
    shapes.setInput(i, tag)
dressed = geo.createNode("copytopoints::2.0", "dressed"); dressed.setInput(0, shapes); dressed.setInput(1, dress)
dressed.parm("pack").set(1); dressed.parm("useidattrib").set(1); dressed.parm("idattrib").set("variant")
""", "1")
        # Not inside locked assets: their contents are made on the first cook.
        state = ("seen = [len(hou.node('/').allSubChildren(recurse_in_locked_nodes=False)),"
                 " [n.path() for n in hou.selectedNodes()], hou.hipFile.hasUnsavedChanges()]")
        before = value(state, "seen")
        plain = data(houdini.execute("realism.check_scatter", {
            "node_path": "/obj/set/plain", "ground_path": "/obj/set/GROUND"}))
        notes = " | ".join(plain["notes"])
        self.assertEqual((plain["count"], plain["copies"]), (400, "packed"))
        for said in ("evenly spaced", "same size", "one variant", "face the same way",
                     "exactly upright", "float above the ground"):
            self.assertIn(said, notes)
        self.assertGreater(plain["spacing"]["evenness"], 1.4)
        self.assertAlmostEqual(plain["ground"]["floating"], 1.0, delta=0.05)

        dressed = data(houdini.execute("realism.check_scatter", {
            "node_path": "/obj/set/dressed", "ground_path": "/obj/set/GROUND"}))
        notes = " | ".join(dressed["notes"])
        for said in ("evenly spaced", "same size", "one size class", "one variant",
                     "face the same way", "exactly upright", "float above", "buried"):
            self.assertNotIn(said, notes)
        self.assertLess(dressed["spacing"]["evenness"], 1.2)
        self.assertEqual(dressed["variants"]["kinds"], 3)
        self.assertGreater(dressed["sizes"]["spread"], 8.0)
        self.assertGreater(len(dressed["sizes"]["bands"]), 2)
        self.assertEqual(dressed["ground"]["floating"], 0.0)
        self.assertGreater(dressed["lean"]["median"], 1.0)

        bare = data(houdini.execute("realism.check_scatter", {"node_path": "/obj/set/dress"}))
        self.assertEqual((bare["copies"], bare["sizes"]["unit"]), ("points", "pscale"))
        self.assertIn("no ground_path was given", " | ".join(bare["notes"]))
        self.assertEqual(value(state, "seen"), before)
        self.assertLess(len(json.dumps(dressed)), 2500)

    def test_the_check_motion_measures_falls_eases_landings_and_sliding_feet(self):
        value("""
obj = hou.node("/obj")
ball = obj.createNode("geo", "ball"); ball.createNode("sphere").parm("scale").set(0.5)
ball.parm("ty").setExpression("max(0.5, 10 - 0.5 * 9.81 * $T * $T)")
slow = obj.createNode("geo", "slow"); slow.createNode("sphere")
slow.parm("ty").setExpression("20 - 0.5 * 2.0 * $T * $T")
cart = obj.createNode("geo", "cart"); cart.createNode("box")
cart.parm("tx").setExpression("clamp($F - 10, 0, 30) * 0.2")
eased = obj.createNode("geo", "eased"); eased.createNode("box")
for frame, v in ((1, 0.0), (48, 6.0)):
    key = hou.Keyframe(); key.setFrame(frame); key.setValue(v); key.setExpression("bezier()")
    key.setSlope(0.0); key.setAccel(0.65)
    eased.parm("tx").setKeyframe(key)
plain = obj.createNode("geo", "plain"); plain.createNode("box")
walk = obj.createNode("geo", "walker")
pts = walk.createNode("add"); pts.parm("points").set(2); pts.parm("usept0").set(1); pts.parm("usept1").set(1)
feet = walk.createNode("attribwrangle", "feet"); feet.setInput(0, pts)
feet.parm("snippet").set(
    "s@name = @ptnum == 0 ? 'l_foot' : 'r_foot';\\n"
    "float phase = @Frame / 12.0 + @ptnum * 0.5;\\n"
    "float cycle = phase - floor(phase);\\n"
    "@P = set(floor(phase) * 0.6 + (cycle > 0.5 ? (cycle - 0.5) * 1.2 : 0)"
    " + (@ptnum == 0 && cycle <= 0.5 ? cycle * 0.6 : 0),"
    " cycle > 0.5 ? sin((cycle - 0.5) * 2 * 3.14159) * 0.15 : 0, @ptnum * 0.2);")
""", "1")

        def report(**arguments):
            return data(houdini.execute("realism.check_motion", arguments))

        fall = report(node_path="/obj/ball", start=1, end=48, ground=0.0)
        self.assertAlmostEqual(fall["fall"]["of_gravity"], 1.0, delta=0.05)
        self.assertEqual(fall["ground"]["frames_below"], 0)
        self.assertTrue(fall["landings"])
        self.assertIn("still the next frame", " | ".join(fall["notes"]))

        slow = report(node_path="/obj/slow", start=1, end=48)
        self.assertAlmostEqual(slow["fall"]["of_gravity"], 0.2, delta=0.03)
        said = " | ".join(slow["notes"])
        self.assertIn("of gravity", said)
        self.assertIn("no ground height was given", said)

        cart = report(node_path="/obj/cart", start=1, end=60, ground=-0.5)
        self.assertGreater(cart["constant_velocity_share"], 0.9)
        self.assertIn("constant velocity", " | ".join(cart["notes"]))
        eased = report(node_path="/obj/eased", start=1, end=60, ground=-0.5)
        self.assertLess(eased["start_speed_share"], 0.3)
        self.assertNotIn("constant velocity", " | ".join(eased["notes"]))
        self.assertNotIn("top speed in one frame", " | ".join(eased["notes"]))
        # Keys from the plugin's own tool with no accel move linearly, which
        # is what playbook animation tells the model.
        data(houdini.execute("animation.set_keyframes", {
            "node_path": "/obj/plain", "parm_name": "tx",
            "keyframes": [{"frame": 1, "value": 0}, {"frame": 48, "value": 6}]}))
        plain = report(node_path="/obj/plain", start=1, end=60)
        self.assertGreater(plain["constant_velocity_share"], 0.9)
        data(houdini.execute("animation.set_keyframes", {
            "node_path": "/obj/plain", "parm_name": "tx",
            "keyframes": [{"frame": 1, "value": 0, "slope": 0, "accel": 0.65},
                          {"frame": 48, "value": 6, "slope": 0, "accel": 0.65}]}))
        plain = report(node_path="/obj/plain", start=1, end=60)
        self.assertLess(plain["start_speed_share"], 0.3)

        feet = report(node_path="/obj/walker/feet", start=1, end=48, ground=0.0,
                      joints="l_foot r_foot")
        self.assertGreater(feet["joints"]["l_foot"]["slide"], 0.5)
        self.assertLess(feet["joints"]["r_foot"]["slide"], 0.01)
        said = " | ".join(feet["notes"])
        self.assertIn("l_foot travels", said)
        self.assertNotIn("r_foot travels", said)
        missing = houdini.execute("realism.check_motion", {
            "node_path": "/obj/walker/feet", "start": 1, "end": 48, "ground": 0.0,
            "joints": "hand"})
        self.assertNotEqual(missing.get("status"), "success")
        self.assertIn("l_foot", str(missing))
        # Frames were read without moving the playbar. Asked in one call:
        # here each request is served on its own thread, with its own time.
        self.assertEqual(value(
            "from houdini_copilot_bridge.handlers import realism_handlers\n"
            "hou.setFrame(7)\n"
            "realism_handlers._check_motion(node_path='/obj/ball', start=1, end=48, ground=0.0)\n"
            "realism_handlers._check_motion(node_path='/obj/walker/feet', start=1, end=48,"
            " ground=0.0, joints='l_foot')\n"
            "f = hou.frame()", "f"), 7)

    def test_the_check_sim_reads_a_fall_at_gravity_and_a_still_node_as_still(self):
        value("""
sim = hou.node("/obj").createNode("geo", "sim")
box = sim.createNode("box", "still")
pts = sim.createNode("grid"); pts.parmTuple("size").set((6, 6)); pts.parm("rows").set(4); pts.parm("cols").set(4)
copies = sim.createNode("copytopoints::2.0"); copies.setInput(0, box); copies.setInput(1, pts)
up = sim.createNode("xform"); up.setInput(0, copies); up.parm("ty").set(8)
packed = sim.createNode("assemble"); packed.setInput(0, up); packed.parm("pack_geo").set(1)
solver = sim.createNode("rbdbulletsolver", "solver"); solver.setInput(0, packed)
solver.parm("useground").set(1)
""", "1")
        falling = data(houdini.execute("realism.check_sim", {
            "node_path": "/obj/sim/solver", "start": 1, "end": 40, "samples": 6}, timeout=300))
        self.assertTrue(falling["changes"])
        self.assertEqual(falling["points"], {"first": 16, "most": 16, "last": 16})
        self.assertAlmostEqual(falling["fall"]["of_gravity"], 1.0, delta=0.1)
        self.assertGreater(falling["speed"]["fastest"], 5.0)
        # The boxes are 1 m tall: 0.45 s to fall their own height.
        self.assertAlmostEqual(falling["own_height_fall_seconds"], 0.45, delta=0.06)
        self.assertEqual(falling["notes"], [])

        value("hou.node('/obj/sim/solver').parm('gravityy').set(-3.0)", "1")
        weak = data(houdini.execute("realism.check_sim", {
            "node_path": "/obj/sim/solver", "start": 1, "end": 40, "samples": 6}, timeout=300))
        self.assertAlmostEqual(weak["fall"]["of_gravity"], 0.31, delta=0.05)
        self.assertIn("of gravity", " | ".join(weak["notes"]))

        still = data(houdini.execute("realism.check_sim", {
            "node_path": "/obj/sim/still", "start": 1, "end": 24}))
        self.assertFalse(still["changes"])
        self.assertIn("nothing changes", " | ".join(still["notes"]))
        self.assertEqual(houdini.value(
            "from houdini_copilot_bridge.handlers import realism_handlers\n"
            "hou.setFrame(3)\n"
            "realism_handlers._check_sim(node_path='/obj/sim/solver', start=1, end=30, samples=4)\n"
            "f = hou.frame()", "f", timeout=300), 3)


    def test_the_check_reference_measures_a_photo_and_a_darker_cooler_capture(self):
        import struct
        import zlib
        folder = Path(tempfile.mkdtemp())
        signature = bytes([137, 80, 78, 71, 13, 10, 26, 10])

        def png(name, top, bottom, width=64, height=40):
            rows = b"".join(bytes([0]) + bytes((top if y < height // 2 else bottom)) * width
                            for y in range(height))

            def chunk(kind, body):
                return (struct.pack(">I", len(body)) + kind + body
                        + struct.pack(">I", zlib.crc32(kind + body)))
            raw = (signature
                   + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                   + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
            (folder / name).write_bytes(raw)
            return (folder / name).as_posix()
        photo = png("photo.png", (230, 200, 160), (120, 100, 80))
        capture = png("capture.png", (110, 125, 150), (45, 52, 64))

        def report(**arguments):
            return data(houdini.execute("reference.check_reference", arguments))
        rep = report(reference_path=photo, other_path=capture)
        said = " | ".join(rep["notes"])
        self.assertEqual(rep["reference"]["colour_space"], "srgb (display-referred)")
        self.assertEqual(rep["reference"]["size"], "64 x 40")
        self.assertEqual(rep["reference"]["layout"]["brightest"][:3], "top")
        self.assertLess(rep["difference"]["median_stops"], -1.0)
        self.assertLess(rep["difference"]["warmth_stops"], -0.3)
        self.assertIn("stops darker than the reference", said)
        self.assertIn("cooler", said)
        self.assertLess(len(json.dumps(rep, separators=(",", ":"))), 2500)

        # An EXR is linear: 0.18 grey in it matches a mid grey that is 0.18
        # once decoded from sRGB (118 of 255).
        exr = (folder / "grey.exr").as_posix()
        value("import numpy\n"
              "hou.saveImageDataToFile((numpy.array([0.18, 0.18, 0.18, 1.0], numpy.float32).tolist() * 256),"
              f" 16, 16, {exr!r})", "1")
        grey = png("grey.png", (118, 118, 118), (118, 118, 118))
        same = report(reference_path=exr, other_path=grey)
        self.assertEqual(same["reference"]["colour_space"], "linear (scene-referred)")
        self.assertAlmostEqual(same["difference"]["median_stops"], 0.0, delta=0.1)
        self.assertAlmostEqual(same["reference"]["key_stops"], 0.0, delta=0.05)
        forced = report(reference_path=exr, colorspace="srgb")
        self.assertEqual(forced["reference"]["colour_space"], "srgb (given by you)")
        self.assertLess(forced["reference"]["key_stops"], -2.0)

        for bad in ("http://example.com/a.png", "//server/share/a.png", str(folder / "no.png"),
                    (folder / "photo.png").with_suffix(".txt").as_posix()):
            refused = houdini.execute("reference.check_reference", {"reference_path": bad})
            self.assertNotEqual(refused.get("status"), "success", bad)
        # Nothing in the scene moved or appeared, and the playbar stayed.
        self.assertEqual(houdini.value(
            "from houdini_copilot_bridge.handlers import reference_handlers\n"
            "hou.setFrame(5)\n"
            "before = len(hou.node('/').allSubChildren(recurse_in_locked_nodes=False))\n"
            "dirty = hou.hipFile.hasUnsavedChanges()\n"
            f"reference_handlers._check_reference(reference_path={photo!r}, other_path={capture!r})\n"
            "after = len(hou.node('/').allSubChildren(recurse_in_locked_nodes=False))\n"
            "result = [after - before, hou.frame(), hou.hipFile.hasUnsavedChanges() == dirty]",
            "result"), [0, 5, True])

if __name__ == "__main__":
    unittest.main()
