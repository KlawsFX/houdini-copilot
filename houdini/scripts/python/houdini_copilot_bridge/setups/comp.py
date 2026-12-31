"""Comp work in Copernicus.

- shockwave_haze: a shock ring running out from the blast and heat haze over
  the fire, as a warp field applied to the plate. The field is its own output,
  so it can bend other layers the same way.
- finish: one finishing network for a whole film, with per-shot changes. Every
  stage has a strength and at 0 passes the picture through bit for bit.
"""

from __future__ import annotations

import json
import os
import re

import hou

from . import common
from .film import frame_pattern, on_disk
from .transitions import _write_png


def _numbers(path: str) -> list:
    """The frames on disk of a path with $F4 in it; [] for one still picture."""
    return on_disk(frame_pattern(path.replace("$HIP", hou.getenv("HIP") or "")))


def _picture(path: str, stand_in: str) -> str:
    if path:
        # Everybody's frame marks: shot.####.exr, shot.%04d.exr, shot.$F4.exr.
        path = re.sub(r"#+", lambda m: f"$F{len(m.group())}", path.replace("\\", "/"))
        path = re.sub(r"%0(\d)d", r"$F\1", path)
        if not _numbers(path) and not os.path.isfile(hou.expandString(path)):
            raise hou.OperationFailed(f"No picture at {path}")
        return path
    out = common.scene_folder("tex") + f"/standin_{stand_in}.png"
    rows = []
    for y in range(360):
        row = []
        for x in range(640):
            line = x % 40 < 2 or y % 40 < 2
            glow = max(0.0, 1.0 - ((x - 320) ** 2 + (y - 250) ** 2) ** 0.5 / 120.0)
            row.extend((int(min(30 + 180 * line + 255 * glow, 255)),
                        int(min(34 + 180 * line + 150 * glow, 255)),
                        int(min(44 + 180 * line + 40 * glow, 255))))
        rows.append(row)
    _write_png(out, 640, 360, rows)
    return out


def _on_the_plate(plate: str) -> list:
    """The plate's frames, with the playbar on one of them: elsewhere the file
    node has no picture to take the size from."""
    frames = _numbers(plate)
    if frames and hou.intFrame() not in frames:
        hou.setFrame(frames[0])
    return frames or [1]


def _network(name: str):
    net = hou.node("/obj").createNode("copnet", name)
    for child in net.children():
        child.destroy()
    return net


def _read(net, name: str, path: str):
    node = net.createNode("file", name)
    node.parm("filename").set(path)
    node.parm("addaovs").pressButton()
    return node


def _match_resolution(net, node) -> int:
    """Give generated layers the plate's size. Returns its channel count."""
    node.cook(force=True)
    layer = node.layer()
    width, height = layer.bufferResolution()
    net.parm("setres").set(1)
    net.parm("res1").set(width)
    net.parm("res2").set(height)
    return layer.channelCount()


def _writer(net, name: str, source, picture: str):
    node = net.createNode("rop_image", f"write_{name}")
    node.setInput(0, source)
    if node.parm("copoutput"):
        node.parm("copoutput").set(picture)
    return node


# -------------------------------------------------------------- warp field
WARP = r'''// @P is the picture: x runs -1 to 1 across it, y the same units.
vector2 from_centre = set(@P.x - ch("cx"), @P.y - ch("cy"));
float d = length(from_centre);
float age = (@Frame - ch("start")) / ch("fps");
vector2 shift = 0;
if (age > 0) {
    float radius = ch("speed") * age * exp(-age * ch("slowing"));
    float s = (d - radius) / ch("thickness");
    // Pushed out on the compressed front, pulled back in the thin air behind.
    float profile = s * exp(-s * s) * -2.33;
    float strength = ch("shock") * exp(-age / ch("lasts")) * min(1.0, 0.25 / max(radius, 0.05));
    if (d > 1e-5) shift += from_centre / d * profile * strength;
}
// Heat haze: rising, finer near the fire, only above it.
vector2 rel = set((@P.x - ch("hx")) / ch("hw"), (@P.y - ch("hy")) / ch("hh"));
float mask = max(0.0, 1.0 - length(rel));
if (mask > 0) {
    vector q = set(@P.x * ch("detail"), @P.y * ch("detail") - @Frame / ch("fps") * ch("rise"),
                   @Frame / ch("fps") * 1.3);
    shift += set(noise(q) - 0.5, noise(q + 11.7) - 0.5) * ch("haze") * mask * mask;
}
@C = shift;
'''


