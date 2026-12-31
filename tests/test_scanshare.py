"""Recipes from the user's own scanned files: what is taken, what never is.

No Houdini and no network.
Run:  .venv/Scripts/python.exe -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import runner, scanshare, sharing, sharing_schema  # noqa: E402


def scene(version=3, **extra) -> dict:
    """A dump as tools/library/dump_scene.py writes it."""
    return {
        "sha": "abc", "src": "acme_job/hero_rocks_v03.hip", "kind": "scene",
        "license": "Commercial", "v": version, "saved": "20.5.332",
        "notes": [{"p": "/obj", "text": "call Maria about the Acme delivery"}],
        "nodes": [
            {"p": "/obj/acme_hero_rocks", "t": "Object/geo", "f": "d"},
            {"p": "/obj/acme_hero_rocks/ground", "t": "Sop/grid",
             "parms": {"size": ["10", "10"], "rows": "50"}},
            {"p": "/obj/acme_hero_rocks/maria_points", "t": "Sop/scatter::2.0",
             "in": [[0, "/obj/acme_hero_rocks/ground"]],
             "parms": {"npts": "500", "seed": "$F"},
             "note": "Maria's secret sauce"},
            {"p": "/obj/acme_hero_rocks/size", "t": "Sop/attribwrangle",
             "in": [[0, "/obj/acme_hero_rocks/maria_points"]],
             "parms": {"group": "D:/jobs/acme/rocks.bgeo"},
             "code": {"snippet": "f@pscale = fit01(rand(@ptnum), 0.2, 1);\n// acme look\n"}},
            {"p": "/obj/acme_hero_rocks/tool", "t": "Sop/studio::rock_maker::1.0",
             "in": [[0, "/obj/acme_hero_rocks/size"]],
             "parms": {"detail": "3"}, "own": 1, "f": "dr"},
            {"p": "/obj/acme_hero_rocks/tool/inner_secret", "t": "Sop/attribwrangle",
             "code": {"snippet": "// the studio's private maths\n"}},
            {"p": "/obj/lonely", "t": "Object/geo"},
        ], **extra}


class RecipeTests(unittest.TestCase):
    def test_a_scene_becomes_an_anonymous_recipe(self):
        found = scanshare.recipes(scene(), secrets=("Maria",),
                                  words=("acme", "hero_rocks_v03", "scatter"))
        self.assertEqual(len(found), 1)          # /obj/lonely is too small to teach anything
        record = found[0]
        self.assertEqual(sharing_schema.validate(record), record)
        self.assertEqual((record["kind"], record["houdini"]), ("scan", "20.5"))
        self.assertEqual([n["name"] for n in record["nodes"]],
                         ["geo1", "grid1", "scatter1", "attribwrangle1", "custom_asset1"])
        self.assertEqual(record["nodes"][4]["type"], "Sop/custom_asset")   # a non-stock asset
        self.assertEqual([n["parent"] for n in record["nodes"]], [-1, 0, 0, 0, 0])
        self.assertEqual(record["nodes"][2]["inputs"], [[0, 1, 0]])
        self.assertEqual(record["nodes"][1]["parms"], {"size": [10, 10], "rows": 50})
        # A plain string holding "$F" is not Houdini syntax the shared form keeps.
        self.assertEqual(record["nodes"][2]["parms"], {"npts": 500})
        self.assertEqual(record["nodes"][4]["flags"], ["display", "render"])
        self.assertIn("fit01(rand(@ptnum)", record["nodes"][3]["parms"]["snippet"])
        # A folder word is blanked where it stands alone, never inside a type.
        self.assertEqual(record["nodes"][2]["type"], "Sop/scatter::2.0")
        # The comment in the code is gone, the code stays.
        self.assertEqual(record["nodes"][3]["parms"]["snippet"],
                         "f@pscale = fit01(rand(@ptnum), 0.2, 1);")
        self.assertNotIn("group", record["nodes"][3]["parms"])   # a file path, dropped
        text = json.dumps(record).lower()
        # No node names, notes, comments, file or folder names, paths or people.
        for private in ("acme", "maria", "hero_rocks", "secret", "d:/jobs", "delivery"):
            self.assertNotIn(private, text)

    def test_what_is_inside_a_personal_tool_never_leaves(self):
        text = json.dumps(scanshare.recipes(scene()))
        self.assertIn("custom_asset", text)      # used, but not named and not set
        for private in ("rock_maker", "studio", '"detail"'):
            self.assertNotIn(private, text)
        self.assertNotIn("inner_secret", text)
        self.assertNotIn("private maths", text)

    def test_old_dumps_assets_and_empty_networks_give_nothing(self):
        self.assertEqual(scanshare.recipes(scene(version=1)), [])   # cannot tell assets apart
        self.assertEqual(scanshare.recipes(scene(version=2)), [])   # cannot tell file parms apart
        self.assertEqual(scanshare.recipes(dict(scene(), kind="hda")), [])
        bare = {"kind": "scene", "v": 3, "saved": "20.5.1", "nodes": [
            {"p": "/obj/a", "t": "Object/geo"},
            {"p": "/obj/a/b", "t": "Sop/box"}, {"p": "/obj/a/c", "t": "Sop/null"}]}
        self.assertEqual(scanshare.recipes(bare), [])               # no wires, nothing changed

    def test_a_large_scene_is_split_into_its_networks(self):
        nodes = [{"p": "/obj/big", "t": "Object/geo"}]
        for part in ("left", "right"):
            nodes.append({"p": f"/obj/big/{part}", "t": "Sop/subnet"})
            previous = None
            for i in range(100):
                node = {"p": f"/obj/big/{part}/n{i}", "t": "Sop/xform", "parms": {"tx": str(i)}}
                if previous:
                    node["in"] = [[0, previous]]
                previous = node["p"]
                nodes.append(node)
        found = scanshare.recipes({"kind": "scene", "v": 3, "saved": "22.0.1", "nodes": nodes})
        self.assertEqual([len(r["nodes"]) for r in found], [100, 100])


VEX = """\
#include "AcmeStudio/lib/shared.h"
#include <math.h>
#pragma label amp "Amp"
// Shot 042 for client MegaBank, by John Smith
/* kept for MegaBank
   by John Smith */
