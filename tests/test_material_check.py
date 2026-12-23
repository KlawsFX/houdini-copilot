"""material_check says what stands out in a material, held against measured
figures. No Houdini: it reads what the handler found on the stage.

    .venv/Scripts/python.exe -m unittest tests.test_material_check -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import playbooks  # noqa: E402
from houdini_copilot_bridge import material_check  # noqa: E402
from houdini_copilot_bridge.material_check import notes  # noqa: E402


def material(defaults=(), varies=False, **values):
    base = {"base_color": [0.5, 0.4, 0.3], "metalness": 0.0, "roughness": 0.5, "ior": 1.5,
            "transmission": 0.0}
    base.update(values)
    return {"values": base, "defaults": list(defaults), "varies": varies, "textures": []}


class Values(unittest.TestCase):
    def test_a_material_set_up_with_measured_values_draws_no_note(self):
        self.assertEqual(notes(material(varies=True)), [])
        self.assertEqual(notes(material(base_color="driven", roughness="driven")), [])
        # Copper, as measured.
        self.assertEqual(notes(material(base_color=[0.932, 0.623, 0.522], metalness=1.0,
                                        varies=True)), [])
        # Nothing was read from a shader this does not know.
        self.assertEqual(notes({}), [])

    def test_untouched_defaults_are_said_once(self):
        said = notes(material(defaults=["base_color", "metalness", "roughness", "ior"],
                              base_color=[0.8, 0.8, 0.8], roughness=0.2))
        self.assertEqual(len(said), 1)
        self.assertIn("never set", said[0])
        self.assertIn("0.8", said[0])

    def test_one_colour_and_one_roughness_is_said_unless_something_varies(self):
        self.assertIn("nothing varies", notes(material())[0])
        self.assertEqual(notes(material(varies=True)), [])
        self.assertEqual(notes(material(roughness="driven")), [])
        # Clear glass is one value all over, rightly.
        self.assertEqual(notes(material(base_color=[1, 1, 1], roughness=0.0, transmission=1.0)),
                         [])

    def test_metalness_is_zero_or_one(self):
        for value, noted in ((0.0, False), (1.0, False), (0.5, True), (0.9, True),
                             ("driven", False)):
            said = " ".join(notes(material(metalness=value, varies=True,
                                           base_color=[0.6, 0.6, 0.6])))
            self.assertEqual("metalness" in said, noted, value)

    def test_base_colour_is_held_against_what_was_measured(self):
        def said(colour, metal=0.0):
            return " ".join(notes(material(base_color=colour, metalness=metal, varies=True)))

        self.assertIn("darker than charcoal", said([0.01, 0.01, 0.01]))
        self.assertEqual(said([0.02, 0.02, 0.02]), "")            # charcoal itself
        self.assertEqual(said([0.85, 0.85, 0.85]), "")            # fresh snow
        self.assertIn("brighter than fresh snow", said([1.0, 1.0, 1.0]))
        self.assertIn("brighter than fresh snow", said([0.95, 0.2, 0.2]))
        self.assertIn("clean metals", said([0.2, 0.2, 0.2], metal=1.0))
        self.assertEqual(said([0.441, 0.400, 0.361], metal=1.0), "")   # titanium
        self.assertEqual(said([1.0, 0.766, 0.336], metal=1.0), "")     # gold
        # A colour nobody set, or one a mask blends, is not judged.
        self.assertNotIn("snow", " ".join(notes(material(
            defaults=["base_color"], base_color=[0.95, 0.95, 0.95], varies=True))))
        self.assertNotIn("charcoal", said([0.01, 0.01, 0.01], metal=0.5))

    def test_the_measured_figures_agree_with_the_playbook(self):
        book = next(b for b in playbooks.all_playbooks() if b["slug"] == "materials-realism")
        self.assertIn(f"between {material_check.NONMETAL_DARK:g} and "
                      f"{material_check.NONMETAL_BRIGHT:g}", book["body"])
        self.assertIn(f"between {material_check.METAL_DARK:g} and 1.0", book["body"])
        for name in ("values", "defaults", "textures", "displacement", "notes",
                     "without_material", "uv_density_spread", "uv_stretched", "uv_overlap"):
            self.assertIn(f"`{name}`", book["body"])
        self.assertEqual(playbooks.suggest(
            "Give the old truck a worn, rusty painted metal material with chipped paint"),
            ["materials-realism", "materials"])
        # A dirt road is terrain, and rust alone is a word in many requests.
        self.assertNotIn("materials-realism", playbooks.suggest(
            "Build a terrain with a dirt road winding through the valley"))


class Wiring(unittest.TestCase):
    def texture(self, **changes):
        base = {"input": "base_color", "file": "C:/tex/wood_color.exr", "colorspace": None,
                "colour": True, "found": True}
        base.update(changes)
        return dict(material(base_color="driven"), textures=[base])

    def test_a_texture_as_it_should_be_draws_no_note(self):
        self.assertEqual(notes(self.texture()), [])
        self.assertEqual(notes(self.texture(file="C:/tex/wood.jpg", colorspace="srgb_texture")),
                         [])
        self.assertEqual(notes(self.texture(input="specular_roughness", colour=False,
                                            colorspace="Raw")), [])
        # Nobody can tell whether an op: path is there.
        self.assertEqual(notes(self.texture(file="op:/stage/copnet1/OUT", found=None)), [])

    def test_a_missing_file_is_named(self):
        said = notes(self.texture(file="C:/tex/gone.exr", found=False))
        self.assertEqual(said, ["texture not found on disk: C:/tex/gone.exr (into base_color)"])

    def test_colour_read_as_data_and_data_read_as_colour(self):
        said = notes(self.texture(input="specular_roughness", colorspace="srgb_texture",
                                  file="C:/tex/rough.png"))
        self.assertIn("rough.png is read as sRGB colour and feeds specular_roughness", said[0])
        said = notes(self.texture(file="C:/tex/wood.JPG", colorspace="Raw"))
        self.assertIn("wood.JPG is an 8-bit colour file read as Raw", said[0])
        # A float image is never colour managed, whatever its tag says.
        self.assertEqual(notes(self.texture(input="specular_roughness", colour=False,
                                            colorspace="srgb_texture")), [])
        # A linear EXR read as linear is right.
        self.assertEqual(notes(self.texture(colorspace="lin_rec709")), [])

    def test_displacement_style_and_scale(self):
        def said(**displacement):
            return " ".join(notes(dict(material(varies=True), displacement=displacement)))

        self.assertEqual(said(scale=0.01, style="true", smallest=0.5), "")
        self.assertEqual(said(scale=0.01, style=None, smallest=None), "")
        self.assertIn("renders as bump", said(scale=0.01, style="bump", smallest=0.5))
        self.assertIn("disabled", said(scale=0.01, style="off", smallest=0.5))
        self.assertIn("displacement scale 1 on geometry 0.5 across",
                      said(scale=1.0, style="true", smallest=0.5))
        self.assertEqual(said(scale=1.0, style="true", smallest=10.0), "")

    def test_geometry_without_uvs_under_a_file_texture(self):
        found = dict(self.texture(), without_uvs=["/world/ball", "/world/crate"],
                     without_uvs_count=7)
        self.assertIn("7 bound prim(s) have no st primvar (UVs), such as /world/ball",
                      notes(found)[0])


if __name__ == "__main__":
    unittest.main()