def shockwave_haze(plate: str = "", start: int = 1, centre: tuple = (0.0, -0.2),
                   shock: float = 0.03, haze: float = 0.02,
                   name: str = "shockwave_haze") -> dict:
    net = _network(name)
    plate = _picture(plate, "plate")
    on_disk_frames = _on_the_plate(plate)
    start = max(start, on_disk_frames[0])
    last = min(start + 36, on_disk_frames[-1]) if len(on_disk_frames) > 1 else start + 36
    picture = _read(net, "plate", plate)
    _match_resolution(net, picture)
    blank = net.createNode("constant", "no_shift")
    blank.parm("signature").set("f2")
    field = net.createNode("wrangle", "warp_field")
    field.parm("type1").set("vector2")
    field.setInput(0, blank)
    common.controls(field, "Shock", [
        ("start", "Blast Frame", float(start), 1.0, 500.0),
        ("cx", "Centre X", float(centre[0]), -1.0, 1.0),
        ("cy", "Centre Y", float(centre[1]), -0.6, 0.6),
        ("shock", "Shock Strength", float(shock), 0.0, 0.15),
        ("speed", "Front Speed", 2.4, 0.1, 8.0),
        ("slowing", "Slowing", 0.35, 0.0, 2.0),
        ("thickness", "Front Width", 0.05, 0.005, 0.3),
        ("lasts", "Fades Over (s)", 0.6, 0.05, 3.0),
        ("fps", "FPS", float(hou.fps()), 1.0, 120.0)])
    common.controls(field, "Heat Haze", [
        ("haze", "Haze Strength", float(haze), 0.0, 0.1),
        ("hx", "Fire X", float(centre[0]), -1.0, 1.0),
        ("hy", "Fire Y", float(centre[1]) + 0.2, -0.6, 0.8),
        ("hw", "Haze Width", 0.35, 0.05, 1.0),
        ("hh", "Haze Height", 0.45, 0.05, 1.0),
        ("detail", "Haze Detail", 14.0, 2.0, 40.0),
        ("rise", "Haze Rise", 6.0, 0.0, 20.0)])
    field.parm("vexsnippet").set(WARP)
    bent = net.createNode("distort", "bend_plate")
    bent.setInput(0, picture)
    bent.setInput(1, field)
    bent.parm("dirtype").set("coord")
    bent.parm("scale").set(1.0)
    out = net.createNode("null", "OUT")
    out.setInput(0, bent)
    writer = _writer(net, "picture", out, "$HIP/render/%s.$F4.exr" % name)
    _writer(net, "field", field, "$HIP/render/%s_field.$F4.exr" % name)
    out.setDisplayFlag(True)
    net.layoutChildren()
    return {"geo_path": net.path(), "controls": field.path(), "output": out.path(),
            "frames": [start, last], "render_node": writer.path(),
            "best_frame": min(start + 6, last),
            "check": "scrub from the blast frame; the warp field has its own writer"}


# ------------------------------------------------------------------ finish
def _with_shots(key: str, base: str) -> str:
    """A Python expression: the control, plus the shot table's value for this frame."""
    return f'''import json
c = hou.node("{base}")
value = c.evalParm("{key}")
for shot in json.loads(c.evalParm("shots") or "[]"):
    if shot.get("from", 0) <= hou.frame() <= shot.get("to", 0):
        value += shot.get("{key}", 0.0)
return value'''


def _gate(net, name: str, before, stage, control: str):
    """*stage* only when its control is not zero: 0 is the old picture exactly."""
    switch = net.createNode("switch", f"{name}_on")
    switch.setInput(0, before)
    switch.setInput(1, stage)
    switch.parm("input").setExpression(f'ch("../controls/{control}") != 0 || '
                                       f'strlen(chs("../controls/shots")) > 2',
                                       hou.exprLanguage.Hscript)
    return switch


GRAIN = r'''float lum = max(0.0, 0.2126 * @C.r + 0.7152 * @C.g + 0.0722 * @C.b);
// Strongest in the mid tones, like film.
float amount = ch("../controls/grain") * 0.06 * sqrt(min(lum, 1.0)) * (1.0 - 0.6 * min(lum, 1.0));
float n = rand(set(floor(@P.x * 960), floor(@P.y * 960), @Frame)) +
          rand(set(floor(@P.y * 960), @Frame, floor(@P.x * 960))) - 1.0;
@C.r += n * amount;
@C.g += n * amount;
@C.b += n * amount;
'''

HAZE_MASK = r'''float depth = @C.r;
if (chi("has_coverage")) {
    // Divided by coverage first, or soft edges read as near.
    float cover = @C.a;
    if (cover > 1e-4) depth /= min(cover, 1.0);
    else depth = 0;
}
if (depth <= 0) depth = ch("far");  // nothing there: the far air
float amount = clamp((depth - ch("near")) / max(ch("far") - ch("near"), 1e-4), 0.0, 1.0)
               * ch("../controls/haze");
@C = set(amount, amount, amount, amount);
'''


