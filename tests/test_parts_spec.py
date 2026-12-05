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
            "envelope": {"min": [0.0, 0.2, -0.01], "max": [0.1, 0.3, 0.01]}}
        spec["interfaces"]["sign_on_post"] = {
            "between": ["20_post", "40_sign"], "note": "The sign clamps round the post."}
        report = parts_spec.inspect(spec)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(any("share space" in n for n in report["notes"]))

    def test_items_of_two_sections_that_clash(self):
        spec = beacon()
        spec["sections"]["20_post"]["envelope"]["min"][1] = 0.0
        spec["sections"]["20_post"]["items"].append(
            {"id": "spike", "min": [-0.01, 0.02, -0.01], "max": [0.01, 0.1, 0.01]})
        issues = parts_spec.inspect(spec)["issues"]
        self.assertTrue(any("10_base.plate and 20_post.spike" in i for i in issues), issues)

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
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]}}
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
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]}}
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
            "envelope": {"min": [-0.06, 0.2, -0.06], "max": [0.06, 0.24, 0.06]}}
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
