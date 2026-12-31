"""The parts file: a big model checked by arithmetic before it is built, and
the built model checked against it. No Houdini: parts_spec is pure Python.
The Houdini side (stand-ins, measured sections) is in tests/real_parts.py.

    .venv/Scripts/python.exe -m unittest tests.test_parts_spec -v
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import playbooks, policy  # noqa: E402
from houdini_copilot_bridge import parts_spec  # noqa: E402

# A small beacon: a base plate, a post standing on it, a lamp on the post.
BEACON = {
    "name": "beacon",
    "tolerance": 0.002,
    "bounds": {"min": [-0.2, 0, -0.2], "max": [0.2, 0.6, 0.2]},
    "sections": {
        "10_base": {
            "what": "Base plate.",
            "envelope": {"min": [-0.15, 0, -0.15], "max": [0.15, 0.05, 0.15]},
            "items": [{"id": "plate", "min": [-0.15, 0, -0.15],
                       "max": [0.15, 0.05, 0.15]}],
        },
        "20_post": {
            "what": "Post.",
            "envelope": {"min": [-0.03, 0.05, -0.03], "max": [0.03, 0.45, 0.03]},
            "attaches_to": ["10_base"],
            "items": [{"id": "tube", "center": [0, 0.25, 0], "size": [0.05, 0.4, 0.05]}],
        },
        "30_lamp": {
            "what": "Lamp head.",
            "envelope": {"min": [-0.08, 0.45, -0.08], "max": [0.08, 0.6, 0.08]},
            "attaches_to": ["20_post"],
            "items": [{"id": "head", "min": [-0.08, 0.45, -0.08],
                       "max": [0.08, 0.6, 0.08]}],
        },
    },
    "interfaces": {
        "base_to_post": {"between": ["10_base", "20_post"],
                         "note": "Plate top at y 0.05; 20_post builds the flange."},
        "post_to_lamp": {"between": ["20_post", "30_lamp"],
                         "note": "Post top at y 0.45; 30_lamp builds the socket."},
    },
}


def beacon() -> dict:
    return copy.deepcopy(BEACON)


def measured_as_designed(spec: dict) -> dict:
    return {name: {"min": sec["envelope"]["min"], "max": sec["envelope"]["max"],
                   "prims": 6}
            for name, sec in spec["sections"].items()}


class InspectTests(unittest.TestCase):
    def test_a_sound_file_passes(self):
        report = parts_spec.inspect(beacon())
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["sections"], ["10_base", "20_post", "30_lamp"])

    def test_json_text_is_read_too(self):
        self.assertTrue(parts_spec.inspect(json.dumps(BEACON))["ok"])

    def test_an_item_outside_its_envelope(self):
        spec = beacon()
        spec["sections"]["20_post"]["items"][0]["size"] = [0.05, 0.43, 0.05]
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("20_post.tube" in i and "+y" in i for i in issues), issues)

    def test_attached_sections_that_do_not_meet(self):
        spec = beacon()
        spec["sections"]["30_lamp"]["envelope"]["min"][1] = 0.48
        spec["sections"]["30_lamp"]["items"][0]["min"][1] = 0.48
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("0.03 m apart" in i for i in issues), issues)

    def test_a_joint_nobody_owns(self):
        spec = beacon()
        del spec["interfaces"]["post_to_lamp"]
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("who builds the joint" in i for i in issues), issues)

    def test_unattached_envelopes_that_overlap(self):
        spec = beacon()
        spec["sections"]["40_sign"] = {
            "envelope": {"min": [0.0, 0.2, -0.01], "max": [0.1, 0.3, 0.01]}}
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("40_sign" in i and "do not attach" in i for i in issues), issues)

    def test_shared_space_written_in_an_interface_is_a_note(self):
        spec = beacon()
        spec["sections"]["40_sign"] = {
            "envelope": {"min": [0.0, 0.2, -0.01], "max": [0.1, 0.3, 0.01]},
            "floats": True}
        spec["interfaces"]["sign_on_post"] = {
            "between": ["20_post", "40_sign"], "note": "The sign clamps round the post."}
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(any("share space" in n for n in report["notes"]))

    def _spiked(self, **extra):
        spec = beacon()
        spec.update(extra)
        spec["sections"]["20_post"]["envelope"]["min"][1] = 0.0
        spec["sections"]["20_post"]["items"].append(
            {"id": "spike", "min": [-0.01, 0.02, -0.01], "max": [0.01, 0.1, 0.01]})
        return spec

    def test_attached_items_that_seat_are_a_note_by_default(self):
        report = parts_spec.inspect(self._spiked())
        self.assertTrue(report["ok"], report["issues"])
        self.assertIn("10_base.plate and 20_post.spike seat 0.03 m into each other.",
                      report["notes"])

    def test_attached_items_that_overlap_are_an_issue_when_flush(self):
        # The old rule, kept for fracture and simulation models.
        issues = parts_spec.inspect(self._spiked(joints="flush"))["issues"]
        self.assertIn('10_base.plate and 20_post.spike pass 0.03 m into each other; '
                      'with "joints": "flush" joined pieces touch and do not overlap.',
                      issues)

    def test_unattached_items_that_cross_are_an_issue(self):
        spec = self._spiked()
        spec["sections"]["20_post"]["attaches_to"] = []
        spec["interfaces"]["base_to_post"]["between"] = ["10_base", "20_post"]
        issues = parts_spec.inspect(spec)["issues"]
        self.assertIn("10_base.plate and 20_post.spike pass 0.03 m into each other, "
                      "and 10_base and 20_post do not attach. Move one, or attach "
                      "the sections.", issues)

    def test_a_bad_joints_value_is_an_issue(self):
        for bad in ("glued", 1, None):
            issues = parts_spec.inspect(beacon() | {"joints": bad})["issues"]
            self.assertTrue(any('"joints" must be "seated"' in i and '"flush"' in i
                                for i in issues), issues)
        for good in ("seated", "flush"):
            self.assertTrue(parts_spec.inspect(beacon() | {"joints": good})["ok"])

    def test_a_seated_pair_still_meets_for_face_fit_and_support(self):
        spec = beacon()
        # The post sinks 10 mm into the plate; its only contact is the seat.
        spec["sections"]["20_post"]["envelope"]["min"][1] = 0.04
        spec["sections"]["20_post"]["items"][0] = {
            "id": "tube", "min": [-0.025, 0.04, -0.025], "max": [0.025, 0.45, 0.025]}
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(any("seat 0.01 m" in n for n in report["notes"]), report["notes"])
        self.assertFalse(any("none of their items meet" in i or "held up" in i
                             for i in report["issues"]))

    def test_many_copies_seated_in_one_neighbour_give_one_note(self):
        spec = fan()
        spec["sections"]["20_vanes"]["items"][0]["min"][0] = 0.09
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        seats = [n for n in report["notes"] if " seat " in n]
        self.assertEqual(len(seats), 1, seats)
        self.assertIn("10_hub.hub and 20_vanes.vane seat", seats[0])

    def test_assembly_lets_a_seated_attached_pair_pass(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["20_post"]["min"] = [-0.03, 0.04, -0.03]  # sunk into the plate
        report = parts_spec.assembly(
            spec, measured, {frozenset(("10_base", "20_post")): {"hits": 40, "distance": 0.0}})
        self.assertFalse(any("10_base and 20_post" in i for i in report["issues"]),
                         report["issues"])

    def test_bad_references_and_shapes(self):
        spec = beacon()
        spec["sections"]["20_post"]["attaches_to"].append("99_ghost")
        spec["interfaces"]["broken"] = {"note": "no between"}
        del spec["sections"]["30_lamp"]["envelope"]
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("99_ghost" in i for i in issues))
        self.assertTrue(any("interface broken" in i for i in issues))
        self.assertTrue(any("30_lamp: no envelope" in i for i in issues))

    def test_unreadable_files_raise(self):
        for bad in ("{", [], {"sections": {}},
                    {"sections": {"a": {"envelope": {"min": [0, 0], "max": [1, 1, 1]}}}},
                    {"sections": {"a": {"envelope": {"min": [2, 0, 0], "max": [1, 1, 1]}}}},
                    {"tolerance": -1, "sections": {"a": {}}}):
            with self.assertRaises(parts_spec.SpecError, msg=repr(bad)):
                parts_spec.inspect(bad)


class HardeningTests(unittest.TestCase):
    def issues(self, spec):
        return parts_spec.inspect(spec)["issues"]

    def test_bad_field_types_are_issues_not_crashes(self):
        for field, value in (("attaches_to", 5), ("attaches_to", [["10_base"]]),
                             ("attaches_to", "10_base"), ("items", 5)):
            spec = beacon()
            spec["sections"]["20_post"][field] = value
            issues = self.issues(spec)
            self.assertTrue(any(f"20_post: {field} must be" in i for i in issues),
                            (field, value, issues))
        spec = beacon()
        spec["sections"]["20_post"]["items"].append(7)
        self.assertTrue(any("item 2 must be an object" in i for i in self.issues(spec)))
        for value in ([1, 2], "x"):
            spec = beacon()
            spec["interfaces"] = value
            self.assertTrue(any('"interfaces" must be' in i for i in self.issues(spec)))
        spec = beacon()
        spec["interfaces"]["odd"] = {"between": [{}, {}]}
        self.assertTrue(any("interface odd" in i for i in self.issues(spec)))
        spec = beacon()
        spec["interfaces"]["self"] = {"between": ["10_base", "10_base"]}
        self.assertTrue(any("interface self" in i for i in self.issues(spec)))
        spec = beacon()
        spec["interfaces"]["bare"] = "text"
        self.assertTrue(any("interface bare: must be an object" in i
                            for i in self.issues(spec)))
        spec = beacon()
        spec["bounds"] = [0, 1]
        self.assertTrue(any('"bounds" must be' in i for i in self.issues(spec)))

    def test_names_must_be_usable_node_names(self):
        for bad in ("a b", "../x", "OUT", "MERGE_SECTIONS", ".hidden"):
            spec = beacon()
            spec["sections"][bad] = {
                "envelope": {"min": [0.15, 0, 0.15], "max": [0.2, 0.05, 0.2]}}
            self.assertTrue(any(bad in i for i in self.issues(spec)), bad)
        spec = beacon()
        spec["sections"]["a-b.c"] = {
            "envelope": {"min": [0.15, 0, 0.15], "max": [0.2, 0.05, 0.2]}}
        self.assertFalse(any("a-b.c" in i for i in self.issues(spec)))

    def test_non_finite_numbers_are_refused(self):
        spec = beacon()
        spec["sections"]["10_base"]["envelope"]["max"][0] = float("nan")
        with self.assertRaises(parts_spec.SpecError):
            parts_spec.inspect(spec)
        with self.assertRaises(parts_spec.SpecError):
            parts_spec.inspect('{"tolerance": Infinity, "sections": {"a": {}}}')

    def test_min_and_center_together_is_a_clear_error(self):
        spec = beacon()
        spec["sections"]["20_post"]["items"][0]["min"] = [0, 0, 0]
        with self.assertRaisesRegex(parts_spec.SpecError, "not both"):
            parts_spec.inspect(spec)

    def test_more_arithmetic(self):
        spec = beacon()
        spec["sections"]["10_base"]["envelope"]["max"][1] = 0.0
        spec["sections"]["10_base"]["items"] = []
        self.assertTrue(any("10_base: envelope has no thickness" in i
                            for i in self.issues(spec)))
        spec = beacon()
        spec["sections"]["20_post"]["envelope"] = copy.deepcopy(
            spec["sections"]["10_base"]["envelope"])
        spec["sections"]["20_post"]["items"] = []
        self.assertTrue(any("have the same envelope" in i for i in self.issues(spec)))
        spec = beacon()
        spec["sections"]["10_base"]["items"].append(
            {"id": "copy", "min": [-0.15, 0, -0.15], "max": [0.15, 0.05, 0.15]})
        self.assertTrue(any("10_base.plate and 10_base.copy are the same box" in i
                            for i in self.issues(spec)))
        spec = beacon()
        spec["interfaces"]["far"] = {"between": ["10_base", "30_lamp"], "note": ""}
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(any("neither attach nor meet" in n for n in report["notes"]))


class AssemblyTests(unittest.TestCase):
    def test_built_as_designed_is_clean(self):
        spec = beacon()
        report = parts_spec.assembly(spec, measured_as_designed(spec))
        self.assertTrue(report["clean"], report["issues"])

    def test_missing_and_outside(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["30_lamp"] = None
        measured["20_post"] = {"min": [-0.03, 0.05, -0.03], "max": [0.05, 0.45, 0.03],
                               "prims": 10}
        report = parts_spec.assembly(spec, measured)
        self.assertIn("30_lamp: not built (no geometry).", report["issues"])
        self.assertTrue(any("20_post: leaves its envelope by +x 0.02" in i
                            for i in report["issues"]), report["issues"])
        self.assertEqual(report["sections"]["20_post"]["outside"], ["+x 0.02"])

    def test_a_floating_section(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["30_lamp"] = {"min": [-0.08, 0.5, -0.08], "max": [0.08, 0.6, 0.08],
                               "prims": 6}
        issues = parts_spec.assembly(spec, measured)["issues"]
        self.assertTrue(any("20_post and 30_lamp should touch but are 0.05 m apart" in i
                            and "interface post_to_lamp" in i for i in issues), issues)

    def test_surfaces_decide_unattached_overlaps(self):
        spec = beacon()
        spec["sections"]["40_ring"] = {
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]},
            "floats": True}
        measured = measured_as_designed(spec)
        pair = frozenset(("20_post", "40_ring"))
        ring_round_post = parts_spec.assembly(spec, measured, {pair: {"hits": 0}})
        self.assertTrue(ring_round_post["clean"], ring_round_post["issues"])
        through = parts_spec.assembly(spec, measured, {pair: {"hits": 12}})
        self.assertTrue(any("touch or cross at 12 points" in i
                            and "No interface covers 20_post and 40_ring" in i
                            for i in through["issues"]), through["issues"])
        unmeasured = parts_spec.assembly(spec, measured)
        self.assertTrue(unmeasured["clean"])
        self.assertTrue(any("not measured" in n for n in unmeasured["notes"]))

    def test_an_intersect_issue_quotes_the_interface(self):
        spec = beacon()
        spec["sections"]["40_ring"] = {
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]},
            "floats": True}
        spec["interfaces"]["ring"] = {"between": ["20_post", "40_ring"],
                                      "note": "40_ring keeps 5 mm clear of the post."}
        measured = measured_as_designed(spec)
        report = parts_spec.assembly(spec, measured,
                                     {frozenset(("20_post", "40_ring")): {"hits": 3}})
        self.assertTrue(any("interface ring: 40_ring keeps 5 mm clear" in i
                            for i in report["issues"]), report["issues"])

    def test_meeting_standins_are_a_note(self):
        spec = beacon()
        spec["sections"]["40_ring"] = {
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]},
            "floats": True}
        measured = measured_as_designed(spec)
        measured["40_ring"]["standin"] = True
        report = parts_spec.assembly(spec, measured,
                                     {frozenset(("20_post", "40_ring")): {"hits": 8}})
        self.assertTrue(report["clean"], report["issues"])
        self.assertTrue(any("stand-ins meet" in n for n in report["notes"]))

    def test_a_thin_fin_crossing_is_still_tested(self):
        spec = beacon()
        spec["sections"]["40_fin"] = {
            "envelope": {"min": [-0.1, 0.3, -0.001], "max": [0.1, 0.32, 0.001]}}
        measured = measured_as_designed(spec)
        report = parts_spec.assembly(spec, measured,
                                     {frozenset(("20_post", "40_fin")): {"hits": 4}})
        self.assertTrue(any("40_fin" in i and "4 points" in i for i in report["issues"]))

    def test_attached_surfaces_that_do_not_touch(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        pair = frozenset(("20_post", "30_lamp"))
        apart = parts_spec.assembly(spec, measured, {pair: {"hits": 0, "distance": 0.01}})
        self.assertTrue(any("should touch but are 0.01 m apart" in i
                            for i in apart["issues"]), apart["issues"])
        touching = parts_spec.assembly(spec, measured, {pair: {"hits": 5}})
        self.assertTrue(touching["clean"], touching["issues"])

    def test_built_sections_that_pass_into_each_other_seat_by_default(self):
        spec = beacon()
        pair = frozenset(("10_base", "20_post"))
        report = parts_spec.assembly(spec, measured_as_designed(spec),
                                     {pair: {"hits": 8, "depth": 0.01}})
        self.assertIn("10_base and 20_post seat 0.01 m into each other.",
                      report["notes"])
        self.assertTrue(report["clean"], report["issues"])

    def test_flush_joints_make_a_built_overlap_an_issue(self):
        spec = beacon()
        spec["joints"] = "flush"
        pair = frozenset(("10_base", "20_post"))
        report = parts_spec.assembly(spec, measured_as_designed(spec),
                                     {pair: {"hits": 8, "depth": 0.01}})
        self.assertFalse(report["clean"])
        text = " | ".join(report["issues"])
        self.assertIn("10_base and 20_post pass 0.01 m into each other; with "
                      "\"joints\": \"flush\" joined sections touch and do not "
                      "overlap.", text)
        self.assertIn("interface base_to_post", text)

    def test_no_depth_behaves_as_before(self):
        spec = beacon()
        spec["joints"] = "flush"
        pair = frozenset(("10_base", "20_post"))
        report = parts_spec.assembly(spec, measured_as_designed(spec),
                                     {pair: {"hits": 8}})
        self.assertTrue(report["clean"], report["issues"])
        self.assertFalse(any("into each other" in n for n in report["notes"]))

    def test_a_depth_within_the_tolerance_is_ignored(self):
        for joints in ("seated", "flush"):
            spec = beacon()
            spec["joints"] = joints
            pair = frozenset(("10_base", "20_post"))
            report = parts_spec.assembly(spec, measured_as_designed(spec),
                                         {pair: {"hits": 8, "depth": 0.002}})
            self.assertTrue(report["clean"], report["issues"])
            self.assertFalse(any("into each other" in n for n in report["notes"]))

    def test_a_depth_that_could_not_be_measured_is_noted(self):
        spec = beacon()
        pair = frozenset(("10_base", "20_post"))
        report = parts_spec.assembly(spec, measured_as_designed(spec), {
            pair: {"hits": 8, "depth_skipped": "too much work"}})
        self.assertTrue(any("depth not measured (too much work)" in n
                            for n in report["notes"]), report["notes"])

    def test_skipped_pairs_are_noted_even_when_covered(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        report = parts_spec.assembly(spec, measured, {
            frozenset(("20_post", "30_lamp")): {"skipped": "30_lamp has Sphere primitives"}})
        self.assertTrue(any("not measured (30_lamp has Sphere" in n
                            for n in report["notes"]), report["notes"])

    def test_a_section_that_fails_to_cook(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["20_post"] = {"error": "Invalid source"}
        issues = parts_spec.assembly(spec, measured)["issues"]
        self.assertIn("20_post: fails to cook: Invalid source. Fix it in 20_post.", issues)

    def test_standins_and_strays_are_noted(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["10_base"]["standin"] = True
        measured["99_extra"] = None
        notes = parts_spec.assembly(spec, measured)["notes"]
        self.assertIn("10_base: still the stand-in box.", notes)
        self.assertIn("99_extra: built, but not in the parts file.", notes)


# A small fan: a hub, six vanes round it, a guard ring held by four struts.
def fan() -> dict:
    return {
        "name": "fan",
        "tolerance": 0.002,
        "bounds": {"min": [-0.5, 0, -0.5], "max": [0.5, 0.2, 0.5]},
        "sections": {
            "10_hub": {
                "envelope": {"min": [-0.1, 0, -0.1], "max": [0.1, 0.2, 0.1]},
                "items": [{"id": "hub", "shape": "cylinder", "axis": "y",
                           "center": [0, 0.1, 0], "radius": 0.1, "length": 0.2}],
            },
            "20_vanes": {
                "envelope": {"min": [-0.4, 0.05, -0.4], "max": [0.4, 0.15, 0.4]},
                "attaches_to": ["10_hub"],
                "items": [{"id": "vane", "min": [0.1, 0.09, -0.02],
                           "max": [0.4, 0.11, 0.02],
                           "repeat": {"count": 6, "axis": "y"}}],
            },
        },
        "interfaces": {"hub_vanes": {"between": ["10_hub", "20_vanes"],
                                     "note": "Vanes butt onto the hub wall."}},
    }


class ShapeTests(unittest.TestCase):
    def test_vanes_round_a_round_hub_pass(self):
        # Boxes for the hub would cry clash at the corners; a cylinder does not.
        report = parts_spec.inspect(fan())
        self.assertTrue(report["ok"], report["issues"])

    def test_too_many_copies_collide(self):
        spec = fan()
        spec["sections"]["20_vanes"]["items"][0]["repeat"]["count"] = 40
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("20_vanes.vane: copies" in i and "into each other" in i
                            for i in issues), issues)

    def test_a_turned_copy_leaves_the_envelope(self):
        spec = fan()
        spec["sections"]["20_vanes"]["envelope"] = {
            "min": [-0.4, 0.05, -0.1], "max": [0.4, 0.15, 0.1]}
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("20_vanes.vane: leaves its section's envelope" in i
                            for i in issues), issues)

    def test_a_vane_through_the_hub_is_a_seat_unless_flush_or_unattached(self):
        spec = fan()
        spec["sections"]["20_vanes"]["items"][0]["min"][0] = 0.05
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(any("10_hub.hub and 20_vanes.vane seat" in n
                            for n in report["notes"]), report["notes"])
        spec["joints"] = "flush"
        self.assertTrue(any("10_hub.hub and 20_vanes.vane pass" in i
                            for i in parts_spec.inspect(spec)["issues"]))
        spec["joints"] = "seated"
        spec["sections"]["20_vanes"]["attaches_to"] = []
        self.assertTrue(any("do not attach" in i and "10_hub" in i and "20_vanes" in i
                            for i in parts_spec.inspect(spec)["issues"]))

    def test_an_angled_strut_is_measured_turned(self):
        spec = fan()
        # A 0.3 m strut turned 45 degrees about z reaches about 0.21 m up.
        spec["sections"]["20_vanes"]["items"].append(
            {"id": "strut", "center": [0.25, 0.1, 0.3], "size": [0.3, 0.02, 0.02],
             "rotate": {"axis": "z", "degrees": 45}})
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("20_vanes.strut: leaves" in i and "+y" in i
                            for i in issues), issues)

    def test_bad_shapes_are_clear_errors(self):
        for item in ({"shape": "cylinder", "center": [0, 0, 0], "radius": 1, "length": 1},
                     {"shape": "cone", "center": [0, 0, 0]},
                     {"min": [0, 0, 0], "max": [1, 1, 1], "repeat": {"count": 0, "axis": "y"}},
                     {"min": [0, 0, 0], "max": [1, 1, 1], "rotate": {"axis": "w", "degrees": 3}}):
            spec = fan()
            spec["sections"]["10_hub"]["items"] = [item]
            with self.assertRaises(parts_spec.SpecError, msg=item):
                parts_spec.inspect(spec)

    def test_count_without_repeat_is_a_note(self):
        spec = fan()
        spec["sections"]["20_vanes"]["items"][0].pop("repeat")
        spec["sections"]["20_vanes"]["items"][0]["count"] = 6
        notes = parts_spec.inspect(spec)["notes"]
        self.assertTrue(any("count but no repeat" in n for n in notes), notes)


class SupportTests(unittest.TestCase):
    def test_a_section_nothing_holds(self):
        spec = beacon()
        del spec["sections"]["30_lamp"]["attaches_to"]
        del spec["interfaces"]["post_to_lamp"]
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any(i.startswith("30_lamp is not held up") for i in issues), issues)
        spec["sections"]["30_lamp"]["floats"] = True
        self.assertFalse(any("held up" in i for i in parts_spec.inspect(spec)["issues"]))

    def test_envelopes_that_meet_only_at_an_edge(self):
        spec = beacon()
        spec["sections"]["30_lamp"]["envelope"] = {"min": [0.03, 0.45, -0.08],
                                                   "max": [0.1, 0.6, 0.1]}
        spec["sections"]["30_lamp"]["items"] = []
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("only meet along an edge" in i for i in issues), issues)

    def test_attached_sections_whose_items_do_not_meet(self):
        spec = beacon()
        spec["sections"]["30_lamp"]["items"][0]["min"][1] = 0.47
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("none of their items meet" in i and "30_lamp.head" in i
                            for i in issues), issues)
        spec["sections"]["30_lamp"]["items"].append({"id": "socket", "note": "drawn"})
        report = parts_spec.inspect(spec)
        self.assertFalse(any("none of their items meet" in i for i in report["issues"]))
        self.assertTrue(any("without a shape may make the joint" in n
                            for n in report["notes"]))

    def test_a_built_section_left_hanging(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["20_post"]["max"] = [0.03, 0.40, 0.03]  # 5 cm short of the lamp
        issues = parts_spec.assembly(spec, measured)["issues"]
        self.assertTrue(any("should touch" in i for i in issues), issues)
        self.assertTrue(any(i.startswith("30_lamp is not held up") for i in issues), issues)
        self.assertFalse(any(i.startswith("20_post is not held") for i in issues))

    def test_an_unbuilt_carrier_does_not_drop_what_it_holds(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["20_post"] = None
        issues = parts_spec.assembly(spec, measured)["issues"]
        self.assertFalse(any("held up" in i for i in issues), issues)

    def test_a_head_overhanging_its_post_tips(self):
        spec = beacon()
        measured = measured_as_designed(spec)
        measured["30_lamp"]["min"] = [0.02, 0.45, -0.08]
        measured["30_lamp"]["max"] = [0.3, 0.6, 0.08]
        notes = parts_spec.assembly(spec, measured)["notes"]
        self.assertTrue(any(n.startswith("30_lamp rests on 20_post") and "tips" in n
                            for n in notes), notes)


class WiringTests(unittest.TestCase):
    def test_the_tools_are_offered_hidden_and_reads_are_read_only(self):
        for name in ("check_parts_spec", "build_part_standins", "check_parts_assembly"):
            self.assertIn(name, policy.ALL_TOOLS)
            self.assertIn(name, policy.HIDDEN)
        self.assertIn("check_parts_spec", policy.READ_ONLY)
        self.assertIn("check_parts_assembly", policy.READ_ONLY)
        self.assertNotIn("build_part_standins", policy.READ_ONLY)

    def test_the_playbook_exists_and_names_the_tools(self):
        book = playbooks.get("modeling-by-parts")
        for name in ("check_parts_spec", "build_part_standins",
                     "check_parts_assembly", "use_read_tool", "use_tool"):
            self.assertIn(name, book)


if __name__ == "__main__":
    unittest.main()
