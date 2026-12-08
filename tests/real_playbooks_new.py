"""Checks the retopology and rigging-kinefx playbooks against a real Houdini.

    "C:/Program Files/Side Effects Software/Houdini 22.0.368/bin/hython.exe" tests/real_playbooks_new.py -v

Runs inside hython (a Houdini licence is used while it runs; no tokens).
Not part of `unittest discover`, like tests/real_houdini.py.

It checks four things:
  1. every node type the two playbooks list exists;
  2. every parameter they name exists on the node they mean, and every menu
     choice they name is a real choice;
  3. every `backticked` word in the text is accounted for: a listed node, a
     parameter or menu value of a listed node, or a name in OTHER below
     (an attribute, a group, a tool, a value) that this file vouches for;
  4. the VEX snippets in the playbooks cook on real geometry and report what
     the playbooks say they report.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

try:
    import hou
except ImportError:                                  # plain python: nothing to check
    hou = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

SLUGS = ("retopology", "rigging-kinefx")

# node -> parameters the playbook names for it (parm or tuple names).
PARMS = {
    "retopology": {
        "remesh": ["targetsize", "sizing", "hard_edges", "uvseams"],
        "quadremesh": ["resolution", "targetquadcount", "method", "featuredges",
                       "enableadaptivity", "adaptivityweight", "globalweight",
                       "xaxis", "yaxis", "zaxis", "mirroroutput", "usesimplestitching",
                       "guide", "guideattrib", "guidemaskattrib", "localguideweight",
                       "guidemode"],
        "topotransfer": ["enablelandmarks", "rigidweights"],
        "polyreduce": ["target", "finalcount", "percentage", "preservequads",
                       "vattribseamweight"],
        "uvflatten": ["seamgroup", "method"],
        "uvrelax": ["maxoptimizationiterations", "packingmethod"],
        "uvlayout": ["padding"],
        "normal": ["cuspangle"],
    },
    "rigging-kinefx": {
        "kinefx::rigdoctor": ["initmissingnames", "sanitizenames", "inittransforms",
                              "onfailure"],
        "kinefx::skeletonmirror": ["findtokens", "replacetokens"],
        "kinefx::orientjoints": ["chainoperation0"],
        "kinefx::jointcapturebiharmonic": ["tetmethod"],
        "kinefx::jointcaptureproximity": ["maxinfluences", "dropoff", "normweights"],
        "kinefx::jointdeform": ["method", "deformattrib"],
        "apex::packcharacter": ["shapepath", "skelpath"],
        "apex::autorigbuilder": ["left", "right", "mainaxis", "secondaryaxis"],
        "apex::autorigcomponent": ["componentsource"],
        "apex::configurecharacter": ["enablefbikconfig", "enablemirroringconfig"],
        "apex::sceneaddcharacter": ["charactername"],
        "kinefx::biped_setup": ["dogeneratetpose", "restposeattribute"],
        "kinefx::rigstashpose": ["mode"],
        "kinefx::mappoints": ["automapinline"],
        "kinefx::fullbodyik": ["solver", "iterations", "damping", "pinroot"],
        "kinefx::motionclip": ["samplerate"],
        "kinefx::motionclipevaluate": ["mode", "frame"],
        "attribadjustarray": ["class", "type"],
    },
}

# (slug, node, parm) -> menu tokens the playbook relies on (lower case).
MENUS = {
    ("retopology", "quadremesh", "method"): {"uniform", "rectangular"},
    ("retopology", "quadremesh", "resolution"): {"quad_count", "quad_area", "tolerance",
                                                  "relative_scale", "absolute_scale"},
    ("retopology", "quadremesh", "guidemode"): {"add", "over"},
    ("retopology", "remesh", "sizing"): {"uniform", "adaptive"},
    ("retopology", "remesh", "uvseams"): {"harden"},
    ("retopology", "uvflatten", "method"): {"scp", "abf"},
    ("retopology", "uvrelax", "packingmethod"): {"none", "rectangle"},
    ("rigging-kinefx", "kinefx::rigdoctor", "onfailure"): {"error"},
    ("rigging-kinefx", "kinefx::jointcapturebiharmonic", "tetmethod"): {"adaptive", "exact"},
    ("rigging-kinefx", "kinefx::jointdeform", "method"): {"linear", "dualquat"},
    ("rigging-kinefx", "kinefx::orientjoints", "chainoperation0"): {"worldup", "spine"},
    ("rigging-kinefx", "kinefx::motionclipevaluate", "mode"): {"custom"},
    ("rigging-kinefx", "kinefx::rigstashpose", "mode"): {"store"},
    ("rigging-kinefx", "apex::autorigcomponent", "componentsource"): {
        "fktransform", "bonedeform", "root", "spine", "multiik", "reversefoot",
        "hand", "neck", "twist", "lookat"},
}

# Backticked words that are not Houdini parameters or node types. Each is
# either an attribute or group a node writes, a value the text sets, or a
# tool of this assistant.
OTHER = {
    "seams", "guide", "guide_mask", "uv_distortion", "tris", "quads", "ngons",
    "quad_share", "poles3", "poles5", "odd_valence", "max_dev", "mean_dev",
    "inside_out", "inconsistent_winding", "degenerate_prims", "look", "check_model",
    "check_motion", "name", "transform", "localtransform", "boneCapture",
    "boneCapture_data", "tags", "L_Arm", "L_", "R_", "L_*", "R_*", "_l", "_r",
    "rest_transform", "unweighted", "unnormalised", "over_4", "worst_sum_error",
    "max_edge_stretch", "modeling-finish", "modeling-organic", "retopology",
    "animation", "quadremesh", "tangentfield", "remesh",
}


def _books():
    from houdini_copilot import playbooks
    return {b["slug"]: b for b in playbooks.all_playbooks() if b["slug"] in SLUGS}


def _strip_fences(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.S)


def _vex_blocks(text: str) -> list[str]:
    return re.findall(r"```vex\n(.*?)```", text, flags=re.S)


def _short(node: str) -> str:
    return node.split("::")[-1]


@unittest.skipIf(hou is None, "run this under hython")
class NewPlaybooks(unittest.TestCase):
    def setUp(self):
        hou.hipFile.clear(suppress_save_prompt=True)
        self.geo = hou.node("/obj").createNode("geo", "work")
        self.books = _books()
        self.assertEqual(sorted(self.books), sorted(SLUGS))

    # helpers -------------------------------------------------------------

    def make(self, type_name, name=None, inputs=(), **parms):
        node = self.geo.createNode(type_name, name)
        for i, src in enumerate(inputs):
            if isinstance(src, tuple):
                node.setInput(i, src[0], src[1])
            elif src is not None:
                node.setInput(i, src)
        for key, val in parms.items():
            tup = node.parmTuple(key)
            self.assertIsNotNone(tup, f"{type_name} has no parm {key}")
            tup.set(val if isinstance(val, (tuple, list)) else (val,))
        return node

    def cook(self, node):
        try:
            node.cook(force=True)
        except hou.OperationFailed:
            pass
        self.assertEqual(node.errors(), (), f"{node.path()}: {node.errors()}")
        return node.geometry()

    def detail_wrangle(self, snippet, inputs):
        w = self.make("attribwrangle", inputs=inputs, snippet=snippet, **{"class": "detail"})
        geo = self.cook(w)
        return {a.name(): geo.attribValue(a.name()) for a in geo.globalAttribs()}

    # 1 and 2: nodes, parms, menus -----------------------------------------

    def test_the_front_matter_and_size(self):
        for slug, book in self.books.items():
            self.assertTrue(book["title"] and book["when"] and book["nodes"], slug)
            words = len(book["body"].split())
            self.assertTrue(120 <= words <= 1000, f"{slug}: {words} words")

    def test_every_listed_node_exists(self):
        cats = hou.nodeTypeCategories()
        missing = []
        for slug, book in self.books.items():
            for key in book["nodes"]:
                cat, _, name = key.partition("/")
                types = cats[cat].nodeTypes()
                found = name in types or any(
                    t.startswith(name + "::") or ("::" in t and name in t.split("::"))
                    for t in types)
                if not found:
                    missing.append(f"{slug}: {key}")
        self.assertEqual(missing, [])

    def test_every_named_parm_and_menu_choice_exists(self):
        problems, count = [], 0
        for slug, nodes in PARMS.items():
            listed = {_short(n.partition("/")[2]) for n in self.books[slug]["nodes"]}
            for node_type, parms in nodes.items():
                self.assertIn(_short(node_type), listed, f"{slug}: {node_type} not listed")
                node = self.geo.createNode(node_type)
                for parm in parms:
                    count += 1
                    if node.parmTuple(parm) is None:
                        problems.append(f"{slug}: {node.type().name()} has no parm {parm}")
                node.destroy()
        for (slug, node_type, parm), tokens in MENUS.items():
            node = self.geo.createNode(node_type)
            tup = node.parmTuple(parm)
            items = {str(i).lower() for i in tup.parmTemplate().menuItems()}
            if not items:                               # a script menu: evaluate it
                items = {str(i).lower() for i in node.parm(parm).menuItems()}
            for token in tokens:
                count += 1
                if token.lower() not in items:
                    problems.append(f"{slug}: {node_type}.{parm} has no choice {token}: {sorted(items)[:12]}")
            node.destroy()
        self.assertEqual(problems, [])
        print(f"\nverified {count} parms and menu choices")

    def test_every_backticked_word_is_accounted_for(self):
        unknown = {}
        total = 0
        for slug, book in self.books.items():
            known = set(OTHER)
            for key in book["nodes"]:
                name = key.partition("/")[2]
                known.update({name, _short(name)})
                node = self.geo.createNode(name)
                for parm in node.parms():
                    known.add(parm.name())
                for tup in node.parmTuples():
                    known.add(tup.name())
                    tpl = tup.parmTemplate()
                    if tpl.type() == hou.parmTemplateType.Menu:
                        try:
                            known.update(tpl.menuItems())
                            known.update(node.parm(tup.name()).menuItems())
                        except hou.Error:
                            pass
                node.destroy()
            words = re.findall(r"`([^`\n]+)`", _strip_fences(book["body"]))
            total += len(words)
            bad = sorted({w for w in words if w not in known and w.lower() not in
                          {str(k).lower() for k in known}})
            if bad:
                unknown[slug] = bad
        self.assertEqual(unknown, {})
        print(f"\naccounted for {total} backticked words")

    # 4: the snippets and the claims behind them ----------------------------

    def test_retopology_chain_and_its_measurements(self):
        book = self.books["retopology"]["body"]
        guide_snippet, check_snippet = _vex_blocks(book)
        src = self.make("sphere", "src", type="polymesh", rows=60, cols=60)
        even = self.make("remesh", "even", [src], targetsize=0.05)
        geo = self.cook(even)
        tris = self.detail_wrangle(check_snippet, [even, src])
        self.assertGreater(tris["tris"], 0)             # the snippet sees triangles
        self.assertLess(tris["quad_share"], 1.0)

        for method in ("uniform", "rectangular"):
            quad = self.make("quadremesh", "quad_" + method, [even],
                             targetquadcount=1500, method=method)
            self.cook(quad)
            r = self.detail_wrangle(check_snippet, [quad, src])
            self.assertEqual(r["quad_share"], 1.0, method)
            self.assertEqual(r["ngons"], 0)
            self.assertEqual(r["odd_valence"], 0)
            self.assertEqual(r["poles3"] - r["poles5"], 8, method)      # a sphere
            self.assertLess(r["max_dev"], 0.02, method)                  # 1 percent of 2 m
            self.assertLess(r["mean_dev"], r["max_dev"])

        # a guide curve: the snippet cooks, and the guide changes the result
        ring = self.make("circle", "ring", type="poly", orient="zx", divs=60)
        guide = self.make("attribwrangle", "guide", [even, ring],
                          snippet=guide_snippet, **{"class": "primitive"})
        ggeo = self.cook(guide)
        names = {a.name() for a in ggeo.primAttribs()}
        self.assertTrue({"guide", "guide_mask"} <= names, names)
        plain = self.make("quadremesh", "plain", [guide], targetquadcount=1500, method="rectangular")
        guided = self.make("quadremesh", "guided", [guide], targetquadcount=1500, method="rectangular",
                           guide=1, guideattrib="guide", guidemaskattrib="guide_mask",
                           localguideweight=1.0)
        a, b = self.cook(plain), self.cook(guided)
        self.assertNotEqual([tuple(p.position()) for p in a.points()[:20]],
                            [tuple(p.position()) for p in b.points()[:20]])

        # symmetry and feature-edge parms cook
        sym = self.make("quadremesh", "sym", [even], targetquadcount=800, xaxis=1, mirroroutput=1)
        self.cook(sym)

        # LOD
        reduced = self.make("polyreduce", "lod", [quad], target="Output Polygon Count"
                            if False else 2, finalcount=600, preservequads=1)
        rgeo = self.cook(reduced)
        self.assertLess(len(rgeo.prims()), len(self.cook(quad).prims()))
        self.assertTrue(all(len(p.vertices()) == 4 for p in rgeo.prims()))

        # topo transfer keeps the template's topology
        template = self.make("sphere", "template", type="polymesh", rows=20, cols=20)
        target = self.make("xform", "target", [src], s=(1.3, 1.0, 1.0))
        moved = self.make("topotransfer", "moved", [template, target], enablelandmarks=0)
        self.assertEqual(len(self.cook(moved).prims()), len(self.cook(template).prims()))

        # UVs after retopology
        seam = self.make("uvautoseam", "seam", [quad])
        flat = self.make("uvflatten", "flat", [seam], seamgroup="seams")
        relax = self.make("uvrelax", "relax", [flat])
        lay = self.make("uvlayout", "lay", [relax])
        dist = self.make("labs::calculate_uv_distortion", "dist", [lay])
        for node in (seam, flat, relax, lay):
            self.cook(node)
        dgeo = self.cook(dist)
        self.assertIn("uv_distortion", {a.name() for a in dgeo.primAttribs() + dgeo.pointAttribs()
                                        + dgeo.vertexAttribs()})
        self.assertIn("seams", [g.name() for g in self.cook(seam).primGroups()
                                ] + [g.name() for g in self.cook(seam).edgeGroups()])

    def build_rig(self):
        tube = self.make("tube", "skin", type="poly", cap=1, height=4, rows=20, cols=12, t=(0, 2, 0))
        tube.parmTuple("rad").set((0.3, 0.3))
        line = self.make("line", "chain", points=5, dist=4)
        line.parmTuple("dir").set((0, 1, 0))
        doctor = self.make("kinefx::rigdoctor", "doctor", [line],
                           initmissingnames=1, sanitizenames=1, inittransforms=1, onfailure="error")
        orient = self.make("kinefx::orientjoints", "orient", [doctor])
        capture = self.make("kinefx::jointcapturebiharmonic", "capture", [tube, orient, orient])
        return tube, doctor, orient, capture

    def test_rig_chain_and_its_measurements(self):
        weight_snippet, stretch_snippet = _vex_blocks(self.books["rigging-kinefx"]["body"])
        tube, doctor, orient, capture = self.build_rig()

        sk = self.cook(doctor)
        attrs = {a.name() for a in sk.pointAttribs()}
        self.assertTrue({"name", "transform", "localtransform"} <= attrs, attrs)
        names = [p.attribValue("name") for p in sk.points()]
        self.assertEqual(len(set(names)), len(names))

        # the forward axis of each joint (X) points at its child, unit scale
        og = self.cook(orient)
        for prim in og.prims():
            a, b = [v.point() for v in prim.vertices()][:2]
            bone = (b.position() - a.position()).normalized()
            m = a.attribValue("transform")
            fwd = hou.Vector3(tuple(m)[0:3])
            self.assertAlmostEqual(fwd.length(), 1.0, 3)
            self.assertGreater(bone.dot(fwd.normalized()), 0.999)

        # capture, then the weight check
        self.cook(capture)
        unpack = self.make("captureattribunpack", "unpack", [(capture, 0)])
        ugeo = self.cook(unpack)
        self.assertIn("boneCapture_data", {a.name() for a in ugeo.pointAttribs()})
        r = self.detail_wrangle(weight_snippet, [unpack])
        self.assertEqual((r["unweighted"], r["unnormalised"]), (0, 0))
        self.assertLess(r["worst_sum_error"], 0.001)

        # the snippet finds a broken skin: one point stripped, one scaled
        broken = self.make("attribwrangle", "broken", [unpack], snippet="""