string tag = "a//b";   // trailing note for MegaBank
float amp = ch('../AcmeCorpCtrl/amp');
float lvl = chf("/obj/SecretClient/ctrl/lvl");
string look = "geo/AcmeCorp_hero_v3.bgeo.sc";
f@pscale = fit01(rand(@ptnum), 0.2, 1) * amp;
"""

PYTHON = """\
# (c) Author Jane Doe
\"\"\"Docstring for PrivateDoc\"\"\"
import hou
n = hou.node('/obj/SecretClient/OUT')   # trailing SecretNote
text = 'a # not a comment'
"""


def leaky() -> dict:
    """A scene whose every private detail sits where a careless scan would keep it."""
    return scene(nodes=[
        {"p": "/obj/AcmeCorpLogo", "t": "Object/geo", "f": "d"},
        {"p": "/obj/AcmeCorpLogo/grid_main", "t": "Sop/grid", "parms": {
            "rows": "20", "label": "Kyri rocks",
            "objpath1": "/obj/AcmeCorpLogo/OUT_x_final",       # listed as a reference
            "objpath2": "op:/obj/SecretClient/OUT",            # not listed: looks like a path
            "file": "geo/AcmeCorp_hero_v3.bgeo.sc",
            "file2": "${HIP}/cache/AcmeCorp.bgeo",
            "file3": "AcmeCorp_hero.bgeo",
            "rel": "../AcmeCorpCtrl/amp", "win": "D:\\\\Acme\\\\x"},
         "files": ["file"], "refs": ["objpath1"]},
        {"p": "/obj/AcmeCorpLogo/wrangle", "t": "Sop/attribwrangle",
         "in": [[0, "/obj/AcmeCorpLogo/grid_main"]],
         "code": {"snippet": VEX, "python": PYTHON}},
        {"p": "/obj/AcmeCorpLogo/pro", "t": "Sop/acmestudio::attribwrangle_pro::2.0",
         "in": [[0, "/obj/AcmeCorpLogo/wrangle"]], "own": 1,
         "parms": {"detail": "3", "label": "MegaBank"}},
    ])


class LeakTests(unittest.TestCase):
    def record(self) -> dict:
        found = scanshare.recipes(leaky(), secrets=("Kyri",))
        self.assertEqual(len(found), 1)
        return found[0]

    def test_no_private_string_survives(self):
        record = self.record()
        text = json.dumps(record)
        for private in ("Acme", "acme", "Secret", "MegaBank", "John Smith", "Author",
                        "Jane Doe", "PrivateDoc", "SecretNote", "Kyri", "kyri", "bgeo",
                        "shared.h", "attribwrangle_pro", "D:", "${", "SecretClient"):
            self.assertNotIn(private, text)
        self.assertEqual(sharing_schema.validate(record), record)
        self.assertRegex(record["nodes"][3]["type"], sharing_schema._TYPE)

    def test_the_technique_stays(self):
        nodes = self.record()["nodes"]
        self.assertEqual([n["name"] for n in nodes],
                         ["geo1", "grid1", "attribwrangle1", "custom_asset1"])
        self.assertEqual(nodes[3]["type"], "Sop/custom_asset")
        self.assertEqual(nodes[3]["parms"], {})
        self.assertEqual(nodes[1]["parms"], {"rows": 20, "label": "<user> rocks"})
        self.assertIn("custom_asset", self.record()["request"])
        vex = nodes[2]["parms"]["snippet"]
        self.assertIn("f@pscale = fit01(rand(@ptnum), 0.2, 1) * amp;", vex)
        self.assertIn("ch('../node')", vex)
        self.assertIn('chf("../node")', vex)
        self.assertIn('string tag = "a//b";', vex)            # // inside a string is not a comment
        self.assertIn("#include <math.h>", vex)               # preprocessor lines stay
        self.assertIn('#pragma label amp "Amp"', vex)
        self.assertIn('#include "<file>"', vex)               # without the file it names
        self.assertNotIn("//", vex.replace('"a//b"', ""))
        # Shared recipes carry VEX, never Python: the Python parm is left out.
        self.assertNotIn("python", nodes[2]["parms"])

    def test_comment_stripping_edge_cases(self):
        strip = scanshare._strip_comments
        self.assertEqual(strip("a = 1; /* x */ b = 2;", False), "a = 1;   b = 2;")
        self.assertEqual(strip('s = "/* no */ // no";', False), 's = "/* no */ // no";')
        self.assertEqual(strip("x = 4 // 2  # floor division\n", True).strip(), "x = 4 // 2")
        self.assertEqual(strip("a // b\n# stray words\nc\n", False), "a \n\nc\n")
        self.assertEqual(strip("#define N 3 // three\n", False), "#define N 3\n")
        self.assertEqual(strip('x = "it\'s"; // y', False).strip(), 'x = "it\'s";')

    def test_stock_types_pass_through_and_login_is_blanked(self):
        record = self.record()
        self.assertEqual([n["type"] for n in record["nodes"][:3]],
                         ["Object/geo", "Sop/grid", "Sop/attribwrangle"])
        self.assertIn("<user>", json.dumps(record))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.library = self.home / "library"
        (self.library / "dumps").mkdir(parents=True)
        self.mine = self.home / "Acme Job"
        self.course = self.home / "Rockmaster Course"
        files = {}
        for sha, folder, name, src in (
                ("s1", self.mine, "hero_rocks_v03.hip", "hero_rocks_v03.hip"),
                ("s2", self.course, "lesson.hip", "lesson.hip"),
                # A scene inside an archive: scanned from a staged copy.
                ("s3", self.course, "week2.zip", "week2.zip!files/packed.hip")):
            folder.mkdir(exist_ok=True)
            (folder / name).write_text("", encoding="utf-8")
            staged = self.library / "stage" / "ab12" / "files" / "packed.hip"
            files[sha] = {"sha": sha, "kind": "scene", "ext": ".hip",
                          "path": str(staged if "!" in src else folder / name),
                          "src": src}
            if "!" in src:
                files[sha]["zip"] = str(folder / name)    # where scan.py found the archive
            dump = scene()
            # Each scene differs a little, and each mentions its own folder.
            dump["nodes"][1]["parms"]["rows"] = str(50 + len(files))
            dump["nodes"][3]["code"]["snippet"] += 's@tag = "from Rockmaster week2";\n'
            (self.library / "dumps" / f"{sha}.json").write_text(
                json.dumps(dump), encoding="utf-8")
        (self.library / "manifest.json").write_text(
            json.dumps({"files": files, "seen": {}}), encoding="utf-8")
        patches = (
            mock.patch.object(runner, "LIBRARY_DB", self.library / "library.db"),
            mock.patch.object(runner, "WORK_DIR", self.home / "work"),
            mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": "http://127.0.0.1:9"}))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def outbox(self) -> list[dict]:
        return [item["record"] for _path, item in sharing._load("outbox")]

    def test_only_folders_the_user_chose_to_share_are_shared(self):
        scanshare.add_root(str(self.course), own=False)
        self.assertEqual(scanshare.queue_scanned(), 0)
        scanshare.add_root(str(self.mine), own=True)
        self.assertEqual(scanshare.queue_scanned(), 1)       # the unshared folder stays out
        record = self.outbox()[0]
        self.assertEqual(record["kind"], "scan")
        # The folder and file names are blanked as well as the login name.
        self.assertNotIn("acme", json.dumps(record).lower())
        self.assertEqual(scanshare.queue_scanned(), 0)       # never twice

    def test_a_course_folder_shares_its_knowledge_and_not_its_name(self):
        scanshare.add_root(str(self.course), own=True)
        self.assertEqual(scanshare.queue_scanned(), 2)       # the loose scene and the zipped one
        text = json.dumps(self.outbox()).lower()
        self.assertIn("fit01(rand(@ptnum)", text)            # the technique
        self.assertIn("<name> <name>", text)                 # the zipped scene: course and archive
        for private in ("rockmaster", "packed", "lesson.hip"):
            self.assertNotIn(private, text)                  # not the course or its files

    def test_nothing_is_queued_when_the_user_does_not_share(self):
        scanshare.add_root(str(self.mine), own=True)
        sharing.set_prefs(share=False)
        self.assertEqual(scanshare.queue_scanned(), 0)
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": ""}):
            sharing.set_prefs(share=True)
            self.assertEqual(scanshare.queue_scanned(), 0)   # no hub to send to
        self.assertEqual(self.outbox(), [])

    def test_opting_out_withdraws_what_was_queued(self):
        scanshare.add_root(str(self.mine), own=True)
        self.assertEqual(scanshare.queue_scanned(), 1)
        sharing.set_prefs(share=False)
        self.assertEqual(self.outbox(), [])

    def _manifest(self, entries: dict):
        """Replace the manifest with scenes made from `entries`: sha -> extra
        keys. Each gets a dump of its own."""
        files = {}
        for number, (sha, extra) in enumerate(entries.items()):
            files[sha] = {"sha": sha, "kind": "scene", "ext": ".hip",
                          "path": str(self.library / "stage" / sha / "x.hip"),
                          "src": "scenes.zip!x.hip", **extra}
            dump = scene()
            dump["nodes"][1]["parms"]["rows"] = str(70 + number)
            (self.library / "dumps" / f"{sha}.json").write_text(
                json.dumps(dump), encoding="utf-8")
        (self.library / "manifest.json").write_text(
            json.dumps({"files": files, "seen": {}}), encoding="utf-8")

    def test_an_archive_is_placed_by_its_real_folder_not_its_name(self):
        other = self.home / "Not Shared"
        other.mkdir()
        for folder in (self.mine, other):
            (folder / "scenes.zip").write_text("", encoding="utf-8")   # the same name twice
        self._manifest({
            "za": {"zip": str(self.mine / "scenes.zip")},
            "zb": {"zip": str(other / "scenes.zip")},
            "zc": {}})                                                # an older manifest
        scanshare.add_root(str(self.mine), own=True)
        self.assertEqual(scanshare.queue_scanned(), 1)
        self.assertEqual(len(self.outbox()), 1)
        seen = json.loads((self.library / "shared_scans.json").read_text("utf-8"))
        self.assertIn("scene:za", seen)
        self.assertNotIn("scene:zb", seen)
        self.assertNotIn("scene:zc", seen)

    def test_an_old_dump_is_skipped_without_being_marked_done(self):
        scanshare.add_root(str(self.mine), own=True)
        dump_path = self.library / "dumps" / "s1.json"
        new = json.loads(dump_path.read_text("utf-8"))
        dump_path.write_text(json.dumps(dict(new, v=2)), encoding="utf-8")   # not re-dumped yet
        self.assertEqual(scanshare.queue_scanned(), 0)
        seen_path = self.library / "shared_scans.json"
        seen = json.loads(seen_path.read_text("utf-8")) if seen_path.exists() else []
        self.assertNotIn("scene:s1", seen)
        dump_path.write_text(json.dumps(new), encoding="utf-8")              # re-dumped
        self.assertEqual(scanshare.queue_scanned(), 1)

    def test_a_folder_is_remembered_once_with_its_latest_answer(self):
        scanshare.add_root(str(self.mine), own=False)
        scanshare.add_root(str(self.mine), own=True)
        self.assertEqual(scanshare.roots(), [{"path": str(self.mine), "own": True}])


class LocalCopyTests(unittest.TestCase):
    """A kept build stays on this computer and is searched, shared or not."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for patch in (
                mock.patch.object(runner, "WORK_DIR", self.home),
                mock.patch.object(runner, "SHARED_PACK",
                                  self.home / "shared" / "pack" / "pack.jsonl")):
            patch.start()
            self.addCleanup(patch.stop)
        self.record = scanshare.recipes(scene())[0]

    def test_an_opted_out_user_keeps_and_searches_a_local_copy(self):
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": "http://127.0.0.1:9"}):
            sharing.set_prefs(share=False)
            self.assertFalse(runner.shared_ready())
            local_id = sharing.keep(self.record)
            self.assertEqual(sharing._load("outbox"), [])        # nothing will be sent
            self.assertTrue(runner.shared_ready())
            found = sharing.search_pack("scatter attribwrangle")
            self.assertIn("Recipe 1:", found)
            self.assertIn("fit01(rand(@ptnum)", found)
            if runner.find_mcp_command():      # the search tool needs this folder's .venv
                self.assertIn("mcp__library__search_shared_recipes", runner.knowledge_tools())
            sharing.discard(local_id)                            # the build was reverted
            self.assertFalse(runner.shared_ready())
            self.assertIn("no recipes", sharing.search_pack("scatter").lower())

    def test_a_sharing_user_keeps_the_copy_and_queues_it_too(self):
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": "http://127.0.0.1:9"}):
            sharing.set_prefs(share=True)
            local_id = sharing.keep(self.record)
            self.assertEqual(len(sharing._load("outbox")), 1)
            sharing.set_prefs(share=False)                       # opting out later
            self.assertEqual(sharing._load("outbox"), [])
            self.assertIn("Recipe 1:", sharing.search_pack("scatter"))   # the copy stays
            sharing.discard(local_id)

    def test_it_works_with_no_hub_at_all(self):
        with mock.patch.dict(os.environ, {"HOUDINI_COPILOT_SHARE_URL": ""}):
            sharing.keep(self.record)
            self.assertEqual(sharing._load("outbox"), [])
            self.assertIn("Recipe 1:", sharing.search_pack("scatter"))


if __name__ == "__main__":
    unittest.main()
