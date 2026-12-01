"""Drive the real Copilot panel inside a running Houdini and print the turn.

Needs Houdini open (bridge on port 8100) and a signed-in Claude CLI.
Opens the panel in a floating window if it is not open yet.

    python tests/houdini_live.py build "Build a spiral staircase ..." [model]
    python tests/houdini_live.py ask "What does /obj/x do?" [model]
"""

from __future__ import annotations

import sys
import time

from houdini_rpc import execute

RELOAD = """
import importlib
import houdini_copilot
from houdini_copilot import (
    _tools, policy, runner, context, markdown, motion, history, checkpoint,
    attach, animate, panel)
for module in (_tools, policy, runner, context, markdown, motion, history,
               checkpoint, attach, animate, panel):
    importlib.reload(module)
for t in hou.ui.paneTabs():
    if (t.type() == hou.paneTabType.PythonPanel
            and t.activeInterface() is not None
            and t.activeInterface().name() == "houdini_copilot"):
        t.reloadActiveInterface()
"""

OPEN = """
iface = hou.pypanel.interfaceByName("houdini_copilot")
tabs = [t for t in hou.ui.paneTabs()
        if t.type() == hou.paneTabType.PythonPanel
        and t.activeInterface() is not None
        and t.activeInterface().name() == "houdini_copilot"]
if not tabs:
    tab = hou.ui.curDesktop().createFloatingPaneTab(
        hou.paneTabType.PythonPanel, size=(520, 760))
    tab.setActiveInterface(iface)
    tab.showToolbar(False)
    tabs = [tab]
hou.session._copilot_panel = tabs[0].activeInterfaceRootWidget()
"""

SEND = """
w = hou.session._copilot_panel
w.set_mode({mode!r})
saved_model, w.model = w.model, {model!r}
w.send({prompt!r})
w.model = saved_model
"""

ATTACH = """
w = hou.session._copilot_panel
w.set_mode({mode!r})
w.attach_files({files!r})
"""

ATTACH_STATE = """
w = hou.session._copilot_panel
states = [(a.label(), a.state, a.error) for a in w.attachments]
"""

STATE = """
w = hou.session._copilot_panel
state = {
    "running": w.busy,
    "status": w.status_label.text(),
    "items": [{k: v for k, v in i.items() if k != "html"} for i in w.items],
}
"""


ANIMATE_START = """
w = hou.session._copilot_panel
w.set_mode("animate")
page = w.animate_page
segments = {segments!r}
while len(page.rows) > 1:
    page.remove_segment(page.rows[-1])
page.rows[0].text.setText(segments[0][0])
page.rows[0].seconds.setValue(segments[0][1])
for text, seconds in segments[1:]:
    page.add_segment(text, seconds)
index = page.gpu.findData({gpu!r})
if index >= 0:
    page.gpu.setCurrentIndex(index)
page.generate()
started = [page.busy, page.gpu.currentText(), page.log_items[-1]]
"""

ANIMATE_STATE = """
w = hou.session._copilot_panel
page = w.animate_page
state = {"busy": page.busy, "status": page.status_text(),
         "log": page.log_items[-1], "import": page.last_import}
"""

ANIMATE_CHECK = """
page = hou.session._copilot_panel.animate_page
geo = hou.node(page.last_import)
out = geo.displayNode()
clip = geo.node("motion")
end = hou.playbar.playbackRange()[1]


def pose(frame):
    g = out.geometryAtFrame(frame)
    pos = {p.attribValue("name"): p.position() for p in g.points()}
    bb = g.boundingBox()
    return {"frame": frame, "height": round(bb.sizevec()[1], 3),
            "hips": [round(v, 2) for v in pos["Hips"]],
            "points": len(pos)}


check = {"node": geo.path(), "bvh": clip.parm("bvhfile").eval(),
         "scale": clip.parm("scale").eval(),
         "errors": [e for c in geo.children() for e in c.errors()],
         "playback_range": [hou.playbar.playbackRange()[0], end],
         "start": pose(1), "middle": pose(int(end / 2)), "end": pose(int(end))}
"""


def animate() -> None:
    """houdini_live.py animate "walk forward; turn and wave" 4 3 [gpu]"""
    texts = [t.strip() for t in sys.argv[2].split(";") if t.strip()]
    numbers = sys.argv[3:]
    seconds = [float(n) for n in numbers[:len(texts)]]
    gpu = numbers[len(texts)] if len(numbers) > len(texts) else "1"
    py(OPEN)
    print("started:", py(ANIMATE_START.format(
        segments=list(zip(texts, seconds)), gpu=gpu), "started"), flush=True)
    began = time.time()
    while True:
        time.sleep(5)
        state = py(ANIMATE_STATE, "state")
        if not state["busy"]:
            break
        if time.time() - began > 600:
            raise SystemExit("timed out after 10 minutes")
    print(f"finished in {time.time() - began:.0f}s")
    print("page says:", state["log"])
    if state["import"]:
        import json
        print(json.dumps(py(ANIMATE_CHECK, "check"), indent=1))


def py(code: str, expression: str | None = None):
    params = {"code": code}
    if expression:
        params["return_expression"] = expression
    reply = execute("code.execute_python", params)
    if reply.get("status") != "success":
        raise SystemExit(f"Houdini error: {reply}")
    return reply["data"].get("return_value")


def main() -> None:
    if sys.argv[1] == "reload":  # pick up edited panel code without a restart
        py(RELOAD)
        py(OPEN)
        print("reloaded")
        return
    if sys.argv[1] == "animate":
        animate()
        return
    mode, prompt = sys.argv[1], sys.argv[2]
    model = sys.argv[3] if len(sys.argv) > 3 else ""
    files = sys.argv[4:]                 # optional reference attachments
    py(OPEN)
    if files:
        py(ATTACH.format(mode=mode, files=files))
        deadline = time.time() + 240
        while True:
            states = py(ATTACH_STATE, "states")
            if all(state != "pending" for _label, state, _error in states):
                break
            if time.time() > deadline:
                raise SystemExit(f"attachments not ready: {states}")
            time.sleep(2)
        print("attached:", states, flush=True)
    before = len(py(STATE, "state")["items"])
    py(SEND.format(mode=mode, model=model, prompt=prompt))
    shown = before
    started = time.time()
    while True:
        time.sleep(3)
        state = py(STATE, "state")
        items = state["items"]
        settled = items if not state["running"] else items[:-1]
        for item in settled[shown:]:
            if item["kind"] == "tool":
                line = f"  [{item['state']:5}] {item['name']}  {item.get('detail', '')}"
                if item.get("error"):
                    line += f"\n          {item['error']}"
            elif item["kind"] == "revert":
                line = f"\nREVERT #{item['id']} [{item['state']}]: {item['text']}"
            else:
                line = f"\n{item['kind'].upper()}: {item['text']}"
            print(line, flush=True)
        shown = max(shown, len(settled))
        if not state["running"]:
            break
        if time.time() - started > 900:
            raise SystemExit("timed out after 15 minutes")
    print(f"\n-- finished in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
