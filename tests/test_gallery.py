"""docs/gallery/README.md links only to files that exist, and every image has
its pair. Pure: no Houdini."""

import re
import unittest
from pathlib import Path

GALLERY = Path(__file__).resolve().parents[1] / "docs" / "gallery"


class Gallery(unittest.TestCase):
    def test_every_link_in_the_readme_exists(self):
        text = (GALLERY / "README.md").read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if "://" not in target:
                self.assertTrue((GALLERY / target).is_file(), target)

    def test_every_image_has_its_pair_and_is_in_the_readme(self):
        text = (GALLERY / "README.md").read_text(encoding="utf-8")
        names = {p.name for p in GALLERY.glob("*.jpg")}
        for name in names:
            stem = re.sub(r"_(before|after)\.jpg$", "", name)
            other = f"{stem}_{'after' if name.endswith('_before.jpg') else 'before'}.jpg"
            self.assertIn(other, names, name)
            self.assertIn(name, text, name)

    def test_images_are_small(self):
        for path in GALLERY.glob("*.jpg"):
            self.assertLess(path.stat().st_size, 250_000, path.name)


if __name__ == "__main__":
    unittest.main()