def finish(plate: str = "", depth: str = "", shots: str = "", exposure: float = 0.0,
           warm: float = 0.0, haze: float = 0.0, glow: float = 0.25,
           halation: float = 0.15, aberration: float = 0.15, vignette: float = 0.3,
           grain: float = 0.35, name: str = "finish") -> dict:
    if shots:
        table = json.loads(shots) if isinstance(shots, str) else shots
        for shot in table:
            if "from" not in shot or "to" not in shot:
                raise ValueError("Every shot needs from and to frames.")
        shots = json.dumps(table)
    net = _network(name)
    plate = _picture(plate, "plate")
    frames = _on_the_plate(plate)
    picture = _read(net, "plate", plate)
    _match_resolution(net, picture)
    holder = net.createNode("null", "controls")
    common.controls(holder, "Finish", [
        ("exposure", "Exposure (stops)", float(exposure), -3.0, 3.0),
        ("warm", "Warm / Cool", float(warm), -1.0, 1.0),
        ("haze", "Haze by Depth", float(haze), 0.0, 1.0),
        ("glow", "Glow", float(glow), 0.0, 1.0),
        ("halation", "Halation", float(halation), 0.0, 1.0),
        ("aberration", "Chromatic Aberration", float(aberration), 0.0, 1.0),
        ("vignette", "Vignette", float(vignette), 0.0, 1.0),
        ("grain", "Grain", float(grain), 0.0, 1.0),
        ("shots", 'Shot Table [{"from":1,"to":48,"exposure":0.3}]', shots or "[]", 0, 0)])
    base = holder.path()

    grade = net.createNode("colorcorrect", "grade")
    grade.setInput(0, picture)
    for channel, tilt in (("r", 0.5), ("g", 0.0), ("b", -0.5)):
        grade.parm(f"master_mult{channel}").setExpression(
            _with_shots("exposure", base).replace("return value", "")
            + "stops = value\n"
            + _with_shots("warm", base).replace("import json\n", "").replace("return value", "")
            + f"return 2.0 ** stops * (1.0 + {tilt} * value)", hou.exprLanguage.Python)
    last = _gate(net, "grade", picture, grade, "exposure")
    last.parm("input").setExpression('ch("../controls/exposure") != 0 || ch("../controls/warm") != 0'
                                     ' || strlen(chs("../controls/shots")) > 2')

    if depth:
        layer = _read(net, "depth", depth)
        mask = net.createNode("wrangle", "haze_mask")
        mask.setInput(0, layer)
        layer.cook(force=True)
        common.controls(mask, "Depth", [
            ("near", "Haze Starts (m)", 4.0, 0.0, 100.0),
            ("far", "Full Haze (m)", 40.0, 1.0, 1000.0),
            ("has_coverage", "Depth Has Coverage in Alpha",
             layer.layer().channelCount() == 4, 0, 1)])
        mask.parm("vexsnippet").set(HAZE_MASK)
        air = net.createNode("constant", "haze_colour")
        air.parm("signature").set("f4")
        for parm, value in zip(("f4r", "f4g", "f4b", "f4a"), (0.16, 0.18, 0.22, 1.0)):
            air.parm(parm).set(value)
        single = net.createNode("mono", "haze_amount")
        single.setInput(0, mask)
        mixed = net.createNode("blend", "haze")
        mixed.setInput(0, last)
        mixed.setInput(1, air)
        mixed.setInput(2, single)
        last = _gate(net, "haze", last, mixed, "haze")

    def stage(label, kind, control, values):
        node = net.createNode(kind, label)
        node.setInput(0, last)
        for parm, expression in values.items():
            if isinstance(expression, str) and ("return" in expression or "ch(" in expression):
                language = (hou.exprLanguage.Python if "return" in expression
                            else hou.exprLanguage.Hscript)
                node.parm(parm).setExpression(expression, language)
            else:
                node.parm(parm).set(expression)
        return _gate(net, label, last, node, control)

    last = stage("glow", "glow", "glow", {
        "threshold": 0.8, "bright": _with_shots("glow", base).replace("return value", "return value * 2.0"),
        "size": 0.04})
    last = stage("halation", "glow", "halation", {
        "threshold": 0.9, "size": 0.012,
        "bright": _with_shots("halation", base).replace("return value", "return value * 1.5"),
        "gaintintr": 1.0, "gaintintg": 0.25, "gaintintb": 0.08})
    last = stage("lens_colour", "chromaticaberration", "aberration", {
        "overallscale": _with_shots("aberration", base).replace("return value",
                                                                 "return value * 0.06")})
    last = stage("vignette", "vignette", "vignette", {
        "bright": _with_shots("vignette", base).replace("return value",
                                                        "return 1.0 - 0.7 * value")})
    noisy = net.createNode("wrangle", "grain")
    noisy.setInput(0, last)
    noisy.parm("vexsnippet").set(GRAIN)
    last = _gate(net, "grain", last, noisy, "grain")
    out = net.createNode("null", "OUT")
    out.setInput(0, last)
    writer = _writer(net, "finished", out, "$HIP/render/%s.$F4.exr" % name)
    out.setDisplayFlag(True)
    net.layoutChildren()
    return {"geo_path": net.path(), "controls": holder.path(), "output": out.path(),
            "frames": [frames[0], frames[-1]], "render_node": writer.path(),
            "check": "with every strength at 0 the picture is unchanged; "
                     "give depth= for haze"}
