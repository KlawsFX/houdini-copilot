"""Poly Haven client: search ranking, which file is taken for each map, the
cache and its md5 check, and the hosts it will contact. No Houdini and no
network: the API is a small fake.

    .venv/Scripts/python.exe -m unittest tests.test_polyhaven -v
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot_bridge import polyhaven as ph  # noqa: E402

LISTING = {
    "rock_wall": {"name": "Rock Wall", "tags": ["rock", "wall"], "categories": ["rock"],
                  "description": "a mossy wall", "download_count": 10, "dimensions": [2000, 3000]},
    "mossy_ground": {"name": "Mossy Ground", "tags": ["moss", "rock"], "categories": ["ground"],
                     "description": "", "download_count": 99},
    "wood_floor": {"name": "Wood Floor", "tags": ["wood"], "categories": ["floor"],
                   "download_count": 5},
}


class Search(unittest.TestCase):
    def setUp(self):
        ph._listings.clear()
        patch = mock.patch.object(ph, "get_json", return_value=LISTING)
        self.get = patch.start()
        self.addCleanup(patch.stop)

    def test_every_word_must_match_and_name_beats_tags(self):
        rows = ph.search("texture", "rock")["results"]
        self.assertEqual([r["id"] for r in rows], ["rock_wall", "mossy_ground"])
        self.assertEqual(ph.search("textures", "rock moss")["results"][0]["id"], "mossy_ground")
        self.assertEqual(ph.search("textures", "rock marble")["results"], [])

    def test_a_row_has_a_thumbnail_and_a_size_in_metres(self):
        row = ph.search("textures", "wall")["results"][0]
        self.assertIn("cdn.polyhaven.com", row["thumbnail"])
        self.assertEqual(row["size_m"], [2.0, 3.0])

    def test_categories_go_to_the_api_and_the_listing_is_reused(self):
        ph.search("models", "", "Furniture, seating")
        ph.search("models", "x", "furniture,seating")
        self.get.assert_called_once_with("/assets", t="models", c="furniture,seating")

    def test_an_unknown_kind_and_a_limit_are_handled(self):
        with self.assertRaises(ph.PolyHavenError):
            ph.search("brushes")
        self.assertEqual(len(ph.search("textures", "", limit=2)["results"]), 2)


class Files(unittest.TestCase):
    def test_the_nearest_resolution_below_is_used(self):
        have = ["1k", "2k", "4k"]
        self.assertEqual(ph.resolution_for(have, "2k"), "2k")
        self.assertEqual(ph.resolution_for(have, "8k"), "4k")
        self.assertEqual(ph.resolution_for(["2k", "4k"], "1k"), "2k")
        with self.assertRaises(ph.PolyHavenError):
            ph.resolution_for(have, "9k")

    def entry(self, name, *formats):
        return {"1k": {f: {"url": f"https://dl.polyhaven.org/{name}.{f}", "md5": "x", "size": 1}
                       for f in formats}}

    def test_texture_maps_take_float_for_data_and_jpg_for_colour(self):
        got = ph.texture_files({
            "Diffuse": self.entry("d", "jpg", "png", "exr"), "nor_gl": self.entry("n", "jpg", "exr"),
            "Displacement": self.entry("h", "png", "exr"), "Rough": self.entry("r", "png", "jpg"),
            "nor_dx": self.entry("x", "exr"), "blend": self.entry("b", "blend")}, "1k")
        formats = {m: f["format"] for m, f in got["maps"].items()}
        self.assertEqual(formats, {"Diffuse": "jpg", "Rough": "jpg", "nor_gl": "exr",
                                   "Displacement": "exr"})

    def test_a_model_prefers_usd_and_keeps_relative_paths(self):
        usd = {"1k": {"usd": {"url": "https://dl.polyhaven.org/m/a_1k.usdc", "md5": "1", "size": 5,
                              "include": {"textures/t.jpg": {"url": "https://dl.polyhaven.org/t.jpg",
                                                              "md5": "2", "size": 3}}}}}
        gltf = {"1k": {"gltf": {"url": "https://dl.polyhaven.org/m/a_1k.gltf", "md5": "3", "size": 1}}}
        got = ph.model_files({"usd": usd, "gltf": gltf}, "1k")
        self.assertEqual((got["format"], [f["rel"] for f in got["files"]]),
                         ("usd", ["a_1k.usdc", "textures/t.jpg"]))
        self.assertEqual(ph.model_files({"gltf": gltf}, "1k")["format"], "gltf")
        with self.assertRaises(ph.PolyHavenError):
            ph.model_files({"fbx": gltf}, "1k")

    def test_hdri_takes_hdr_before_exr(self):
        files = {"hdri": self.entry("s", "hdr", "exr")}
        self.assertEqual(ph.hdri_file(files, "1k")["format"], "hdr")


class Download(unittest.TestCase):
    def reply(self, data: bytes):
        return mock.MagicMock(__enter__=lambda s: io.BytesIO(data), __exit__=lambda *a: False)

    def test_a_file_is_fetched_once_and_checked(self):
        data = b"pixels"
        item = {"name": "a.jpg", "url": "https://dl.polyhaven.org/a.jpg",
                "md5": hashlib.md5(data).hexdigest(), "size": len(data)}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ph, "_open", return_value=self.reply(data)) as opened:
            (path,) = ph.download([item], Path(tmp))
            self.assertEqual(path.read_bytes(), data)
            ph.download([item], Path(tmp))
            self.assertEqual(opened.call_count, 1)

    def test_a_damaged_download_is_refused_and_leaves_nothing(self):
        item = {"name": "a.jpg", "url": "https://dl.polyhaven.org/a.jpg", "md5": "0" * 32, "size": 3}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ph, "_open", return_value=self.reply(b"abc")):
            with self.assertRaises(ph.PolyHavenError):
                ph.download([item], Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_paths_leaving_the_cache_and_oversize_downloads_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ph.PolyHavenError):
                ph.download([{"rel": "../evil", "url": "https://dl.polyhaven.org/x", "size": 1}],
                            Path(tmp), "rel")
            with self.assertRaises(ph.PolyHavenError):
                ph.download([{"name": "big", "url": "https://dl.polyhaven.org/x",
                              "size": ph.MAX_BYTES + 1}], Path(tmp))

    def test_only_polyhaven_over_https_is_contacted(self):
        for url in ("http://dl.polyhaven.org/x", "https://example.com/x", "file:///c:/x"):
            with self.assertRaises(ph.PolyHavenError):
                ph._checked(url)
        self.assertEqual(ph._checked("https://api.polyhaven.com/assets"), "https://api.polyhaven.com/assets")

    def test_ids_and_the_cache_folder(self):
        self.assertEqual(ph.valid_id("ArmChair_01"), "ArmChair_01")
        for bad in ("", "../x", "a/b", "a b"):
            with self.assertRaises(ph.PolyHavenError):
                ph.valid_id(bad)
        self.assertEqual(ph.cache_root(True, "/proj", "/home"), Path("/proj/polyhaven"))
        self.assertEqual(ph.cache_root(False, "/proj", "/home"), Path("/home/polyhaven"))


if __name__ == "__main__":
    unittest.main()
