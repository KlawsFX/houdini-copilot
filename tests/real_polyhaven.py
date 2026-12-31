"""Poly Haven import against a real, windowless Houdini: a 1k HDRI becomes a
Karma dome light that points at the downloaded file, a 1k texture becomes a
MaterialX material whose colour maps are sRGB and data maps raw, with its
normal map, displacement and AO wired, and a model becomes a reference at its
real height in metres, standing on the ground. Downloads the small 1k files
from the public Poly Haven API into a temporary folder. Needs hython and a
network.

    .venv/Scripts/python.exe tests/real_polyhaven.py
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _relaunch() -> None:
    """Run this file under hython when started with plain Python."""
    try:
        import hou  # noqa: F401
        return
    except ImportError:
        pass
    found = sorted(glob.glob(r"C:\Program Files\Side Effects Software\Houdini *\bin\hython.exe"))
    hython = (os.path.join(os.environ["HFS"], "bin", "hython.exe") if os.environ.get("HFS")
              else (found[-1] if found else None))
    if hython is None:
        sys.exit("hython not found; set HFS")
    env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
    sys.exit(subprocess.call([hython, str(Path(__file__).resolve())] + sys.argv[1:], env=env))


if __name__ == "__main__":
    _relaunch()

import hou  # noqa: E402

CACHE = tempfile.mkdtemp(prefix="polyhaven_real_")
os.environ["HOUDINI_COPILOT_HOME"] = CACHE
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot_bridge import dispatcher  # noqa: E402
from houdini_copilot_bridge.handlers import polyhaven_handlers  # noqa: E402,F401


def run(command: str, **params):
    return dispatcher._handler_registry[command](**params)


def kind(node) -> str:
    """The type name without its version: domelight::3.0 is domelight."""
    return node.type().nameComponents()[2]


def fresh() -> None:
    hou.hipFile.clear(suppress_save_prompt=True)


class Search(unittest.TestCase):
    def test_a_search_names_assets_with_thumbnails(self):
        data = run("polyhaven.search", kind="textures", query="rock", limit=5)
        self.assertGreaterEqual(len(data["results"]), 1)
        first = data["results"][0]
        self.assertTrue(first["thumbnail"].startswith("https://cdn.polyhaven.com/"))
        self.assertIn("rock", " ".join([first["id"], first["name"]] + first["tags"]).lower())

    def test_a_model_search_gives_a_size_in_metres(self):
        data = run("polyhaven.search", kind="models", query="armchair", categories="furniture")
        chair = next(r for r in data["results"] if r["id"] == "ArmChair_01")
        self.assertTrue(0.5 < chair["size_m"][2] < 1.5)


class Hdri(unittest.TestCase):
    def test_an_hdri_is_a_dome_light_with_its_file(self):
        fresh()
        made = run("polyhaven.import_asset", asset_id="abandoned_parking", resolution="1k")
        node = hou.node(made["build"]["node"])
        self.assertEqual(kind(node), "domelight")
        file = node.parm("xn__inputstexturefile_r3ah").eval()
        self.assertTrue(file.endswith("abandoned_parking_1k.hdr"))
        self.assertTrue(os.path.isfile(file))
        self.assertTrue(file.replace("\\", "/").startswith(CACHE.replace("\\", "/")))
        node.cook(force=True)
        self.assertFalse(node.errors())
        from pxr import UsdLux
        prim = node.stage().GetPrimAtPath(made["build"]["prim"])
        self.assertTrue(prim.GetTypeName().startswith("DomeLight"), prim.GetTypeName())
        self.assertTrue(prim.GetAttribute("inputs:texture:file").Get().path.endswith(".hdr"))

    def test_an_hdri_in_obj_is_an_environment_light(self):
        fresh()
        made = run("polyhaven.import_asset", asset_id="abandoned_parking", resolution="1k",
                   target_path="/obj")
        node = hou.node(made["build"]["node"])
        self.assertEqual(kind(node), "envlight")
        self.assertTrue(node.parm("env_map").eval().endswith("abandoned_parking_1k.hdr"))


class Texture(unittest.TestCase):
    def test_a_texture_is_a_material_with_the_right_colour_spaces(self):
        fresh()
        stage = hou.node("/stage")
        ground = stage.createNode("cube", "ground")
        ground.parm("primpath").set("/world/ground")
        made = run("polyhaven.import_asset", asset_id="rocky_terrain_02", resolution="1k",
                   assign_to="/world/ground")
        build = made["build"]
        self.assertEqual(build["material"], "/materials/rocky_terrain_02")
        lib = hou.node(build["library_node"])
        self.assertEqual(kind(lib), "materiallibrary")
        spaces = {n.name(): (n.parm("signature").eval(), n.parm("filecolorspace").eval())
                  for n in lib.children() if kind(n) == "mtlximage"}
        self.assertEqual(spaces["diffuse"], ("color3", "srgb_texture"))
        for name in ("ao", "roughness", "height"):
            self.assertEqual(spaces[name], ("default", "Raw"), name)
        self.assertEqual(spaces["normal"], ("vector3", "Raw"))
        surface = lib.node("surface")
        self.assertEqual(kind(surface.input(surface.inputIndex("normal"))), "mtlxnormalmap")
        self.assertEqual(kind(lib.node("displace")), "mtlxdisplacement")
        last = hou.node(build["node"])
        last.cook(force=True)
        self.assertFalse(last.errors(), last.errors())
        from pxr import UsdShade
        stage_ = last.stage()
        material = UsdShade.Material(stage_.GetPrimAtPath(build["material"]))
        self.assertTrue(material.GetSurfaceOutput("mtlx").HasConnectedSource())
        self.assertTrue(material.GetDisplacementOutput("mtlx").HasConnectedSource())
        bound = UsdShade.MaterialBindingAPI(stage_.GetPrimAtPath("/world/ground")).ComputeBoundMaterial()[0]
        self.assertEqual(str(bound.GetPath()), build["material"])
        shader = UsdShade.Shader(stage_.GetPrimAtPath(build["material"] + "/diffuse"))
        self.assertEqual(shader.GetInput("file").GetAttr().GetColorSpace(), "srgb_texture")
        shader = UsdShade.Shader(stage_.GetPrimAtPath(build["material"] + "/roughness"))
        self.assertEqual(shader.GetInput("file").GetAttr().GetColorSpace(), "Raw")
        for name in build["maps_downloaded"]:
            self.assertIn(name, ("Diffuse", "Rough", "AO", "arm", "nor_gl", "Displacement"))
        self.assertGreater(build["tile_size_m"][0], 1.0)


class Model(unittest.TestCase):
    def test_a_model_stands_upright_in_metres(self):
        fresh()
        made = run("polyhaven.import_asset", asset_id="ArmChair_01", resolution="1k")
        build = made["build"]
        self.assertEqual(build["format"], "usd")
        self.assertEqual(kind(hou.node(build["reference_node"])), "reference")
        self.assertAlmostEqual(build["size_m"][1], 1.065, delta=0.02)    # height
        self.assertLess(build["size_m"][0], 1.0)
        self.assertAlmostEqual(build["bottom_y_m"], 0.0, delta=0.01)    # on the ground
        node = hou.node(build["node"])
        node.cook(force=True)
        self.assertFalse(node.errors())

    def test_a_second_import_reuses_the_cache(self):
        fresh()
        run("polyhaven.import_asset", asset_id="abandoned_parking", resolution="1k")
        from houdini_copilot_bridge import polyhaven
        calls = []
        real = polyhaven._open
        polyhaven._open = lambda url: (calls.append(url), real(url))[1]
        try:
            run("polyhaven.import_asset", asset_id="abandoned_parking", resolution="1k")
        finally:
            polyhaven._open = real
        self.assertEqual([u for u in calls if "dl.polyhaven.org" in u], [])


class Refusals(unittest.TestCase):
    def test_a_wrong_kind_and_a_bad_id_are_clear_errors(self):
        fresh()
        with self.assertRaises(hou.OperationFailed) as ctx:
            run("polyhaven.import_asset", asset_id="abandoned_parking", kind="textures")
        self.assertIn("hdri", str(ctx.exception))
        with self.assertRaises(hou.OperationFailed):
            run("polyhaven.import_asset", asset_id="../../etc")
        with self.assertRaises(hou.OperationFailed):
            run("polyhaven.import_asset", asset_id="abandoned_parking", target_path="/nowhere")


if __name__ == "__main__":
    unittest.main(verbosity=2)
