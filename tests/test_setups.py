"""The ready-made film setups (houdini_copilot_bridge.setups).

The registry and the tool are checked everywhere. Building them needs
hython:
    hython -m unittest tests.test_setups
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import policy  # noqa: E402

try:
    import hou
except ImportError:
    hou = None


class VexEdges(unittest.TestCase):
    def test_no_setup_runs_smooth_backwards(self):
        """VEX smooth() with its edges swapped is a step, not a falling ramp."""
        import re
        folder = ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge" / "setups"
        for path in folder.glob("*.py"):
            for low, high in re.findall(r"smooth\((-?[\d.]+), (-?[\d.]+),",
                                        path.read_text(encoding="utf-8")):
                self.assertLess(float(low), float(high), path.name)


class Delivery(unittest.TestCase):
    """The video command, checked without Houdini."""

    def setUp(self):
        from houdini_copilot_bridge.setups import film
        self.film = film
        self.folder = tempfile.mkdtemp()
        for frame in (1, 2, 3, 7, 8):
            Path(self.folder, "a.%04d.exr" % frame).write_bytes(b"x")

    def test_shot_order_presets_and_sound_limit(self):
        shots = self.film.check_shots(
            [{"frames": self.folder + "/a.$F4.exr", "from": 1, "to": 3},
             {"frames": self.folder + "/a.####.exr", "from": 7, "to": 8}])
        argv = self.film.command("ffmpeg", shots, "out.mp4", "linkedin_1080p", "s.wav")
        text = " ".join(argv)
        self.assertLess(text.index("-start_number 1"), text.index("-start_number 7"))
        self.assertIn("concat=n=2", text)
        self.assertIn("scale=1920:1080", text)
        self.assertIn("alimiter", text)
        self.assertEqual(argv[argv.index("-maxrate") + 1], "26M")
        self.assertEqual(argv.count("-apply_trc"), 2)

        cued = " ".join(self.film.command(
            "ffmpeg", shots, "out.mp4", "youtube_4k", "music.wav",
            cues=[{"file": "hit.wav", "frame": 49, "gain": -6}]))
        self.assertIn("adelay=2000:all=1,volume=-6dB", cued)
        self.assertIn("amix=inputs=2:normalize=0", cued)

    def test_missing_frames_are_named_before_anything_runs(self):
        with self.assertRaisesRegex(ValueError, "shot 1: 3 frames"):
            self.film.check_shots([{"frames": self.folder + "/a.$F4.exr",
                                    "from": 4, "to": 7}])

    def test_a_shot_without_a_range_is_every_frame_on_disk(self):
        for frame in range(1005, 1009):
            Path(self.folder, "b.%04d.png" % frame).write_bytes(b"x")
        shot = self.film.check_shots([{"frames": self.folder + "/b.####.png"}])[0]
        self.assertEqual((shot["from"], shot["to"]), (1005, 1008))


class Listed(unittest.TestCase):
    def test_the_tool_costs_nothing_until_asked_for(self):
        self.assertIn("setup_effect", policy.HIDDEN)
        self.assertNotIn("setup_effect", policy.READ_ONLY)

    def test_the_tool_names_every_effect(self):
        tool = (ROOT / "tools" / "mcp" / "houdini_copilot_mcp" / "tools" /
                "setups.py").read_text(encoding="utf-8")
        from houdini_copilot_bridge import setups
        for name in setups.EFFECTS:
            self.assertIn(name, tool)


@unittest.skipUnless(hou, "needs hython")
class Built(unittest.TestCase):
    def setUp(self):
        hou.hipFile.clear(suppress_save_prompt=True)
        from houdini_copilot_bridge import setups
        from houdini_copilot_bridge.setups import common
        self.setups, self.common = setups, common

    def clean(self, path):
        """Cook the shown node and return its geometry; no node may have errors."""
        node = hou.node(path)
        geometry = node.displayNode().geometry()
        for child in node.allSubChildren():
            self.assertEqual(child.errors(), (), child.path())
        return geometry

    def test_no_option_sounds_like_starting_a_render(self):
        # "render" was switched off by the model, and lights and camera with it.
        for name in self.setups.EFFECTS:
            self.assertNotIn("render", self.setups.options_of(name), name)
        self.assertIn("starts no render", self.setups.OPTION_NOTES["stage"])

    def test_the_finishing_gate_knows_every_setup_with_a_stage(self):
        from houdini_copilot import turn_gate
        self.assertEqual(turn_gate.PICTURED, {
            name for name in self.setups.EFFECTS if "stage" in self.setups.options_of(name)}
            | {"shockwave_haze", "finish"})

    def test_every_film_setup_renders_with_its_own_materials(self):
        from pxr import UsdShade

        small = {"metal_title": {"text": "AB"}, "block_flip": {"columns": 8, "rows": 4},
                 "dust_transition": {"grains": 2000}, "glass_burst": {"pieces": 12},
                 "silk_drape": {"resolution": 30}, "water_floor": {"particle_sep": 0.05},
                 "fire_quench": {"voxel": 0.08}, "light_trails": {"lines": 50}}
        for effect, options in small.items():
            with self.subTest(effect=effect):
                hou.hipFile.clear(suppress_save_prompt=True)
                made = self.setups.build(effect, options)
                stage = hou.node(made["stage_nodes"][-1]).stage()
                materials = [p for p in stage.Traverse() if p.GetTypeName() == "Material"]
                self.assertTrue(materials)
                for prim in materials:
                    self.assertTrue(prim.GetChildren(), str(prim.GetPath()))
                # A volume without its pyro shader renders as smoke with no flame.
                for prim in stage.Traverse():
                    if prim.GetTypeName() == "Volume":
                        bound = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
                        self.assertTrue(bound, str(prim.GetPath()))
                for path in made.get("render_nodes", [made.get("render_node")]):
                    node = hou.node(path)
                    self.assertEqual(node.errors(), (), path)
                    camera = node.evalParm("camera")
                    self.assertTrue(node.stage().GetPrimAtPath(camera), camera)
                self.assertIn("start_job", made["see_it"])

    def test_an_unknown_option_is_named(self):
        with self.assertRaisesRegex(ValueError, "no option colour"):
            self.setups.build("metal_title", {"colour": "red"})
        self.assertEqual(hou.node("/obj").children(), ())

    def test_metal_title_letters_are_closed_solids(self):
        from collections import Counter

        made = self.setups.build("metal_title", {"text": "AURA", "stage": False})
        geometry = hou.node(made["geo_path"]).node("OUT").geometry()
        edges = Counter()
        for prim in geometry.prims():
            ids = [v.point().number() for v in prim.vertices()]
            for a, b in zip(ids, ids[1:] + ids[:1]):
                edges[(min(a, b), max(a, b))] += 1
        self.assertEqual(set(edges.values()), {2})

    def test_metal_title(self):
        made = self.setups.build("metal_title", {"text": "AOB", "width": 2.0})
        geo = self.clean(made["geo_path"])
        self.assertAlmostEqual(geo.boundingBox().sizevec()[0], 2.0, delta=0.02)
        face = geo.findPrimGroup("face")
        self.assertIsNotNone(face)
        normals = geo.findVertexAttrib("N")
        for prim in face.prims():
            for vertex in prim.vertices():
                self.assertAlmostEqual(vertex.attribValue(normals)[2], 1.0, places=4)
        self.assertGreater(len(geo.findPrimGroup("edge").prims()), 0)
        self.assertEqual(hou.node(made["render_node"]).stage().GetPrimAtPath(
            "/cameras/metal_title_cam").IsValid(), True)

    def frame_colours(self, made, frame):
        """Which faces of the transition are picture A or B at *frame*."""
        hou.setFrame(frame)
        return self.clean(made["geo_path"])

    def test_block_flip_starts_flat_on_a_and_ends_flat_on_b(self):
        made = self.setups.build("block_flip", {"columns": 8, "rows": 4, "stage": False})
        first, last = made["frames"]
        for frame, facing in ((first, "front"), (last, "back")):
            geo = self.frame_colours(made, frame)
            box = geo.boundingBox()
            self.assertAlmostEqual(box.sizevec()[0], 3.2, places=3)
            self.assertAlmostEqual(box.maxvec()[2], 0.0, places=4)
            face = geo.findPrimGroup(facing).prims()[0]
            self.assertAlmostEqual(face.points()[0].position()[2], 0.0, places=4)
        middle = self.frame_colours(made, (first + last) // 2)
        self.assertGreater(middle.boundingBox().maxvec()[2], 0.05)
        # The bevels glow, not the walls, which would be bars of flat colour.
        glow = {name: max(p.attribValue("edge_glow") for p in middle.findPrimGroup(name).prims())
                for name in ("rim", "side")}
        self.assertGreater(glow["rim"], glow["side"] * 10)

    def test_dust_goes_from_card_a_to_card_b(self):
        made = self.setups.build("dust_transition", {"grains": 2000, "frames": 24,
                                                     "stage": False})
        first, last = made["frames"]
        geo = hou.node(made["geo_path"])
        counts = {}
        for frame in (first, (first + last) // 2, last):
            hou.setFrame(frame)
            counts[frame] = [len(geo.node(n).geometry().iterPrims()) for n in
                             ("OUT_card_a", "OUT_card_b")] + [
                len(geo.node("OUT").geometry().iterPoints())]
        cells = 135 * 240
        self.assertEqual(counts[first], [cells, 0, 0])
        self.assertEqual(counts[last], [0, cells, 0])
        self.assertGreater(counts[(first + last) // 2][2], 100)

        # No empty gap between the pictures: every tenth of the width has something.
        for share in (0.25, 0.5, 0.75):
            hou.setFrame(round(first + (last - first) * share))
            seen = {int((point.position()[0] / 3.2 + 0.5) * 10) for name in
                    ("OUT_card_a", "OUT_card_b", "OUT")
                    for point in geo.node(name).geometry().iterPoints()}
            self.assertLessEqual(set(range(10)), seen, share)

    def test_glass_breaks_and_comes_back(self):
        made = self.setups.build("glass_burst", {
            "pieces": 40, "burst": 3, "return_start": 14, "return_frames": 8,
            "stage": False})
        geo = hou.node(made["geo_path"])
        shell = geo.node("thin_shell").geometry()
        centre = shell.boundingBox().center()
        for prim in shell.prims()[:: max(len(shell.prims()) // 50, 1)]:
            away = prim.positionAtInterior(0.5, 0.5) - centre
            inner = (prim.points()[0].position() - centre).length() < 0.506
            self.assertEqual(prim.normal().dot(away) < 0, inner)

        # Each piece has its own push: with one for all, the ball just dropped.
        pushed = geo.node("burst_velocity").geometry().pointFloatAttribValues("v")
        ways = {tuple(round(v, 3) for v in pushed[i:i + 3]) for i in range(0, len(pushed), 3)}
        self.assertGreater(len(ways), 30)

        def spread(frame):
            hou.setFrame(frame)
            box = self.clean(made["geo_path"]).boundingBox()
            self.assertGreater(box.minvec()[1], -0.05, "shards fell through the floor")
            return max(box.sizevec())

        whole = spread(1)
        self.assertGreater(spread(14), whole * 1.3)
        self.assertAlmostEqual(spread(23), whole, places=3)

    def test_silk_stays_on_the_object(self):
        made = self.setups.build("silk_drape", {"resolution": 40, "stage": False})
        geo = hou.node(made["geo_path"])
        for frame in range(1, 31):
            hou.setFrame(frame)
            cloth = self.clean(made["geo_path"])
        points = cloth.points()
        centre = hou.Vector3(0, 0.45, 0)
        inside = sum(1 for p in points if (p.position() - centre).length() < 0.448)
        self.assertEqual(inside, 0, "cloth inside the object")
        self.assertGreater(cloth.boundingBox().maxvec()[1], 0.85, "it slid off")

    def test_fire_goes_out_under_the_water_and_smokes(self):
        made = self.setups.build("fire_quench", {"voxel": 0.04, "arrive": 4,
                                                 "crossing": 6, "stage": False})
        geo = hou.node(made["geo_path"])

        def fields(frame):
            hou.setFrame(frame)
            solver = geo.node("solver").geometry()
            return {p.attribValue("name"): p.volumeMax() for p in solver.prims()
                    if p.attribValue("name") in ("flame", "density")}

        for frame in range(1, 4):
            before = fields(frame)
        self.assertGreater(before["flame"], 0.5)
        # Density under every flame: Karma cuts off flame that has none.
        out = {p.attribValue("name"): p for p in geo.node("OUT").geometry().prims()}
        bare = [f for f, d in zip(out["flame"].allVoxels(), out["density"].allVoxels())
                if f > 0.1 and d <= 0]
        self.assertEqual(len(bare), 0)
        for frame in range(4, 25):
            after = fields(frame)
        fuel = geo.node("goes_out").geometry()
        self.assertEqual(sum(p.attribValue("out") for p in fuel.points()),
                         len(fuel.points()))
        self.assertLess(after["flame"], 0.05)
        self.assertGreater(after["density"], 0.05)

    def test_the_splash_stays_on_the_floor(self):
        made = self.setups.build("water_floor", {"particle_sep": 0.03, "stage": False})
        geo = hou.node(made["geo_path"])
        for frame in range(1, 11):
            hou.setFrame(frame)
            surface = geo.node("OUT").geometry()
        for child in geo.allSubChildren():
            self.assertEqual(child.errors(), (), child.path())
        box = surface.boundingBox()
        self.assertGreater(box.sizevec()[0], 0.6, "it did not splash")
        self.assertGreater(box.minvec()[1], -0.2, "it fell through the floor")

    def layer(self, node):
        node.cook(force=True)
        layer = node.layer()
        data = layer.allBufferElements()
        return (layer.channelCount(), layer.bufferResolution(),
                struct.unpack("%df" % (len(data) // 4), data))

    def test_finish_at_zero_changes_nothing_and_shots_change_their_frames(self):
        nothing = {"glow": 0.0, "halation": 0.0, "aberration": 0.0, "vignette": 0.0,
                   "grain": 0.0}
        made = self.setups.build("finish", nothing)
        net = hou.node(made["geo_path"])
        plate = self.layer(net.node("plate"))[2]
        self.assertEqual(self.layer(net.node("OUT"))[2], plate)
        controls = hou.node(made["controls"])
        controls.parm("exposure").set(1.0)
        brighter = self.layer(net.node("OUT"))[2]
        self.assertAlmostEqual(sum(brighter) / sum(plate), 2.0, delta=0.02)
        controls.parm("exposure").set(0.0)
        controls.parm("shots").set('[{"from": 5, "to": 9, "exposure": -1.0}]')

        def mean(frame):
            hou.setFrame(frame)
            channels, _, values = self.layer(net.node("OUT"))
            return sum(values[0::channels]) / len(values[0::channels])

        outside = mean(2)
        self.assertAlmostEqual(mean(6) / outside, 0.5, delta=0.02)
        self.assertAlmostEqual(mean(12), outside, delta=1e-4)

    def test_a_plate_takes_any_frame_mark_and_starts_anywhere(self):
        from houdini_copilot_bridge.setups.transitions import _write_png
        folder = tempfile.mkdtemp().replace("\\", "/")
        for frame in range(1001, 1004):
            _write_png(f"{folder}/p.{frame}.png", 4, 4, [[90] * 12] * 4)
        for mark in ("####", "%04d", "$F4"):
            made = self.setups.build("finish", {"plate": f"{folder}/p.{mark}.png"})
            self.assertEqual(made["frames"], [1001, 1003])
            hou.setFrame(1002)
            self.assertEqual(self.layer(hou.node(made["output"]))[1], (4, 4))
            self.assertIn(made["render_node"], made["see_it"])

    def test_shock_ring_grows_from_the_blast_frame(self):
        made = self.setups.build("shockwave_haze", {"start": 10, "haze": 0.0})
        net = hou.node(made["geo_path"])
        field = hou.node(made["controls"])

        def ring(frame):
            hou.setFrame(frame)
            channels, (width, height), values = self.layer(field)
            row = height // 2
            moved = [x for x in range(width)
                     if abs(values[(row * width + x) * channels]) > 5e-4]
            return (max(moved) - min(moved)) / width if moved else 0.0

        self.assertEqual(ring(9), 0.0)
        early, late = ring(13), ring(18)
        self.assertGreater(early, 0.05)
        self.assertGreater(late, early)
        self.assertEqual(self.layer(net.node("OUT"))[1],
                         self.layer(net.node("plate"))[1])

    def test_trails_flow_round_the_body_and_fade(self):
        made = self.setups.build("light_trails", {"lines": 200, "stage": False})
        geo = hou.node(made["geo_path"])
        hou.setFrame(12)
        first = geo.node("OUT").geometry()
        self.assertGreater(len(first.prims()), 50)
        self.assertGreater(first.boundingBox().sizevec()[0], 2.0)
        body = geo.node("body_normals").geometry().boundingBox()
        centre = body.center()
        half = body.sizevec() * 0.5
        deep = [p for p in geo.node("streamlines").geometry().points()
                if sum(((p.position()[i] - centre[i]) / (half[i] * 0.5)) ** 2
                       for i in range(3)) < 1.0]
        self.assertEqual(deep, [], "a line goes through the body")
        widths = first.pointFloatAttribValues("width")
        self.assertLess(min(widths), max(widths) * 0.6)
        lit = sum(first.pointFloatAttribValues("u"))
        hou.setFrame(20)
        later = geo.node("OUT").geometry()
        self.assertNotAlmostEqual(sum(later.pointFloatAttribValues("u")), lit, delta=1.0)

    def test_steadying_calms_still_grain_and_keeps_what_moves(self):
        import random
        import subprocess

        import OpenImageIO as oiio

        from houdini_copilot_bridge.setups.transitions import _write_png

        folder = tempfile.mkdtemp().replace("\\", "/")
        rng = random.Random(1)
        for frame in range(1, 7):
            rows = []
            for y in range(40):
                row = []
                for x in range(80):
                    value = 100 + rng.randint(-6, 6)
                    if 4 * frame <= x < 4 * frame + 12 and 10 <= y < 30:
                        value = 230     # a moving block
                    row.extend((value, value, value))
                rows.append(row)
            _write_png(folder + "/n.%04d.png" % frame, 80, 40, rows)
        made = self.setups.build("steady", {"plate": folder + "/n.$F4.png", "first": 1,
                                            "last": 6, "threshold": 0.15, "run_job": False})
        done = subprocess.run(made["command"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(made["report"]) as handle:
            report = json.load(handle)
        self.assertLess(report["flicker_after"], report["flicker_before"] * 0.7)

        def pixel(path, x, y):
            source = oiio.ImageInput.open(path)
            values = source.read_image("float")
            source.close()
            return float(values[y][x][0])

        steadied = folder + "/steady/n.0003.png"
        self.assertAlmostEqual(pixel(steadied, 18, 20), 230 / 255, delta=0.01)
        self.assertAlmostEqual(pixel(steadied, 40, 5), 100 / 255, delta=0.03)

    def test_the_shot_list_warns_and_keeps_its_locks(self):
        folder = tempfile.mkdtemp().replace("\\", "/")
        hou.hipFile.save(folder + "/s.hip")
        floor = hou.node("/obj").createNode("geo", "floor")
        floor.setDisplayFlag(True)
        made = self.setups.build("shot_list", {"shots": [
            {"name": "a", "from": 1, "to": 10, "approved": True,
             "files": ["out.$F4.bgeo.sc"], "set": ["/obj/floor", "/obj/wall"]},
            {"name": "b", "from": 15, "to": 20}]})
        self.assertIn("gap: frames 11-14 belong to no shot", made["notes"])
        self.assertIn("a: set pieces missing or hidden: /obj/wall", made["notes"])
        with self.assertRaisesRegex(ValueError, "would unlock"):
            self.setups.build("shot_list", {"shots": []})
        from houdini_copilot_bridge.handlers import job_handlers
        with self.assertRaisesRegex(ValueError, "approved"):
            job_handlers._start(command=["hython", "-c", "pass"],
                                outputs=["out.0003.bgeo.sc"])
        self.setups.build("shot_list", {"shots": [], "unlock": ["a"]})

    def test_a_measured_light_has_the_lamps_colour_and_side(self):
        shot = self.common.Shot("room")
        shot.camera((0, 1, 6))
        shot.area_light("warm", (-3, 1, 0), (0, 1, 0), 1.0, 1.0, 5.0, (1.0, 0.6, 0.3))
        shot.finish()
        before = len(hou.node("/stage").children())
        got = self.setups.build("measure_light", {"position": (0, 1, 0), "samples": 16})
        self.assertAlmostEqual(got["colour"][1], 0.6, delta=0.02)
        self.assertEqual(got["brightest_side"], "left")
        self.assertEqual(len(hou.node("/stage").children()), before)
        with self.assertRaisesRegex(hou.OperationFailed, "Nothing lights"):
            self.setups.build("measure_light", {"position": (0, 1, 0), "samples": 4,
                                                "hide": "/lights/*"})

    def test_the_encoded_film_has_the_shots_length_and_size(self):
        import subprocess
        import wave

        from houdini_copilot_bridge.setups.transitions import _write_png

        folder = tempfile.mkdtemp().replace("\\", "/")
        for frame in range(1, 13):
            row = [(frame * 20) % 256, 60, 90] * 64
            _write_png(folder + "/s.%04d.png" % frame, 64, 36, [row] * 36)
        with wave.open(folder + "/tone.wav", "wb") as sound:
            sound.setnchannels(1)
            sound.setsampwidth(2)
            sound.setframerate(48000)
            sound.writeframes(b"\xff\x7f\x01\x80" * 24000)
        made = self.setups.build("assemble", {
            "shots": [{"frames": folder + "/s.$F4.png", "from": 1, "to": 6},
                      {"frames": folder + "/s.$F4.png", "from": 7, "to": 12}],
            "audio": folder + "/tone.wav", "preset": "linkedin_1080p",
            "cues": [{"file": folder + "/tone.wav", "frame": 7, "gain": -3}],
            "output": folder + "/film.mp4", "encoder": "libopenh264", "run": False})
        self.assertEqual(made["seconds"], 0.5)
        done = subprocess.run(made["command"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        probe = subprocess.run(
            [made["command"][0], "-hide_banner", "-i", folder + "/film.mp4",
             "-vn", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60).stderr
        self.assertIn("1920x1080", probe)
        self.assertIn("tv, bt709", probe)
        self.assertIn("Duration: 00:00:00.5", probe)
        self.assertIn("max_volume", probe, probe)
        peak = float(probe.split("max_volume:")[1].split("dB")[0])
        self.assertLessEqual(peak, -0.9)


if __name__ == "__main__":
    unittest.main()
