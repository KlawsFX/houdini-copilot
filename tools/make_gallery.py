"""Make the before/after gallery in docs/gallery/ from real pixels.

    python tools/make_gallery.py            # all subjects
    python tools/make_gallery.py cup hills  # some

What it does: starts one windowless Houdini with the plugin's bridge
(tests/headless.py), and for each subject builds a small scene twice.

  before: plain grey geometry, no lights of its own, no camera of its own.
  after:  the same scene after the plugin's own commands, called from this
          script with fixed arguments: workflow.create_material and
          workflow.assign_material (colours taken from the measured values in
          playbooks/materials-realism.md), then workflow.setup_look_rig
          (camera, key/fill/rim or sun and sky, ground, exposure).

Both are captured with viewport.capture_screenshot (look=True), the plugin's
own capture. Without a window that is an OpenGL render in a child hython:
no Karma, no bounced light, no reflections, hard shadows.

Needs: Houdini 22 with a licence for hython and Pillow in this Python.
No language model is called and nothing is sent anywhere. One hython runs at
a time. Limits: the framing of "before" and "after" differs, because the
before has the capture's default three-quarter view and the after has the
rig's camera. Each image is checked by eye before it is kept; this script
only checks that it is not empty.\n"""

from __future__ import annotations

import datetime
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
from PIL import Image  # noqa: E402

OUT = ROOT / "docs" / "gallery"
WIDTH, MAX_BYTES = 960, 250_000

CLEAR = ("from houdini_copilot import guard\n"
         "from houdini_copilot_bridge import headless_capture\n"
         "headless_capture.chosen_camera = ''\n"
         "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n"
         "import math\nobj = hou.node('/obj')\n")

# Each subject: scene code, {object: (material, base colour, roughness, metalness)},
# the arguments of setup_look_rig, and a line on where the colours come from.
SUBJECTS = {
    "cup": dict(
        title="A cup on a table",
        scene=("cup = obj.createNode('geo', 'cup')\n"
               "t = cup.createNode('tube'); t.parm('type').set('poly'); t.parm('cap').set(1)\n"
               "t.parmTuple('rad').set((0.045, 0.04)); t.parm('height').set(0.09); t.parm('cols').set(48)\n"
               "cup.parm('ty').set(0.045)\n"
               "table = obj.createNode('geo', 'table'); table.createNode('grid').parmTuple('size').set((0.8, 0.8))\n"
               "table.createNode('null'); table.children()[1].setInput(0, table.children()[0])\n"
               "table.children()[1].setDisplayFlag(True); table.children()[1].setRenderFlag(True)\n"),
        materials={"cup": ("cup_ceramic", (0.793, 0.793, 0.664), 0.3, 0.0, "bone"),
                   "table": ("table_oak", (0.35, 0.22, 0.11), 0.55, 0.0, "a warm brown, judged by eye")},
        rig=dict(subject="/obj/cup")),
    "marble": dict(
        title="A marble ball on sand",
        scene=("ball = obj.createNode('geo', 'ball'); ball.parm('ty').set(0.5)\n"
               "s = ball.createNode('sphere'); s.parm('type').set('poly'); s.parm('freq').set(8)\n"
               "s.parmTuple('rad').set((0.5, 0.5, 0.5))\n"
               "sand = obj.createNode('geo', 'sand'); sand.createNode('grid').parmTuple('size').set((20, 20))\n"),
        materials={"ball": ("ball_marble", (0.830, 0.791, 0.753), 0.25, 0.0, "marble"),
                   "sand": ("sand", (0.44, 0.386, 0.231), 0.95, 0.0, "sand")},
        rig=dict(subject="/obj/ball")),
}


