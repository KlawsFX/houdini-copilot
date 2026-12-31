"""Links and headings in README.md and docs/ lead somewhere, and the pictures
stay small. Pure: no Houdini, no internet."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
LINK = re.compile(r"\]\(([^)\s]+)\)|(?:href|src)=\"([^\"]+)\"")


def anchors(page: Path) -> set:
    """The anchors GitHub makes from a page's headings."""
    found = set()
    text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)
    for line in re.findall(r"^#+ +(.+)$", text, flags=re.M):
        name = re.sub(r"[^\w\- ]", "", line.strip().lower()).replace(" ", "-")
        found.add(name)
    return found


class Docs(unittest.TestCase):
    def test_links_lead_somewhere(self):
        for page in PAGES:
            for pair in LINK.findall(page.read_text(encoding="utf-8")):
                target = pair[0] or pair[1]
                if "://" in target:
                    continue
                path, _, anchor = target.partition("#")
                with self.subTest(page=page.relative_to(ROOT).as_posix(), link=target):
                    file = (page.parent / path).resolve() if path else page
                    self.assertTrue(file.exists())
                    if anchor:
                        self.assertIn(anchor, anchors(file))

    def test_pages_that_ship_link_only_to_the_web_or_to_pages_that_ship(self):
        ship = ("user-guide.md", "install.md", "animate.md", "teach-mode.md")
        for name in ship:
            for pair in LINK.findall((ROOT / "docs" / name).read_text(encoding="utf-8")):
                path = (pair[0] or pair[1]).partition("#")[0]
                if path and "://" not in path:
                    with self.subTest(page=name, link=path):
                        self.assertTrue(path in ship or path.startswith("../LICENSE"))

    def test_pictures_are_small(self):
        for path in (ROOT / "docs").rglob("*.jpg"):
            self.assertLess(path.stat().st_size, 250_000, path.name)

    def test_support_link(self):
        self.assertIn("https://ko-fi.com/klawsfx",
                      (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertEqual((ROOT / ".github" / "FUNDING.yml").read_text(encoding="utf-8").split(),
                         ["ko_fi:", "klawsfx"])


if __name__ == "__main__":
    unittest.main()