if (@ptnum == 0) f[]@boneCapture_data = array();
if (@ptnum == 1) {
    float w[] = f[]@boneCapture_data;
    for (int i = 0; i < len(w); i++) w[i] *= 1.5;
    f[]@boneCapture_data = w;
}
""", **{"class": "point"})
        self.cook(broken)
        r = self.detail_wrangle(weight_snippet, [broken])
        self.assertGreaterEqual(r["unweighted"], 1)
        self.assertGreaterEqual(r["unnormalised"], 1)

        # deform, bend the upper joints, measure the stretch: it grows with the bend
        def bend(degrees):
            bent = self.make("attribwrangle", None, [orient], snippet="""
if (@ptnum >= 3) {
    vector pivot = point(0, "P", 2);
    matrix3 r = ident();
    rotate(r, radians(%s), {0, 0, 1});
    @P = (@P - pivot) * r + pivot;
    @transform = @transform * r;
}
""" % degrees, **{"class": "point"})
            deform = self.make("kinefx::jointdeform", None, [(capture, 0), (capture, 1), bent],
                               method="dualquat")
            return bent, deform

        bent, deform = bend(20)
        rest = self.cook(capture)
        posed = self.cook(deform)
        moved = max((a.position() - b.position()).length()
                    for a, b in zip(rest.points(), posed.points()))
        self.assertGreater(moved, 0.1)
        mild = self.detail_wrangle(stretch_snippet, [deform, (capture, 0)])["max_edge_stretch"]
        harsh = self.detail_wrangle(stretch_snippet, [bend(60)[1], (capture, 0)])["max_edge_stretch"]
        self.assertGreaterEqual(mild, 1.0)
        self.assertLess(mild, 2.0)
        self.assertGreater(harsh, mild)
        rest_r = self.detail_wrangle(stretch_snippet, [(capture, 0), (capture, 0)])
        self.assertAlmostEqual(rest_r["max_edge_stretch"], 1.0, 3)

        # bonedeform takes the same three inputs
        bone = self.make("bonedeform", "bone", [(capture, 0), (capture, 1), bent])
        self.cook(bone)

        # proximity capture
        prox = self.make("kinefx::jointcaptureproximity", "prox", [tube, orient, orient], maxinfluences=4)
        self.cook(prox)

    def test_pack_and_autorig_nodes_cook_or_report_cleanly(self):
        tube, doctor, orient, capture = self.build_rig()
        pack = self.make("apex::packcharacter", "pack", [tube, orient], shapepath="/Base.shp",
                         skelpath="/Base.skel")
        self.cook(pack)
        comp = self.make("apex::autorigcomponent", "fk", [pack])
        comp.parm("componentsource").set("fktransform")
        self.cook(comp)
        add = self.make("apex::sceneaddcharacter", "add", [comp], charactername="hero")
        self.assertEqual(add.parm("charactername").eval(), "hero")

    def test_retarget_nodes_accept_two_skeletons(self):
        _, doctor, orient, _ = self.build_rig()
        for kind, ins in (("kinefx::biped_retarget", 2), ("kinefx::mappoints", 2),
                          ("kinefx::rigmatchpose", 2), ("kinefx::fullbodyik", 2)):
            node = self.make(kind, inputs=[orient] * ins)
            self.assertEqual(node.type().maxNumInputs(), ins, kind)
        stash = self.make("kinefx::rigstashpose", inputs=[orient], mode="store")
        self.cook(stash)


if __name__ == "__main__":
    unittest.main(verbosity=2)
