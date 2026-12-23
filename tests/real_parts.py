"""Parts-file modeling against a real Houdini without a window: stand-ins are
laid out, built sections are measured, and only true surface intersections
count. Not part of `unittest discover` (it uses a Houdini licence).

    .venv/Scripts/python.exe tests/real_parts.py -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
from test_parts_spec import beacon  # noqa: E402

houdini: headless.Houdini | None = None


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def data(reply):
    assert reply.get("status") == "success", reply
    return reply["data"]


def with_ring() -> dict:
    """The beacon with a clamp ring round the post, sharing its space."""
    spec = beacon()
    spec["sections"]["40_ring"] = {
        "what": "Clamp ring round the post.",
        "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]},
        "floats": True}  # held off the post by something outside the test
    spec["interfaces"]["ring_on_post"] = {
        "between": ["20_post", "40_ring"],
        "note": "The ring wraps the post with 5 mm clearance; it never touches it."}
    return spec


class PartsTests(unittest.TestCase):
    def run_py(self, code):
        return houdini.value(code, "1")

    def assembly(self, path="/obj/beacon"):
        return data(houdini.execute("parts.check_parts_assembly", {"geo_path": path}))

    def layout(self, spec, path="/obj/beacon"):
        return data(houdini.execute("parts.build_part_standins",
                                    {"geo_path": path, "spec": spec}))

    def test_a_file_with_issues_is_not_laid_out(self):
        spec = beacon()
        del spec["interfaces"]["post_to_lamp"]
        self.assertFalse(self.layout(spec, "/obj/bad")["built"])
        spec = beacon()
        spec["sections"]["OUT"] = spec["sections"].pop("30_lamp")
        self.assertFalse(self.layout(spec, "/obj/bad")["built"])
        self.assertIsNone(houdini.value("", "hou.node('/obj/bad')"))

    def test_a_node_in_the_way_stops_the_layout_before_any_change(self):
        self.run_py("g = hou.node('/obj').createNode('geo', 'blocked')\n"
                    "g.createNode('box', '20_post')")
        result = self.layout(beacon(), "/obj/blocked")
        self.assertFalse(result["built"])
        self.assertIn("not a section subnet", result["issues"][0])
        self.assertEqual(houdini.value("", "[c.name() for c in hou.node('/obj/blocked').children()]"),
                         ["20_post"])

    def test_lay_out_build_and_check(self):
        spec = with_ring()
        result = self.layout(spec)
        self.assertTrue(result["built"], result)
        self.assertEqual(set(result["sections"].values()), {"created"})
        size = houdini.value("", "list(hou.node('/obj/beacon/OUT').geometry()"
                             ".boundingBox().sizevec())")
        for got, want in zip(size, [0.3, 0.6, 0.3]):
            self.assertAlmostEqual(got, want, places=5)
        self.assertTrue(data(houdini.execute(
            "parts.check_parts_spec", {"geo_path": "/obj/beacon"}))["ok"])

        # Stand-ins: the ring box meets the post box, which is only a note.
        report = self.assertClean(self.assembly())
        self.assertTrue(any("stand-ins meet" in n for n in report["notes"]), report)

        # A real ring round the post, a post rebuilt without its stand-in,
        # and a lamp whose STANDIN is tuned upward (built, and floating).
        self.run_py(
            "geo = hou.node('/obj/beacon')\n"
            "ring = geo.node('40_ring')\n"
            "ring.node('STANDIN').destroy()\n"
            "t = ring.createNode('torus')\n"
            "t.parmTuple('rad').set((0.045, 0.015))\n"
            "t.parmTuple('t').set((0, 0.22, 0))\n"
            "ring.node('output0').setInput(0, t)\n"
            "post = geo.node('20_post')\n"
            "post.node('STANDIN').destroy()\n"
            "b = post.createNode('box')\n"
            "b.parmTuple('size').set((0.03, 0.4, 0.03))\n"
            "b.parmTuple('t').set((0, 0.25, 0))\n"
            "post.node('output0').setInput(0, b)\n"
            "lamp = geo.node('30_lamp').node('STANDIN')\n"
            "lamp.parmTuple('t').set((0, 0.56, 0))\n"
            "lamp.parmTuple('size').set((0.16, 0.08, 0.16))\n")
        report = self.assembly()
        issues = " | ".join(report["issues"])
        self.assertNotIn("40_ring", issues)
        self.assertIn("20_post and 30_lamp should touch", issues)
        self.assertIn("interface post_to_lamp", issues)
        self.assertNotIn("standin", report["sections"]["30_lamp"])

        # The user adds a finish node after the merge; a revised file keeps
        # it, keeps the tuned lamp and resizes only untouched stand-ins.
        self.run_py("geo = hou.node('/obj/beacon')\n"
                    "n = geo.createNode('normal', 'finish')\n"
                    "n.setInput(0, geo.node('MERGE_SECTIONS'))\n"
                    "geo.node('OUT').setInput(0, n)")
        spec["sections"]["10_base"]["envelope"]["max"][0] = 0.16
        result = self.layout(spec)
        self.assertEqual(result["sections"]["40_ring"], "kept (already built)")
        self.assertEqual(result["sections"]["30_lamp"], "kept (already built)")
        self.assertEqual(result["sections"]["10_base"], "stand-in resized")
        self.assertIn("out_kept", result)
        self.assertEqual(houdini.value("", "hou.node('/obj/beacon/OUT').input(0).name()"),
                         "finish")

        # Lamp back on the post: clean.
        self.run_py("lamp = hou.node('/obj/beacon/30_lamp/STANDIN')\n"
                    "lamp.parmTuple('t').set((0, 0.525, 0))\n"
                    "lamp.parmTuple('size').set((0.16, 0.15, 0.16))")
        self.assertClean(self.assembly())

        # A base that is a flat ring: boxes touch the post, surfaces do not.
        self.run_py("base = hou.node('/obj/beacon/10_base')\n"
                    "base.node('STANDIN').destroy()\n"
                    "t = base.createNode('torus')\n"
                    "t.parmTuple('rad').set((0.12, 0.025))\n"
                    "t.parmTuple('t').set((0, 0.025, 0))\n"
                    "t.parmTuple('r').set((0, 0, 0))\n"
                    "base.node('output0').setInput(0, t)")
        issues = " | ".join(self.assembly()["issues"])
        self.assertIn("10_base and 20_post should touch", issues)

        # A primitive sphere is not measured, and says so.
        self.run_py("ring = hou.node('/obj/beacon/40_ring')\n"
                    "s = ring.createNode('sphere')\n"
                    "s.parmTuple('rad').set((0.05, 0.02, 0.05))\n"
                    "s.parmTuple('t').set((0, 0.22, 0))\n"
                    "ring.node('output0').setInput(0, s)")
        report = self.assembly()
        self.assertTrue(any("40_ring has Sphere" in n for n in report["notes"]), report)

        # A section that fails to cook names itself.
        self.run_py("ring = hou.node('/obj/beacon/40_ring')\n"
                    "w = ring.createNode('attribwrangle')\n"
                    "w.parm('snippet').set('@P.y += ;')\n"
                    "w.setInput(0, ring.node('sphere1'))\n"
                    "ring.node('output0').setInput(0, w)")
        issues = " | ".join(self.assembly()["issues"])
        self.assertIn("40_ring: fails to cook", issues)

    def assertClean(self, report):
        self.assertTrue(report["clean"], report)
        return report

    def test_attached_sections_built_overlapping_report_their_depth(self):
        spec = {
            "name": "stack", "tolerance": 0.002,
            "sections": {
                "10_low": {"envelope": {"min": [-0.1, 0, -0.1], "max": [0.1, 0.1, 0.1]},
                           "items": [{"id": "block", "min": [-0.1, 0, -0.1],
                                      "max": [0.1, 0.1, 0.1]}]},
                "20_high": {"envelope": {"min": [-0.1, 0.09, -0.1], "max": [0.1, 0.2, 0.1]},
                            "attaches_to": ["10_low"],
                            "items": [{"id": "block", "min": [-0.1, 0.1, -0.1],
                                       "max": [0.1, 0.2, 0.1]}]},
            },
            "interfaces": {"joint": {"between": ["10_low", "20_high"],
                                     "note": "20_high builds the joint."}},
        }
        self.assertTrue(self.layout(spec, "/obj/stack")["built"])
        # Real boxes: the upper one sunk 0.01 m into the lower one.
        self.run_py(
            "geo = hou.node('/obj/stack')\n"
            "for name, y, h in (('10_low', 0.05, 0.1), ('20_high', 0.14, 0.1)):\n"
            "    sec = geo.node(name)\n"
            "    sec.node('STANDIN').destroy()\n"
            "    b = sec.createNode('box')\n"
            "    b.parmTuple('size').set((0.2, h, 0.2))\n"
            "    b.parmTuple('t').set((0, y, 0))\n"
            "    sec.node('output0').setInput(0, b)\n")
        report = self.assembly("/obj/stack")
        self.assertTrue(report["clean"], report)
        note = " | ".join(report["notes"])
        self.assertIn("10_low and 20_high seat 0.01 m into each other", note)
        # The same model for fracture: joined sections must not overlap.
        spec["joints"] = "flush"
        self.layout(spec, "/obj/stack")
        report = self.assembly("/obj/stack")
        self.assertFalse(report["clean"], report)
        self.assertIn("pass 0.01 m into each other", " | ".join(report["issues"]))
        # Moved up to touch: no depth, clean.
        self.run_py("hou.node('/obj/stack/20_high').node('box1').parmTuple('t')"
                    ".set((0, 0.15, 0))")
        report = self.assembly("/obj/stack")
        self.assertTrue(report["clean"], report)
        self.assertFalse(any("into each other" in n for n in report["notes"]), report)

    def test_check_assembly_needs_a_laid_out_model(self):
        self.run_py("hou.node('/obj').createNode('geo', 'plain')")
        reply = houdini.execute("parts.check_parts_assembly", {"geo_path": "/obj/plain"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("build_part_standins", str(reply))


if __name__ == "__main__":
    unittest.main()
