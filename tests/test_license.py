"""Tests for houdini_copilot.license (fake hou objects, no Houdini needed)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import license as lic  # noqa: E402


class _Enum:
    def __init__(self, name):
        self._n = name

    def __str__(self):
        return f"licenseCategoryType.{self._n}"


class FakeHou:
    def __init__(self, category="Commercial", app="houdinifx", version=(22, 0, 368),
                 apprentice=False):
        self._c, self._app, self._v, self._a = category, app, version, apprentice

    def licenseCategory(self):
        return _Enum(self._c)

    def isApprentice(self):
        return self._a

    def applicationName(self):
        return self._app

    def applicationVersion(self):
        return self._v


class Boom:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise RuntimeError("no licence")
        return fail


def info(category, product="FX", version="22.0"):
    return {"category": category, "product": product, "version": version,
            "hip_extension": lic.TIERS[category]["hip"]}


class Detect(unittest.TestCase):
    def test_tiers(self):
        expect = {"Commercial": ".hip", "Indie": ".hiplc", "Education": ".hipnc",
                  "Apprentice": ".hipnc", "ApprenticeHD": ".hipnc"}
        for cat, ext in expect.items():
            with self.subTest(cat):
                d = lic.detect(FakeHou(cat))
                self.assertEqual(d["category"], cat)
                self.assertEqual(d["hip_extension"], ext)
                self.assertEqual(d["version"], "22.0")

    def test_core_vs_fx(self):
        self.assertEqual(lic.detect(FakeHou(app="houdinicore"))["product"], "Core")
        self.assertEqual(lic.detect(FakeHou(app="houdinifx"))["product"], "FX")

    def test_commercial_hython_product_unknown(self):
        with mock.patch.object(lic.sys, "executable", "C:/x/hython.exe"):
            self.assertEqual(lic.detect(FakeHou(app="hython"))["product"], "Unknown")

    def test_executable_name_decides(self):
        with mock.patch.object(lic.sys, "executable", "C:/x/houdinicore.exe"):
            self.assertEqual(lic.detect(FakeHou(app="houdini"))["product"], "Core")

    def test_non_commercial_work_like_fx(self):
        self.assertEqual(lic.detect(FakeHou("Indie"))["product"], "FX")

    def test_enum_with_name_method(self):
        class E:
            def name(self):
                return "Indie"
        h = FakeHou()
        h.licenseCategory = lambda: E()
        self.assertEqual(lic.detect(h)["category"], "Indie")

    def test_unknown_category_falls_back_to_isapprentice(self):
        h = FakeHou("Weird", apprentice=True)
        self.assertEqual(lic.detect(h)["category"], "Apprentice")

    def test_unknown_category(self):
        d = lic.detect(FakeHou("Weird"))
        self.assertEqual(d["category"], "Unknown")
        self.assertEqual(d["version"], "22.0")

    def test_raising_hou(self):
        d = lic.detect(Boom())
        self.assertEqual(d["category"], "Unknown")
        self.assertEqual(d["product"], "Unknown")

    def test_no_hou(self):
        with mock.patch.object(lic, "hou", None):
            self.assertEqual(lic.detect()["category"], "Unknown")

    def test_bad_version_only_loses_version(self):
        d = lic.detect(FakeHou("Indie", version=None))
        self.assertEqual((d["category"], d["version"]), ("Indie", ""))


class Limits(unittest.TestCase):
    def test_fx_and_unknown_empty(self):
        self.assertEqual(lic.limits(info("Commercial", "FX")), [])
        self.assertEqual(lic.limits(info("Commercial", "Unknown")), [])
        self.assertEqual(lic.limits({"category": "Unknown"}), [])
        self.assertEqual(lic.limits({}), [])

    def test_core(self):
        text = " ".join(lic.limits(info("Commercial", "Core")))
        self.assertIn("DOP", text)
        self.assertIn("Houdini FX is required", text)

    def test_core_only_for_commercial(self):
        self.assertNotIn("DOP", " ".join(lic.limits(info("Indie"))))

    def test_apprentice(self):
        text = " ".join(lic.limits(info("Apprentice")))
        for needle in ("1920x1080", "watermark", ".hipnc", "FBX", "Third-party", "Engine"):
            self.assertIn(needle, text)

    def test_apprentice_hd_same(self):
        self.assertEqual(lic.limits(info("ApprenticeHD")), lic.limits(info("Apprentice")))

    def test_indie(self):
        text = " ".join(lic.limits(info("Indie")))
        self.assertIn(".hiplc", text)
        self.assertIn("$100K", text)
        self.assertNotIn("1920x1080", text)

    def test_education(self):
        text = " ".join(lic.limits(info("Education")))
        self.assertIn(".hipnc", text)
        self.assertIn("non-commercial", text)

    def test_returns_copy(self):
        lic.limits(info("Indie")).append("x")
        self.assertNotIn("x", lic.limits(info("Indie")))

    def test_garbage_info_does_not_raise(self):
        self.assertEqual(lic.limits({"category": ["x"]}), [])

    def test_default_uses_detect(self):
        with mock.patch.object(lic, "detect", return_value=info("Indie")):
            self.assertTrue(lic.limits())


class Summary(unittest.TestCase):
    def test_shape(self):
        s = lic.summary(info("Indie"))
        lines = s.split("\n")
        self.assertEqual(lines[0], "[license]")
        self.assertEqual(lines[1], "Houdini Indie 22.0")
        self.assertEqual(lines[-1], "[/license]")
        self.assertTrue(all(l.startswith("- ") for l in lines[2:-1]))
        self.assertEqual(len(lines) - 3, len(lic.limits(info("Indie"))))

    def test_core_title(self):
        self.assertEqual(lic.summary(info("Commercial", "Core")).split("\n")[1],
                         "Houdini Core 22.0")

    def test_empty_cases(self):
        self.assertEqual(lic.summary(info("Commercial", "FX")), "")
        self.assertEqual(lic.summary({"category": "Unknown"}), "")
        self.assertEqual(lic.summary({}), "")


class Report(unittest.TestCase):
    def test_restricted(self):
        r = lic.report(info("Apprentice"))
        self.assertIn("Houdini Apprentice 22.0", r)
        self.assertIn("1920x1080", r)

    def test_unrestricted(self):
        r = lic.report(info("Commercial", "FX"))
        self.assertIn("Houdini FX 22.0", r)
        self.assertIn("no licence restrictions", r)

    def test_commercial_unknown_product(self):
        self.assertIn("no licence restrictions", lic.report(info("Commercial", "Unknown")))

    def test_unknown_non_empty(self):
        self.assertIn("could not be detected", lic.report({"category": "Unknown"}))
        self.assertTrue(lic.report({}))


if __name__ == "__main__":
    unittest.main()