def shipped(name: str, kind: str, title: str, colour, rough: float, source: str) -> dict:
    """A subject made of one of Houdini's own test geometries, on a concrete
    ground sheet four times its footprint, standing on the sheet."""
    scene = (f"subject = obj.createNode('geo', 'subject')\n"
             f"made = subject.createNode('{kind}'); out = subject.createNode('null'); out.setInput(0, made)\n"
             "out.setDisplayFlag(True); out.setRenderFlag(True)\n"
             "box = out.geometry().boundingBox()\n"
             "subject.parm('ty').set(-box.minvec()[1])\n"
             "ground = obj.createNode('geo', 'ground')\n"
             "ground.createNode('grid').parmTuple('size').set((4 * max(box.sizevec()[0], box.sizevec()[2]),) * 2)\n")
    return dict(
        title=title, kind=kind, scene=scene,
        materials={"subject": (name + "_mat", colour, rough, 0.0, source),
                   "ground": (name + "_floor", (0.51, 0.51, 0.51), 0.9, 0.0, "concrete")},
        rig=dict(subject="/obj/subject"))


SUBJECTS["pighead"] = shipped("pighead", "testgeometry_pighead", "Houdini's pig head",
                              (0.847, 0.638, 0.552), 0.5, "light skin")
SUBJECTS["rubbertoy"] = shipped("rubbertoy", "testgeometry_rubbertoy", "Houdini's rubber toy",
                                (0.8, 0.5, 0.05), 0.4, "a yellow, judged by eye")
SUBJECTS["shaderball"] = shipped("shaderball", "testgeometry_shaderball", "Houdini's shader ball",
                                 (0.6, 0.06, 0.05), 0.25, "a red, judged by eye")


def jpeg(png: Path, path: Path) -> int:
    """PNG to a JPEG about WIDTH wide, under MAX_BYTES. Returns the size."""
    image = Image.open(png).convert("RGB")
    if image.width != WIDTH:
        image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.LANCZOS)
    for quality in (88, 82, 76, 70, 62, 55):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        if buffer.tell() <= MAX_BYTES:
            break
    path.write_bytes(buffer.getvalue())
    return buffer.tell()


def run(houdini, command: str, params: dict) -> dict:
    reply = houdini.execute(command, params, timeout=170)
    if reply.get("status") != "success":
        raise RuntimeError(f"{command} {params}: {str(reply)[:500]}")
    return reply["data"]


def capture(houdini, name: str, png: Path) -> dict:
    """The plugin's capture. It keeps its files in its own capture folder,
    whatever path is asked for, so the file is copied from where it says."""
    data = run(houdini, "viewport.capture_screenshot",
               {"output_path": str(png), "look": True})
    stats = data.get("stats") or {}
    written = Path(data["output_path"])
    if not written.exists() or stats.get("covered", 0) < 0.01:
        raise RuntimeError(f"{name}: the capture is empty: {stats}")
    png.write_bytes(written.read_bytes())
    return stats


def make(houdini, name: str, subject: dict, folder: str) -> dict:
    steps = []
    houdini.value(CLEAR + subject["scene"])
    own = ""
    if subject.get("kind"):     # does the shipped geometry bring a colour or material?
        own = houdini.value(
            "g = hou.node('/obj/subject').displayNode().geometry()\n"
            "names = [a.name() for a in g.pointAttribs() + g.primAttribs() + g.vertexAttribs()]\n"
            "paths = sorted({p.stringAttribValue('shop_materialpath') for p in g.prims()}) "
            "if g.findPrimAttrib('shop_materialpath') else []",
            "('colour (Cd): ' + ('yes' if 'Cd' in names else 'none') + '; material paths: ' + "
            "(', '.join(repr(x) for x in paths) or 'none'))")
    before = capture(houdini, name + " before", Path(folder) / "b.png")
    for geo, (material, colour, rough, metal, _) in subject["materials"].items():
        run(houdini, "workflow.create_material", {
            "name": material, "mat_type": "principled", "base_color": list(colour),
            "roughness": rough, "metallic": metal})
        run(houdini, "workflow.assign_material", {
            "geo_path": f"/obj/{geo}", "material_path": f"/mat/{material}"})
        steps.append(f"workflow.create_material {material} {colour}, rough {rough}, metal {metal}; "
                     f"workflow.assign_material /obj/{geo}")
    rig = run(houdini, "workflow.setup_look_rig", subject["rig"])
    steps.append("workflow.setup_look_rig " + ", ".join(f"{k}={v}" for k, v in subject["rig"].items()))
    after = capture(houdini, name + " after", Path(folder) / "a.png")
    sizes = (jpeg(Path(folder) / "b.png", OUT / f"{name}_before.jpg"),
             jpeg(Path(folder) / "a.png", OUT / f"{name}_after.jpg"))
    print(name, "sizes", sizes, "shot", rig.get("shot"), "lighting", rig.get("lighting"))
    return dict(steps=steps, rig=rig, before=before, after=after, own=own)


