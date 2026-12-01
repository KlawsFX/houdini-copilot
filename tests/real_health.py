"""Scene health check against a real Houdini without a window.

    env -u HOME .venv/Scripts/python.exe tests/real_health.py -v

Starts one hython (tests/headless.py), builds real scenes with plain hou
calls and checks that each finding is found, that a clean scene gives none,
and that the scan cooks nothing and changes nothing. Not part of
`unittest discover`, so the offline suite stays licence-free.

The headless bridge reports "success" even when the code it ran raised;
houdini.value() checks the `executed` flag, so a failing build step fails
the test instead of passing silently.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None
TMP = Path(tempfile.mkdtemp(prefix="health_"))


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)
    shutil.rmtree(TMP, ignore_errors=True)


def value(code: str, expression: str = "1"):
    return houdini.value(code, expression)


def lines(*rows: str) -> str:
    return "\n".join(rows)


def scan(max_nodes: int = 5000) -> dict:
    raw = value(lines("import json",
                      "from houdini_copilot import health",
                      f"_r = health.scan({max_nodes})"), "json.dumps(_r)")
    return json.loads(raw)


def paths(data: dict, kind: str) -> list:
    return sorted(item["path"] for item in data["findings"][kind]["items"])


def count(data: dict, kind: str) -> int:
    return data["findings"][kind]["count"]


PROBLEMS = ("errors", "warnings", "uncached_sims", "broken_refs", "heavy", "dead",
            "time_dependent")


SNAPSHOT = lines(
    "import json",
    "def _snapshot():",
    "    nodes = {}",
    "    walk = list(hou.node('/').children())",
    "    seen = []",
    "    while walk:",
    "        n = walk.pop()",
    "        seen.append(n)",
    "        if not n.isLockedHDA():  # reading inside a locked asset loads it, which is not the scan's doing",
    "            walk.extend(n.children())",
    "    for n in seen:",
    "        flags = [getattr(n, f)() for f in ('isDisplayFlagSet', 'isRenderFlagSet', 'isBypassed',",
    "                                           'isTemplateFlagSet', 'isHardLocked') if hasattr(n, f)]",
    "        parms = [(p.name(), str(p.rawValue()), len(p.keyframes())) for p in n.parms()]",
    "        nodes[n.path()] = [n.cookCount(), flags, parms, n.isSelected() if hasattr(n, 'isSelected') else None,",
    "                           list(n.errors()), [c.path() for c in n.inputs() if c] if hasattr(n, 'inputs') else []]",
    "    return {'nodes': nodes, 'frame': hou.frame(), 'selected': [n.path() for n in hou.selectedNodes()],",
    "            'unsaved': hou.hipFile.hasUnsavedChanges(), 'hip': hou.hipFile.path(),",
    "            'fps': hou.fps(), 'range': list(hou.playbar.frameRange())}",
)


class RealHealth(unittest.TestCase):
    def setUp(self):
        value(lines("from houdini_copilot import guard",
                    "with guard.trusted():",
                    "    hou.hipFile.clear(suppress_save_prompt=True)"))

    # -------------------------------------------------------------- findings

    def test_a_clean_scene_gives_no_findings(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'clean')",
            "b = g.createNode('box', 'box1')",
            "x = g.createNode('xform', 'xform1'); x.setInput(0, b)",
            "o = g.createNode('null', 'OUT'); o.setInput(0, x); o.setDisplayFlag(True); o.setRenderFlag(True)",
            "o.cook(force=True)"))
        data = scan()
        for kind in PROBLEMS:
            self.assertEqual(count(data, kind), 0, f"{kind}: {data['findings'][kind]}")
        self.assertEqual(data["error"], "")
        self.assertFalse(data["truncated"])
        from houdini_copilot import health
        self.assertEqual(health.headline(data), "Nothing wrong found")

    def test_errors_and_warnings(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'broken')",
            "b = g.createNode('box', 'box1')",
            "w = g.createNode('attribwrangle', 'badvex'); w.setInput(0, b)",
            "w.parm('snippet').set('@P.y += ;')",
            "w.setDisplayFlag(True)",
            "try:",
            "    w.cook(force=True)",
            "except hou.Error:",
            "    pass",
            "c = g.createNode('copytopoints::2.0', 'nopoints'); c.setInput(0, b)",
            "try:",
            "    c.cook(force=True)",
            "except hou.Error:",
            "    pass"))
        data = scan()
        self.assertIn("/obj/broken/badvex", paths(data, "errors"))
        detail = [i for i in data["findings"]["errors"]["items"] if i["path"].endswith("badvex")][0]
        self.assertTrue(detail["detail"])
        warned = value("[n.path() for n in hou.node('/obj/broken').children() if n.warnings()]",
                       "[n.path() for n in hou.node('/obj/broken').children() if n.warnings()]")
        for path in warned:  # whatever Houdini itself holds as a warning must be reported
            self.assertIn(path, paths(data, "warnings"))

    def test_uncached_sims_next_to_cached_ones(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'sims')",
            # uncached: goes straight to the output
            "v = g.createNode('vellumsolver', 'vellum_raw')",
            "o1 = g.createNode('null', 'OUT_vellum'); o1.setInput(0, v)",
            "p = g.createNode('pyrosolver', 'pyro_raw')",
            "o2 = g.createNode('null', 'OUT_pyro'); o2.setInput(0, p)",
            # cached: solver -> post step -> file cache -> output
            "f = g.createNode('flipsolver', 'flip_cached')",
            "step = g.createNode('xform', 'after'); step.setInput(0, f)",
            "fc = g.createNode('filecache', 'cache1'); fc.setInput(0, step)",
            "o3 = g.createNode('null', 'OUT_flip'); o3.setInput(0, fc); o3.setDisplayFlag(True)",
            # a bypassed file cache does not count
            "r = g.createNode('rbdbulletsolver', 'rbd_bypassed_cache')",
            "bc = g.createNode('filecache', 'cache_off'); bc.setInput(0, r); bc.bypass(True)",
            "o4 = g.createNode('null', 'OUT_rbd'); o4.setInput(0, bc)",
            # object level DOP networks: one read through a cache, one not
            "d1 = hou.node('/obj').createNode('dopnet', 'dops_cached')",
            "d2 = hou.node('/obj').createNode('dopnet', 'dops_raw')",
            "i1 = g.createNode('dopimport', 'imp_cached'); i1.parm('doppath').set('/obj/dops_cached')",
            "c1 = g.createNode('filecache', 'cache2'); c1.setInput(0, i1)",
            "o5 = g.createNode('null', 'OUT_d1'); o5.setInput(0, c1)",
            "i2 = g.createNode('dopimport', 'imp_raw'); i2.parm('doppath').set('/obj/dops_raw')",
            "o6 = g.createNode('null', 'OUT_d2'); o6.setInput(0, i2)"))
        data = scan()
        self.assertEqual(paths(data, "uncached_sims"), sorted([
            "/obj/dops_raw", "/obj/sims/pyro_raw", "/obj/sims/rbd_bypassed_cache",
            "/obj/sims/vellum_raw"]))
        self.assertEqual(count(data, "uncached_sims"), 4)

    def test_a_chain_without_a_sim_is_not_an_uncached_sim(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'plain')",
            "b = g.createNode('box'); n = g.createNode('null', 'OUT'); n.setInput(0, b); n.setDisplayFlag(True)"))
        self.assertEqual(count(scan(), "uncached_sims"), 0)

    def test_dead_branch_next_to_a_displayed_chain(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'branches')",
            "b = g.createNode('box', 'live_box')",
            "x = g.createNode('xform', 'live_xform'); x.setInput(0, b); x.setDisplayFlag(True)",
            "d1 = g.createNode('box', 'dead_box')",
            "d2 = g.createNode('subdivide', 'dead_end'); d2.setInput(0, d1)",
            "lone = g.createNode('grid', 'dead_grid')",
            # exempt: named like an output, a referenced node, a template
            "g.createNode('null', 'OUT_keep')",
            "target = g.createNode('null', 'target')",
            "om = g.createNode('object_merge', 'merge_it'); om.parm('objpath1').set(target.path())",
            "om.setDisplayFlag(False)",
            "t = g.createNode('sphere', 'templated'); t.setTemplateFlag(True)"))
        data = scan()
        dead = paths(data, "dead")
        self.assertEqual(dead, sorted(["/obj/branches/dead_end", "/obj/branches/dead_grid",
                                       "/obj/branches/merge_it"]))
        self.assertEqual(count(data, "dead"), 3)

    def test_missing_file_and_existing_files(self):
        real = TMP / "present.bgeo"
        real.write_bytes(b"x")
        (TMP / "seq.0001.bgeo").write_bytes(b"x")
        base = str(TMP).replace("\\", "/")
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'files')",
            "a = g.createNode('file', 'missing'); a.parm('file').set('$HIP/does_not_exist.$F4.bgeo')",
            f"b = g.createNode('file', 'present'); b.parm('file').set('{base}/present.bgeo')",
            f"c = g.createNode('file', 'sequence'); c.parm('file').set('{base}/seq.$F4.bgeo')",
            f"d = g.createNode('file', 'missing_seq'); d.parm('file').set('{base}/gone.$F4.bgeo')",
            "e = g.createNode('file', 'expression'); e.parm('file').setExpression('\"nope\"')",
            "f = g.createNode('file', 'op_path'); f.parm('file').set('op:/obj/files/missing')"))
        data = scan()
        self.assertEqual(paths(data, "broken_refs"),
                         ["/obj/files/missing", "/obj/files/missing_seq"])
        self.assertIn("file not found", data["findings"]["broken_refs"]["items"][0]["detail"])

    def test_file_cache_only_counts_when_it_reads_from_disk(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'caches')",
            "w = g.createNode('filecache', 'writing')",
            "r = g.createNode('filecache', 'reading')",
            f"r.parm('file').set('{str(TMP).replace(chr(92), '/')}/never_written.$F4.bgeo.sc')",
            "r.parm('loadfromdisk').set(1)"))
        self.assertEqual(paths(scan(), "broken_refs"), ["/obj/caches/reading"])

    def test_object_merge_pointing_at_a_missing_node(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'refs')",
            "ok = g.createNode('null', 'there')",
            "bad = g.createNode('object_merge', 'bad_merge'); bad.parm('objpath1').set('/obj/ghost/geo')",
            "good = g.createNode('object_merge', 'good_merge'); good.parm('objpath1').set(ok.path())",
            "rel = g.createNode('object_merge', 'relative'); rel.parm('objpath1').set('../there')",
            "gone = g.createNode('object_merge', 'second'); gone.parm('numobj').set(2)",
            "gone.parm('objpath1').set(ok.path()); gone.parm('objpath2').set('/obj/also_ghost')",
            "imp = g.createNode('dopimport', 'imp'); imp.parm('doppath').set('/obj/no_dopnet')"))
        data = scan()
        self.assertEqual(paths(data, "broken_refs"), sorted(
            ["/obj/refs/bad_merge", "/obj/refs/second", "/obj/refs/imp"]))
        details = " ".join(i["detail"] for i in data["findings"]["broken_refs"]["items"])
        self.assertIn("objpath2", details)

    def test_heavy_settings(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'heavy')",
            "s = g.createNode('scatter', 'huge_scatter'); s.parm('npts').set(9000000)",
            "ok = g.createNode('scatter', 'small_scatter'); ok.parm('npts').set(1000)",
            "sub = g.createNode('subdivide', 'deep'); sub.parm('iterations').set(7)",
            "py = g.createNode('pyrosolver', 'tiny_pyro'); py.parm('divsize').set(0.001)",
            "py.parm('substeps').set(9)",
            "fl = g.createNode('flipsolver', 'many_substeps'); fl.parm('substeps').set(30)",
            "cp = g.createNode('copy', 'many_copies'); cp.parm('ncy').set(50000)",
            "dn = hou.node('/obj').createNode('dopnet', 'slow_dops'); dn.parm('substep').set(12)",
            "animated = g.createNode('scatter', 'animated_count'); animated.parm('npts').setExpression('$F * 100000')"))
        data = scan()
        heavy = {}
        for item in data["findings"]["heavy"]["items"]:
            heavy.setdefault(item["path"], []).append(item["detail"])
        self.assertIn("/obj/heavy/huge_scatter", heavy)
        self.assertIn("9,000,000", heavy["/obj/heavy/huge_scatter"][0])
        self.assertNotIn("/obj/heavy/small_scatter", heavy)
        self.assertNotIn("/obj/heavy/animated_count", heavy)  # expressions are never evaluated
        for name in ("deep", "tiny_pyro", "many_substeps", "many_copies"):
            self.assertIn(f"/obj/heavy/{name}", heavy)
        self.assertEqual(len(heavy["/obj/heavy/tiny_pyro"]), 2)  # size and substeps
        self.assertIn("/obj/slow_dops", heavy)

    def test_time_dependent_node_high_in_a_long_chain(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'timey')",
            "prev = g.createNode('box', 'src')",
            "first = g.createNode('xform', 'moves_every_frame'); first.parm('tx').setExpression('$F')",
            "first.setInput(0, prev); prev = first",
            "for i in range(6):",
            "    n = g.createNode('xform', 'below%d' % i); n.setInput(0, prev); prev = n",
            "prev.setDisplayFlag(True)",
            "last = g.createNode('xform', 'moves_at_the_end'); last.parm('tx').setExpression('$T')",
            "last.setInput(0, prev)",
            "tail = g.createNode('null', 'OUT'); tail.setInput(0, last); tail.setDisplayFlag(True)"))
        data = scan()
        self.assertEqual(paths(data, "time_dependent"), ["/obj/timey/moves_every_frame"])
        self.assertIn("recook", data["findings"]["time_dependent"]["items"][0]["detail"])

    def test_locked_nodes_and_scene_facts(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'facts')",
            "b = g.createNode('box', 'frozen'); b.setHardLocked(True)",
            "x = g.createNode('xform', 'free'); x.setInput(0, b); x.setDisplayFlag(True)",
            "hou.playbar.setFrameRange(5, 100)"))
        data = scan()
        self.assertEqual(paths(data, "locked"), ["/obj/facts/frozen"])
        facts = data["facts"]
        self.assertEqual(facts["locked"], 1)
        self.assertEqual(facts["frame_range"], [5.0, 100.0])
        self.assertEqual(facts["fps"], 24.0)
        self.assertEqual(facts["by_context"]["Sop"], 2)
        self.assertEqual(facts["by_context"]["Object"], 1)
        self.assertEqual(facts["nodes"], data["scanned"])

    def test_slow_nodes_are_only_ranked_when_houdini_recorded_times(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'timing')",
            "s = g.createNode('scatter'); s.setInput(0, g.createNode('grid'))",
            "s.parm('npts').set(1000000); s.cook(force=True)"))
        data = scan()
        timed = value("hou.node('/obj/timing/scatter1').lastCookTime()",
                      "hou.node('/obj/timing/scatter1').lastCookTime()")
        if timed > 0:
            self.assertIn("/obj/timing/scatter1", paths(data, "slow"))
        else:
            self.assertEqual(count(data, "slow"), 0)
            self.assertTrue(any("cook times are not recorded" in n for n in data["notes"]))

    def test_busy_nodes_by_cook_count(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'busy')",
            "b = g.createNode('box'); x = g.createNode('xform'); x.setInput(0, b)",
            "x.setDisplayFlag(True)",
            "for f in range(1, 121):",
            "    hou.setFrame(f)",
            "    x.parm('tx').setExpression('$F') if f == 1 else None",
            "    x.cook()"))
        data = scan()
        self.assertIn("/obj/busy/transform1", paths(data, "recooked"))

    # ------------------------------------------------------------ guarantees

    def test_scan_cooks_nothing_and_changes_nothing(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'mixed')",
            "b = g.createNode('box', 'src')",
            "w = g.createNode('attribwrangle', 'badvex'); w.setInput(0, b); w.parm('snippet').set('@P.y += ;')",
            "x = g.createNode('xform', 'moves'); x.parm('tx').setExpression('$F'); x.setInput(0, b)",
            "s = g.createNode('scatter', 'huge'); s.parm('npts').set(9000000); s.setInput(0, x)",
            "v = g.createNode('vellumsolver', 'sim'); o = g.createNode('null', 'OUT'); o.setInput(0, v)",
            "g.createNode('file', 'gone').parm('file').set('$HIP/gone.bgeo')",
            "g.createNode('object_merge', 'ref').parm('objpath1').set('/obj/ghost')",
            "g.createNode('grid', 'dead')",
            "d = hou.node('/obj').createNode('dopnet', 'dops')",
            "frozen = g.createNode('box', 'frozen'); frozen.setHardLocked(True)",
            "x.setDisplayFlag(True); x.setSelected(True)",
            "hou.setFrame(7)",
            # one node cooked before the scan, the rest never cooked
            "try:",
            "    w.cook(force=True)",
            "except hou.Error:",
            "    pass",
            "g.setSelected(True)"))
        saved_first = value(lines(
            "from houdini_copilot import guard",
            f"_p = r'{TMP}/clean.hip'",
            "with guard.trusted():",
            "    hou.hipFile.save(_p)"), "hou.hipFile.hasUnsavedChanges()")
        marked_clean = saved_first is False
        # saving drops the stored errors, so cook the bad wrangle again afterwards
        value(lines("try:",
                    "    hou.node('/obj/mixed/badvex').cook(force=True)",
                    "except hou.Error:",
                    "    pass"))
        raw = value(SNAPSHOT + "\n" + lines(
            "from houdini_copilot import health",
            "import time",
            "_before = _snapshot()",
            "_t = time.monotonic()",
            "_data = health.scan()",
            "_secs = time.monotonic() - _t",
            "_after = _snapshot()",
            "_diff = [k for k in _before['nodes'] if _before['nodes'][k] != _after['nodes'].get(k)]",
            "_diff += [k for k in _before if k != 'nodes' and _before[k] != _after[k]]",
            "_out = {'scan': _data, 'diff': _diff, 'secs': _secs,",
            "        'cooks_before': sum(v[0] for v in _before['nodes'].values()),",
            "        'cooks_after': sum(v[0] for v in _after['nodes'].values()),",
            "        'unsaved_before': _before['unsaved'], 'unsaved_after': _after['unsaved'],",
            "        'nodes': len(_before['nodes'])}"), "json.dumps(_out)")
        out = json.loads(raw)
        data = out["scan"]
        self.assertEqual(out["diff"], [], "the scan changed the scene")
        self.assertEqual(out["cooks_before"], out["cooks_after"])
        self.assertGreater(out["nodes"], 8)
        # the scan found things, so the comparison was not made against an empty scan
        self.assertGreaterEqual(count(data, "errors"), 1)
        self.assertGreaterEqual(count(data, "heavy"), 1)
        self.assertGreaterEqual(count(data, "broken_refs"), 2)
        self.assertGreaterEqual(count(data, "uncached_sims"), 1)
        self.assertGreaterEqual(count(data, "dead"), 1)
        self.assertGreaterEqual(count(data, "locked"), 1)
        self.assertLess(out["secs"], 20)
        # Headless Houdini never reports a clean scene, even right after a save, so the
        # unsaved-changes flag cannot prove anything on its own here. It is compared anyway
        # (as part of the snapshot) and, if a clean state is reachable, it must stay clean.
        self.assertEqual(out["unsaved_before"], out["unsaved_after"])
        if marked_clean:
            self.assertFalse(out["unsaved_after"])

    def test_scan_stops_at_max_nodes_and_says_so(self):
        value(lines("g = hou.node('/obj').createNode('geo', 'many')",
                    "for i in range(80):",
                    "    g.createNode('null', 'n%d' % i)"))
        data = scan(max_nodes=25)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["scanned"], 25)
        self.assertTrue(any("scan stopped" in n for n in data["notes"]))
        from houdini_copilot import health
        self.assertIn("scan cut short", health.report(data).splitlines()[0])
        self.assertFalse(scan()["truncated"])

    def test_a_big_scene_is_scanned_quickly(self):
        value(lines("g = hou.node('/obj').createNode('geo', 'big')",
                    "prev = g.createNode('grid')",
                    "for i in range(2500):",
                    "    n = g.createNode('xform', 'x%d' % i)",
                    "    n.setInput(0, prev)",
                    "    prev = n",
                    "prev.setDisplayFlag(True)"))
        started = time.monotonic()
        data = scan()
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(data["scanned"], 2502)  # 2500 + the grid + the geo object + defaults
        self.assertFalse(data["truncated"])
        self.assertLess(elapsed, 10, f"took {elapsed:.1f}s")

    def test_bad_arguments_never_raise(self):
        for bad in ("0", "-5", "'x'", "None"):
            raw = value(lines("import json", "from houdini_copilot import health",
                              f"_r = health.scan({bad})"), "json.dumps(sorted(_r))")
            self.assertIn("findings", json.loads(raw))

    def test_report_and_headline_from_a_real_scan(self):
        value(lines(
            "g = hou.node('/obj').createNode('geo', 'show')",
            "b = g.createNode('box', 'src')",
            "w = g.createNode('attribwrangle', 'badvex'); w.setInput(0, b); w.parm('snippet').set('@P.y += ;')",
            "w.setDisplayFlag(True)",
            "try:",
            "    w.cook(force=True)",
            "except hou.Error:",
            "    pass",
            "g.createNode('vellumsolver', 'raw_sim')",
            "g.createNode('file', 'missing').parm('file').set('$HIP/nowhere.bgeo')",
            "g.createNode('scatter', 'huge').parm('npts').set(20000000)"))
        raw = value(lines("import json", "from houdini_copilot import health",
                          "_d = health.scan()",
                          "_out = {'headline': health.headline(_d), 'report': health.report(_d),",
                          "        'short': health.report(_d, limit=300)}"), "json.dumps(_out)")
        out = json.loads(raw)
        print("\n--- sample headline ---\n" + out["headline"] + "\n--- sample report ---\n" + out["report"],
              file=sys.stderr)
        self.assertIn("error", out["headline"])
        self.assertTrue(out["report"].startswith("Scene health:"))
        self.assertIn("/obj/show/badvex", out["report"])
        self.assertIn("Simulations not cached", out["report"])
        self.assertLessEqual(len(out["short"]), 300)


if __name__ == "__main__":
    unittest.main()