def readme(done: dict) -> str:
    today = datetime.date.today().isoformat()
    lines = [
        "# Gallery: before and after",
        "",
        f"Made on {today} by `tools/make_gallery.py`, on Houdini 22.0.368, without a window.",
        "",
        "How to read these:",
        "",
        "- The pixels come from the plugin's own capture (`viewport.capture_screenshot`, `look`).",
        "  Without a window that is an OpenGL render in a child hython. It is not Karma.",
        "  It has no bounced light, no reflections of other objects, hard black shadows,",
        "  no depth of field. It shows framing, light direction, shadow shape and colour,",
        "  not a final render. Karma renders are in [Before and after](../before-after/README.md).",
        "- Before: plain grey geometry, the capture's default three-quarter view and its",
        "  default key and fill lights. After: the same scene after the plugin's tools,",
        "  called by the script with fixed arguments. No language model was run.",
        "- Houdini's own test geometries (pig head, rubber toy, shader ball) bring their own",
        "  materials, so their before shows those colours, not grey. The after replaces them with one",
        "  material per object. Because of that, the colour change there is not the rig's doing; the",
        "  camera, light, ground and shadows are.",
        "- The subjects are small scenes the script builds (boxes, a tube, a sphere, a grid),",
        "  in the style of the look corpus. They are not outputs of an eval run.",
        "- The colours of the after are typed values (some from the measured table in",
        "  `materials-realism.md`, some judged by eye). There are no textures or wear.",
        "- The framing differs between the two: the after has the rig's own camera.",
        "- Every image was looked at before it was kept. Re-run the script to regenerate them:",
        "  `python tools/make_gallery.py` (needs Houdini 22 and Pillow).",
        "",
        "| Before | After |",
        "|---|---|",
    ]
    for name, info in done.items():
        subject = SUBJECTS[name]
        lines.append(f"| ![{subject['title']}, before]({name}_before.jpg) "
                     f"| ![{subject['title']}, after]({name}_after.jpg) |")
        lines.append(f"| **{subject['title']}**, plain | **{subject['title']}**, plugin tools |")
    lines.append("")
    for name, info in done.items():
        subject = SUBJECTS[name]
        rig = info["rig"]
        lines += [f"## {subject['title']}", "",
                  "Commands called, in order (all through the bridge, in one headless Houdini):", ""]
        lines += [f"- `{step}`" for step in info["steps"]]
        lines += ["", "Colour sources: " + "; ".join(
            f"{geo}: {src}" for geo, (_, _, _, _, src) in subject["materials"].items()) + ".",
            *([f"Shipped test geometry `{subject['kind']}`, read before the material was set: {info['own']}. "
               "The material above replaces whatever it had."] if info["own"] else []),
            f"The rig chose shot `{rig.get('shot')}` and lighting `{rig.get('lighting')}`.",
            "Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.", ""]
    return "\n".join(lines)


def main() -> None:
    names = sys.argv[1:] or list(SUBJECTS)
    whole = names == list(SUBJECTS)
    OUT.mkdir(parents=True, exist_ok=True)
    done = {}
    with headless.Houdini() as houdini, tempfile.TemporaryDirectory() as folder:
        for name in names:
            done[name] = make(houdini, name, SUBJECTS[name], folder)
    if whole:
        (OUT / "README.md").write_text(readme(done), encoding="utf-8")


if __name__ == "__main__":
    main()
