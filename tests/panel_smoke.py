"""Drives the real panel with a scripted Claude CLI and saves screenshots.

No Houdini licence and no Claude sign-in needed. Nothing appears on screen.

    <python with PySide6> tests/panel_smoke.py <output_dir>

Under Houdini's own Python, pass HFS so Qt's DLLs can be found:
    set HFS=C:/Program Files/Side Effects Software/Houdini 22.0.508
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()).resolve()
OUT.mkdir(parents=True, exist_ok=True)

hfs = os.environ.get("HFS")
if hfs:
    os.add_dll_directory(str(Path(hfs) / "bin"))
    version = f"python{sys.version_info.major}{sys.version_info.minor}"
    sys.path.insert(0, str(Path(hfs) / version / "lib" / "site-packages-forced"))

LOG = OUT / "fake_claude.log"
LOG.unlink(missing_ok=True)
import shutil  # noqa: E402

shutil.rmtree(OUT / "home", ignore_errors=True)   # no chats from earlier runs
os.environ["HOUDINI_COPILOT_HOME"] = str(OUT / "home")
os.environ["HOUDINI_COPILOT_CLAUDE"] = json.dumps(
    [sys.executable, str(ROOT / "tests" / "fake_claude.py")])
os.environ["FAKE_CLAUDE_LOG"] = str(LOG)
os.environ["PYTHONHOME"] = "must-not-leak"

sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from houdini_copilot import panel as panel_module  # noqa: E402
from houdini_copilot import policy  # noqa: E402

app = QtWidgets.QApplication([])
app.setStyle("Fusion")
palette = QtGui.QPalette()
for role, color in (
    (QtGui.QPalette.Window, "#3a3a3a"), (QtGui.QPalette.WindowText, "#cccccc"),
    (QtGui.QPalette.Base, "#2b2b2b"), (QtGui.QPalette.Text, "#cccccc"),
    (QtGui.QPalette.Button, "#464646"), (QtGui.QPalette.ButtonText, "#cccccc"),
    (QtGui.QPalette.PlaceholderText, "#808080"),
):
    palette.setColor(role, QtGui.QColor(color))
app.setPalette(palette)

panel = panel_module.create()
panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
panel.resize(520, 760)
panel.show()


def pump(seconds: float = 0.2) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_idle(timeout: float = 30.0) -> None:
    end = time.time() + timeout
    pump(0.1)
    while panel.proc is not None:
        assert time.time() < end, "turn did not finish"
        pump(0.05)
    pump(0.2)


def shot(name: str) -> None:
    pump(0.15)
    panel.grab().save(str(OUT / f"{name}.png"))


def kinds() -> list[str]:
    return [item["kind"] for item in panel.items]


# 1. Intro screens for both modes.
panel.set_mode(policy.ASK)
shot("1_ask_intro")
panel.set_mode(policy.BUILD)
shot("2_build_intro")

# 2. A Build turn with a failed step that gets repaired.
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
panel.input.setPlainText("Build a spiral staircase with step count and height controls.")
panel.send()
assert panel.proc is not None and panel.send_button.text() == "Stop"
pump(0.5)
shot("3_build_running")
wait_idle()
shot("4_build_done")
assert kinds() == ["user", "assistant", "tool", "tool", "tool", "tool", "tool",
                   "assistant", "note"], kinds()
states = [i["state"] for i in panel.items if i["kind"] == "tool"]
assert states == ["ok", "ok", "error", "ok", "ok"], states
assert panel.session_live and panel.send_button.text() == "Send"
assert panel.input.toPlainText() == ""
# Auto, the choice until the user picks a model, ran an ordinary build on
# the standard model and says so.
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert call["argv"][call["argv"].index("--model") + 1] == "sonnet", call["argv"]
assert panel.model_button.text() == "Claude · Auto (Sonnet)", panel.model_button.text()
assert panel.items[-1]["text"].startswith("Sonnet"), panel.items[-1]["text"]
assert panel._route == {"tier": 1, "at": panel._route["at"], "failed": False}

# 3. A follow-up in Ask mode resumes the same conversation.
os.environ["FAKE_CLAUDE_SCRIPT"] = "ask"
panel.set_mode(policy.ASK)
panel.input.setPlainText("What does mountain1 do?")
panel.send()
wait_idle()
# A quick question drops to the light model, in the same conversation.
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert call["argv"][call["argv"].index("--model") + 1] == "haiku", call["argv"]
assert "--resume" in call["argv"]
assert panel.model_button.text() == "Claude · Auto (Haiku)", panel.model_button.text()
bar = panel.view.verticalScrollBar()
bar.setValue(bar.maximum())
shot("5_ask_answer")

# 3b. Teach: read-only tools, and Hint / Show answer appear once it replied.
panel.new_chat()
panel.set_mode(policy.TEACH)
pump(0.1)
shot("5b_teach_intro")
assert panel.hint_button.isVisible() and not panel.hint_button.isEnabled()
os.environ["FAKE_CLAUDE_SCRIPT"] = "teach"
panel.input.setPlainText("How do I copy boxes onto points with random sizes?")
panel.send()
wait_idle()
panel._on_tick()
assert panel.hint_button.isEnabled() and panel.answer_button.isEnabled()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert call["prompt"].startswith("[context]\nmode: TEACH"), call["prompt"][:80]
allowed = call["argv"][call["argv"].index("--allowedTools") + 1]
assert "build_network" not in allowed and "get_node_info" in allowed
panel.hint_button.click()
wait_idle()
assert [i["text"] for i in panel.items if i["kind"] == "user"][-1] == \
    panel_module.HINT_PROMPT
shot("5c_teach_hint")
panel.set_mode(policy.ASK)
pump(0.1)
assert not panel.hint_button.isVisible()

# 3c. Teach project: a plan, a progress line, and Next step / Help buttons.
panel.new_chat()
panel.set_mode(policy.TEACH)
os.environ["FAKE_CLAUDE_SCRIPT"] = "plan"
panel.input.setPlainText("I want to make an explosion in the woods.")
panel.send()
wait_idle()
panel._on_tick()
assert panel.plan_label.isVisible() and panel.next_button.isVisible()
assert panel.plan_label.text() == "Step 1 of 4  ·  Block the scene", panel.plan_label.text()
assert panel.hint_button.text() == "Help" and panel.next_button.text() == "Next step"
shot("5d_teach_plan")
os.environ["FAKE_CLAUDE_SCRIPT"] = "step"
panel.next_button.click()
wait_idle()
panel._on_tick()
sent = [i["text"] for i in panel.items if i["kind"] == "user"][-1]
assert sent.startswith("I finished step 1: Block the scene"), sent
assert panel.plan_label.text() == "Step 2 of 4  ·  Source the burst", panel.plan_label.text()
bar = panel.view.verticalScrollBar()
bar.setValue(bar.maximum())
shot("5e_teach_step2")
panel.hint_button.click()
wait_idle()
assert [i["text"] for i in panel.items if i["kind"] == "user"][-1] == \
    panel_module.teach.HELP_PROMPT
panel.set_mode(policy.ASK)
pump(0.1)
panel._on_tick()
assert not panel.plan_label.isVisible() and not panel.next_button.isVisible()

# 3d. Build asks before a large build; quick actions; usage in the notes.
from houdini_copilot import providers as _providers  # noqa: E402

panel.new_chat()
panel.set_mode(policy.BUILD)
os.environ["FAKE_CLAUDE_SCRIPT"] = "ready"
panel.input.setPlainText("Build an explosion in the woods.")
panel.send()
wait_idle()
panel._on_tick()
assert panel.approve_button.isVisible() and not panel.next_button.isVisible()
note = [i for i in panel.items if i["kind"] == "note"][-1]
assert note["tokens"] == 1400 and "1.4k tokens" in note["text"], note
assert note["cost"] == 0 and "$" not in note["text"]     # a Claude account is not billed per use
panel.status_label.setText("")
panel._on_tick()
assert "this chat: 1.4k tokens" in panel.status_label.text(), panel.status_label.text()
shot("5f_build_plan_approval")
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
panel.approve_button.click()
wait_idle()
panel._on_tick()
assert not panel.approve_button.isVisible()
assert [i["text"] for i in panel.items if i["kind"] == "user"][-1] == "Approved. Build it."
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "build_network" in call["argv"][call["argv"].index("--allowedTools") + 1]

# "Always ask first": the first Build turn gets read-only tools, the approved one all.
config = _providers.load()
config["approve_builds"] = True
_providers.save(config)
panel.apply_settings()
panel.new_chat()
os.environ["FAKE_CLAUDE_SCRIPT"] = "ready"
panel.input.setPlainText("Add a box.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
allowed = call["argv"][call["argv"].index("--allowedTools") + 1]
assert "build_network" not in allowed and "get_node_info" in allowed
assert "approval: required" in call["prompt"] and "mode: BUILD" in call["prompt"]
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
panel._on_tick()
panel.approve_button.click()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "build_network" in call["argv"][call["argv"].index("--allowedTools") + 1]
assert "approval: required" not in call["prompt"]
# Anything but a plain go-ahead keeps the scene locked.
panel.new_chat()
os.environ["FAKE_CLAUDE_SCRIPT"] = "ready"
panel.input.setPlainText("Add a box.")
panel.send()
wait_idle()
panel.input.setPlainText("No, don't touch my nodes. Just explain it.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "build_network" not in call["argv"][call["argv"].index("--allowedTools") + 1]
assert "approval: required" in call["prompt"]
config["approve_builds"] = False
_providers.save(config)
panel.apply_settings()

# Quick actions follow the mode and send ready-made requests.
panel.new_chat()
panel._fill_actions_menu()
labels = [a.text() for a in panel.actions_menu.actions()]
assert labels == ["Fix my scene", "Make 3 variations", "Save selection as an HDA",
                  "Light and render it"], labels
assert not panel.actions_menu.actions()[2].isEnabled()      # nothing is selected
panel.actions_button.showMenu() if False else None
panel.set_mode(policy.TEACH)
panel._fill_actions_menu()
labels = [a.text() for a in panel.actions_menu.actions()]
assert labels[:2] == ["Walk me through this scene", "Give me an exercise"], labels
os.environ["FAKE_CLAUDE_SCRIPT"] = "plan"
panel.actions_menu.actions()[1].trigger()
wait_idle()
assert panel.items[0]["text"] == "Give me an exercise that fits my level."
assert panel.mic_button.isVisible() == (sys.platform == "win32")

# The learner profile fills as the mentor accepts steps, and is sent to Teach.
from houdini_copilot import profile as _profile  # noqa: E402

_profile.reset()
for round_number in range(2):
    panel.new_chat()
    os.environ["FAKE_CLAUDE_SCRIPT"] = "plan"
    panel.input.setPlainText("I want to make an explosion in the woods.")
    panel.send()
    wait_idle()
    os.environ["FAKE_CLAUDE_SCRIPT"] = "step"
    panel._on_tick()
    panel.next_button.click()
    wait_idle()
learner = _profile.summary()
assert learner.startswith("[learner]") and "copy to points" in learner, learner
panel.new_chat()
os.environ["FAKE_CLAUDE_SCRIPT"] = "plan"
panel.input.setPlainText("Another project.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "[learner]" in call["prompt"] and "copy to points" in call["prompt"]
_profile.reset()
panel.set_mode(policy.ASK)

# 3e. This computer's limits go with every Build message; own tools with
#     a description are offered, and the Settings dialogs open.
from houdini_copilot import hardware as _hardware  # noqa: E402
from houdini_copilot import mytools as _mytools  # noqa: E402
from houdini_copilot import mytools_dialog as _mytools_dialog  # noqa: E402

_mytools.set_knowledge(
    "Dop/acme::erode::1.0", "Acme Erode",
    "Erodes the edges of pyro smoke. Wire it after the solver; strength 0.3.")
panel.new_chat()
panel.set_mode(policy.BUILD)
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
panel.input.setPlainText("Set up a smoke sim.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "[hardware]" in call["prompt"] and "never above" in call["prompt"], call["prompt"][:400]
system = call["argv"][call["argv"].index("--system-prompt") + 1]
assert "## The user's own tools" in system and "Acme Erode" in system
assert "Stay inside this computer" in system
assert "[playbooks]" not in call["prompt"]           # too short to need a reading list
# A request that clearly needs a playbook names it, once per conversation.
panel.input.setPlainText("Set up a pyro smoke simulation rising from a sphere at the origin.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "[playbooks] pyro:" in call["prompt"], call["prompt"][-400:]
assert call["prompt"].index("[hardware]") < call["prompt"].index("[playbooks]")
panel.input.setPlainText("Now make the pyro smoke simulation rise twice as fast as before.")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "[playbooks]" not in call["prompt"], call["prompt"][-400:]
panel.set_mode(policy.ASK)
panel.new_chat()
os.environ["FAKE_CLAUDE_SCRIPT"] = "ask"
panel.input.setPlainText("What does mountain1 do?")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert "[hardware]" not in call["prompt"]            # only Build sizes simulations

tools_dialog = _mytools_dialog.MyToolsDialog(panel._colors(), panel)
tools_dialog.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
tools_dialog.show()
pump(0.1)
assert tools_dialog.list.count() == 1 and tools_dialog.state.text() == _mytools_dialog.USED
tools_dialog.grab().save(str(OUT / "5g_my_tools.png"))
tools_dialog.editor.setPlainText("too short")
assert tools_dialog.state.text() == _mytools_dialog.UNUSED
tools_dialog._save()
tools_dialog.deleteLater()
assert _mytools.described() == {}                      # a stub description is not enough
_mytools.save({})

# Asset libraries: a folder is listed by file name and Copilot is told of it.
from houdini_copilot import assetlibs as _assetlibs  # noqa: E402
from houdini_copilot import assetlibs_dialog as _assetlibs_dialog  # noqa: E402

asset_root = OUT / "home" / "Nature Pack"
for rel in ("oak/oak_tree_01.fbx", "oak/oak_tree_02.fbx", "pine/PineTall03.usd"):
    (asset_root / rel).parent.mkdir(parents=True, exist_ok=True)
    (asset_root / rel).write_bytes(b"x")
assets_dialog = _assetlibs_dialog.AssetLibrariesDialog(panel._colors(), panel)
assets_dialog.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
assets_dialog.show()
pump(0.1)
assert assets_dialog.list.count() == 0 and not assets_dialog.rescan_button.isEnabled()
assets_dialog._scan(str(asset_root))
for _ in range(100):
    pump(0.05)
    if assets_dialog._thread is None:
        break
assert assets_dialog.list.count() == 1, assets_dialog.status.text()
assert "3 assets listed" in assets_dialog.status.text(), assets_dialog.status.text()
assets_dialog.notes.setPlainText("Centimetres: scale by 0.01.")
assets_dialog.grab().save(str(OUT / "5h_asset_libraries.png"))
assets_dialog.accept()
assets_dialog.deleteLater()
(asset_lib,) = _assetlibs.load().values()
assert asset_lib["notes"] == "Centimetres: scale by 0.01." and asset_lib["count"] == 3
os.environ["FAKE_CLAUDE_SCRIPT"] = "ask"
panel.input.setPlainText("Which trees do I have?")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
system = call["argv"][call["argv"].index("--system-prompt") + 1]
assert "## The user's asset libraries" in system and "Nature Pack: 3 assets" in system
assert str(asset_root.parent.name) + "/Nature Pack" not in system.replace("\\", "/")
allowed = call["argv"][call["argv"].index("--allowedTools") + 1]
assert "mcp__library__find_assets" in allowed, allowed
for _lib_id in list(_assetlibs.load()):
    _assetlibs.remove(_lib_id)
panel.new_chat()

# One click in the message box, or anywhere in the composer, is enough to type.
_claimed = []
_take = panel.input.take_focus
panel.input.take_focus = lambda: (_claimed.append(1), _take())[1]
panel.new_button.setFocus()
for _target in (panel.input.viewport(), panel.composer):
    _claimed.clear()
    for _kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
        _point = QtCore.QPointF(5, 5)
        QtWidgets.QApplication.sendEvent(_target, QtGui.QMouseEvent(
            _kind, _point, _target.mapToGlobal(_point.toPoint()),
            QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
    pump(0.05)
    assert _claimed, _target
del panel.input.take_focus
assert "simulation" in _hardware.report().lower()

# The memory watchdog stops a Build turn and says why.
panel.new_chat()
panel.set_mode(policy.BUILD)
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
os.environ["FAKE_CLAUDE_DELAY"] = "0.4"
panel.input.setPlainText("Build a huge sim.")
panel.send()
pump(0.6)
assert panel.proc is not None and panel._watchdog is not None
_real_interrupt = _hardware.interrupt_cook
_hardware.interrupt_cook = lambda: False               # never press a key in a test
panel._on_memory_critical()
_hardware.interrupt_cook = _real_interrupt
wait_idle()
assert panel._watchdog is None
assert panel.items[-1]["kind"] == "error" and "run out of memory" in panel.items[-1]["text"]
shot("5h_memory_stop")
os.environ["FAKE_CLAUDE_DELAY"] = "0.01"
panel.set_mode(policy.ASK)

# 4. A signed-out CLI gives an actionable message, in a fresh chat.
panel.new_chat()
assert panel.items == [] and not panel.session_live
os.environ["FAKE_CLAUDE_SCRIPT"] = "signed_out"
panel.input.setPlainText("hello")
panel.send()
wait_idle()
shot("6_signed_out")
assert kinds() == ["user", "error"], kinds()
assert "claude auth login" in panel.items[-1]["text"]
assert not panel.session_live

# 4b. An account without the strongest models: Auto steps down, not up.
panel.new_chat()
panel.set_mode(policy.BUILD)
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
os.environ["FAKE_CLAUDE_NO_MODELS"] = "fable,opus"
for expected in ("fable", "opus", "sonnet"):
    panel.input.setPlainText("Model a house that looks real")
    panel.send()
    wait_idle()
    call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
    assert call["argv"][call["argv"].index("--model") + 1] == expected, call["argv"]
del os.environ["FAKE_CLAUDE_NO_MODELS"]
shot("6b_auto_steps_down")
notes = [i["text"] for i in panel.items if i["kind"] == "note"]
assert any("Fable is not available" in n and "Opus at most" in n for n in notes), notes
assert any("Opus is not available" in n and "Sonnet at most" in n for n in notes), notes
assert panel.session_live and panel.auto_ceiling == 1, panel.auto_ceiling
assert panel._load_settings()["auto_ceiling"] == 1
panel._set_claude_model("auto")          # picking Auto again tries them all
assert panel.auto_ceiling == 3
panel.new_chat()
panel.set_mode(policy.ASK)

# 4c. A note typed while a Build runs reaches it, without stopping it.
panel.new_chat()
panel.set_mode(policy.BUILD)
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
os.environ["FAKE_CLAUDE_HEAR"] = "1"
panel.input.setPlainText("Build a slow thing.")
panel.send()
pump(1.0)
assert panel.proc is not None and panel.send_button.text() == "Stop"
panel.input.setPlainText("make it blue")
pump(0.2)
assert panel.send_button.text() == "Add note", panel.send_button.text()
panel.send_button.click()
assert panel.input.toPlainText() == "" and panel.send_button.text() == "Stop"
wait_idle()
del os.environ["FAKE_CLAUDE_HEAR"]
heard = [json.loads(line) for line in LOG.read_text("utf-8").splitlines()]
assert heard[-1] == {"note": "A note from me while you work: make it blue"}, heard[-1]
assert [i["text"] for i in panel.items if i["kind"] == "user"] == [
    "Build a slow thing.", "make it blue"], kinds()
assert panel.items[-1]["kind"] != "error", panel.items[-1]
panel.new_chat()
panel.set_mode(policy.ASK)

# 5. Stop kills a running turn.
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
os.environ["FAKE_CLAUDE_DELAY"] = "0.5"
panel.new_chat()
panel.input.setPlainText("Build something slow.")
panel.send()
pump(1.5)
panel.stop()
wait_idle()
assert panel.items[-1] == {"kind": "note", "text": "Stopped."}, panel.items[-1]
assert all(i["state"] != "running" for i in panel.items if i["kind"] == "tool")

# 6. What the CLI was actually given.
calls = [json.loads(line) for line in LOG.read_text("utf-8").splitlines()]
first, second = calls[0], calls[1]
assert "--session-id" in first["argv"] and "--resume" not in first["argv"]
assert "--resume" in second["argv"] and "--session-id" not in second["argv"]
sid = first["argv"][first["argv"].index("--session-id") + 1]
assert second["argv"][second["argv"].index("--resume") + 1] == sid
assert first["prompt"].startswith("[context]\nmode: BUILD"), first["prompt"][:80]
assert second["prompt"].startswith("[context]\nmode: ASK")
assert first["prompt"].rstrip().endswith("height controls.")
allowed_ask = second["argv"][second["argv"].index("--allowedTools") + 1].split(",")
denied_ask = second["argv"][second["argv"].index("--disallowedTools") + 1].split(",")
# This Ask turn follows a Build turn, so it keeps the Build tool list (a list
# that shrinks reads to the model as a ban) and may call only the readers.
assert "mcp__houdini__create_node" not in denied_ask
assert "mcp__houdini__create_node" not in allowed_ask
assert "mcp__houdini__save_scene" in denied_ask
# A new chat has the rare tools unlisted from its first turn to its last.
for call in (first, second):
    denied = call["argv"][call["argv"].index("--disallowedTools") + 1].split(",")
    assert "mcp__houdini__cook_top_node" in denied
assert first["argv"][first["argv"].index("--tools") + 1] == ""
assert calls[2]["argv"][calls[2]["argv"].index("--session-id") + 1] != sid

# 7. Animate: text-to-motion with a stand-in generator.
KIMODO_LOG = OUT / "fake_kimodo.log"
KIMODO_LOG.unlink(missing_ok=True)
os.environ["FAKE_KIMODO_LOG"] = str(KIMODO_LOG)
os.environ["HOUDINI_COPILOT_MOTION_CMD"] = json.dumps(
    [sys.executable, str(ROOT / "tests" / "fake_kimodo.py")])
page = panel.animate_page


def wait_motion(timeout: float = 30.0) -> None:
    end = time.time() + timeout
    pump(0.1)
    while page.busy:
        assert time.time() < end, "motion did not finish"
        pump(0.05)
    pump(0.2)


panel.set_mode("animate")
assert panel.stack.currentIndex() == 1 and not panel.new_button.isVisible()
shot("7_animate_empty")
page.generate()                       # nothing typed yet
assert "at least one" in page.log_items[-1] and not page.busy

page.rows[0].text.setText("A person walks forward cautiously. Looks left")
page.rows[0].seconds.setValue(4.0)
page.add_segment("then stops and raises both hands", 2.5)
page.seed.setValue(1234)
page.steps.setValue(60)
page.generate()
assert page.busy and page.go_button.text() == "Stop"
assert not page.rows[0].text.isEnabled()
wait_motion()
shot("8_animate_done")
assert page.log_items[-1].startswith("**Done.** 16 joints, 195 frames at 30 fps (6.5 s)"), \
    page.log_items[-1]
assert page.go_button.text() == "Generate" and page.rows[0].text.isEnabled()

os.environ["FAKE_KIMODO_FAIL"] = "gated"
page.generate()
wait_motion()
shot("9_animate_gated")
assert "auth login" in page.log_items[-1], page.log_items[-1]  # path to hf varies
del os.environ["FAKE_KIMODO_FAIL"]

os.environ["FAKE_KIMODO_DELAY"] = "2"
page.generate()
pump(1.0)
page.stop()
wait_motion()
assert page.log_items[-1] == "Stopped."

run = json.loads(KIMODO_LOG.read_text("utf-8").splitlines()[0])
assert run["args"]["prompt"] == ("A person walks forward cautiously, Looks left. "
                                 "then stops and raises both hands."), run["args"]
assert run["args"]["duration"] == "4 2.5" and run["args"]["seed"] == 1234
assert run["args"]["diffusion_steps"] == 60 and run["args"]["bvh"] is True
assert run["env"]["TEXT_ENCODER_DEVICE"] == "cpu"
assert run["env"]["PYTHONHOME"] is None

# Going back keeps the chat mode that was active before.
panel.set_mode("ask")
assert panel.stack.currentIndex() == 0 and panel.new_button.isVisible()
assert panel.model_button.text().startswith("Claude · Auto"), panel.model_button.text()
# A model the user picks stays picked, and Auto is no longer in play.
panel._set_claude_model("opus")
assert panel.model_button.text() == "Claude · Opus", panel.model_button.text()
assert json.loads(panel._settings_path().read_text("utf-8"))["model_picked"] is True
# An exact version: offered under its family, shown by name, kept and sent.
panel._set_claude_model("claude-opus-5-6")
assert panel.model_button.text() == "Claude · Opus 5.6", panel.model_button.text()
panel._fill_model_menu()
panel._fill_model_menu()
app.processEvents()
families = {menu.menuAction().text(): menu for menu in panel._family_menus}
assert all(menu.menuAction() in panel.model_menu.actions()
           for menu in panel._family_menus)
assert list(families) == ["Fable", "Opus  ✓ Opus 5.6", "Sonnet", "Haiku"], list(families)
opus = families["Opus  ✓ Opus 5.6"].actions()
assert [a.text() for a in opus if a.isChecked()] == ["Opus 5.6"]
next(a for a in families["Sonnet"].actions() if a.text() == "Sonnet 5.6").trigger()
assert panel.model == "claude-sonnet-5-6"
assert panel._load_settings()["model"] == "claude-sonnet-5-6"
panel._set_claude_model("claude-opus-9")         # a version not listed yet
panel._fill_model_menu()
assert [a.text() for a in panel.model_menu.actions() if a.isChecked()] == ["claude-opus-9"]
os.environ.update(FAKE_CLAUDE_SCRIPT="ask", FAKE_CLAUDE_DELAY="0.01",
                  FAKE_CLAUDE_RAN_MODEL="claude-sonnet-5-6")
panel._set_claude_model("claude-sonnet-5-6")
panel.new_chat()
panel.input.setPlainText("What is this?")
panel.send()
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert call["argv"][call["argv"].index("--model") + 1] == "claude-sonnet-5-6"
assert any(i["kind"] == "note" and i["text"].startswith("Sonnet 5.6")
           for i in panel.items), panel.items
del os.environ["FAKE_CLAUDE_RAN_MODEL"]
panel.new_chat()
panel._set_claude_model("")
assert panel.model_button.text() == "Claude", panel.model_button.text()
assert panel._load_settings()["model"] == "" and panel._load_settings()["model_picked"]
panel._set_claude_model("auto")

# 8. References: an image and a text file go to the CLI as structured input.
from houdini_copilot import history, runner  # noqa: E402

picture = QtGui.QImage(2400, 1200, QtGui.QImage.Format_RGB32)
picture.fill(QtGui.QColor("#c8553d"))
picture.save(str(OUT / "reference.png"))
(OUT / "brief.md").write_text("Stairs must be 1.2 m wide.", encoding="utf-8")
(OUT / "home" / "notes.md").write_text("Always name the output null OUT.", encoding="utf-8")

os.environ["FAKE_CLAUDE_SCRIPT"] = "ask"
os.environ["FAKE_CLAUDE_DELAY"] = "0.01"
panel.new_chat()
panel.attach_files([str(OUT / "reference.png"), str(OUT / "brief.md"),
                    str(OUT / "unknown.xyz")])
assert len(panel.attachments) == 2
end = time.time() + 10
while any(a.state == "pending" for a in panel.attachments):
    assert time.time() < end, "attachments never became ready"
    pump(0.05)
pump(0.1)
assert [a.state for a in panel.attachments] == ["ready", "ready"]
assert panel.chips.isVisible() and panel.attachments[0].detail == "2400×1200"
panel.input.setPlainText("Match this colour.")
shot("10_attachments")
panel.send()
assert panel.attachments == [] and not panel.chips.isVisible()
wait_idle()
assert panel.items[0]["attachments"] == ["reference.png (2400×1200)", "brief.md"]
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
assert call["argv"][call["argv"].index("--input-format") + 1] == "stream-json"
assert "Always name the output null OUT." in \
    call["argv"][call["argv"].index("--system-prompt") + 1]
sent = json.loads(call["prompt"])["message"]["content"]
assert [b["type"] for b in sent] == ["text", "text", "image", "text"], \
    [b["type"] for b in sent]
assert sent[0]["text"].startswith("[context]") and sent[0]["text"].endswith("Match this colour.")
assert sent[2]["source"]["media_type"] in ("image/jpeg", "image/png")
assert 200 < len(sent[2]["source"]["data"]) < 400000    # scaled down from 2400 px
import base64  # noqa: E402
decoded = QtGui.QImage.fromData(base64.b64decode(sent[2]["source"]["data"]))
assert decoded.width() == 1568, decoded.width()         # a real, readable image
assert "Stairs must be 1.2 m wide." in sent[3]["text"]

# 9. A conversation the CLI has lost is continued in a fresh one.
os.environ["FAKE_CLAUDE_LOSE_RESUME"] = "1"
before = len(LOG.read_text("utf-8").splitlines())
panel.input.setPlainText("And the next step?")
panel.send()
wait_idle()
del os.environ["FAKE_CLAUDE_LOSE_RESUME"]
retries = [json.loads(l)["argv"] for l in LOG.read_text("utf-8").splitlines()[before:]]
assert len(retries) == 2 and "--resume" in retries[0] and "--session-id" in retries[1]
assert any(i["kind"] == "note" and "could not be resumed" in i["text"] for i in panel.items)
assert panel.items[-1]["kind"] == "note" and panel.session_live

# 10. History: the chat is saved, reopened by a new panel, and listed.
saved_items = [i["kind"] for i in panel.items]
saved_id = panel.chat_id
panel.new_chat()
assert panel.chat_id != saved_id and panel.items == []
listed = history.recent()
assert listed[0]["id"] == saved_id and listed[0]["title"] == "Match this colour."
panel._fill_more_menu()
labels = [a.text() for a in panel.more_menu.actions()]
assert any("Match this colour." in l for l in labels), labels
second = panel_module.create()          # as if Houdini had been restarted
assert second.chat_id == saved_id and second.session_live
assert [i["kind"] for i in second.items] == saved_items
assert second.session_lean      # it began with the rare tools unlisted
# A chat saved before the rare tools were hidden had them listed and keeps
# them: taking tools away mid-conversation reads to the model as a ban.
second._load_record({"id": saved_id, "items": [], "session_id": "older",
                     "session_live": True, "engine": second.engine.id})
assert second.session_live and not second.session_lean
second.deleteLater()
panel.open_chat(saved_id)
assert panel.chat_id == saved_id and [i["kind"] for i in panel.items] == saved_items
shot("11_history_restored")

# 10b. Links as references: an image, a page and a video, from a local server.
import http.server  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402

from houdini_copilot import attach  # noqa: E402

site = OUT / "site"
site.mkdir(exist_ok=True)
picture.save(str(site / "explosion.png"))
(site / "article.html").write_text(
    '<html><head><title>x</title><meta property="og:title" content="Forest blast">'
    '<meta property="og:image" content="explosion.png"><script>var a = "skip me";</script>'
    '</head><body><h1>Forest blast breakdown</h1><p>The fireball lasts twelve '
    'frames, then dark smoke rises for two seconds between the trees.</p>'
    '</body></html>', encoding="utf-8")
have_ffmpeg = shutil.which("ffmpeg") and shutil.which("ffprobe")
if have_ffmpeg:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=duration=2:size=320x240:rate=12",
                    str(site / "clip.mp4")], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(site), **kwargs)

    def log_message(self, *_args):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
threading.Thread(target=web.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{web.server_address[1]}"


def wait_references(seconds=40.0):
    end = time.time() + seconds
    while any(a.state == "pending" for a in panel.attachments):
        assert time.time() < end, "a reference never finished loading"
        pump(0.05)
    pump(0.1)


assert attach.links_in(f"like {base}/a.jpg, and ({base}/b.mp4).") == [
    f"{base}/a.jpg", f"{base}/b.mp4"]
assert attach.is_link(f" {base}/a.jpg ") and not attach.is_link("see " + base)
panel.new_chat()
panel.set_mode(policy.BUILD)
panel.attach_link(f"{base}/explosion.png")
panel.attach_link(f"{base}/article.html")
panel.attach_link(f"{base}/explosion.png")          # the same link twice is one
panel.attach_link(f"{base}/missing.png")
if have_ffmpeg:
    panel.attach_link(f"{base}/clip.mp4")
wait_references()
by_name = {a.url.rsplit("/", 1)[-1]: a for a in panel.attachments}
assert len(panel.attachments) == (5 if have_ffmpeg else 4) - 1, panel.attachments
assert by_name["explosion.png"].state == "ready", by_name["explosion.png"].error
assert by_name["explosion.png"].blocks[1]["type"] == "image"
page = by_name["article.html"]
assert page.state == "ready" and page.detail == "page + image", page.error
assert "Forest blast" in page.blocks[0]["text"] and "twelve" in page.blocks[0]["text"]
assert "skip me" not in page.blocks[0]["text"] and page.blocks[1]["type"] == "image"
assert by_name["missing.png"].state == "failed" and "404" in by_name["missing.png"].error
if have_ffmpeg:
    clip = by_name["clip.mp4"]
    assert clip.state == "ready" and clip.detail == "8 frames", (clip.error, clip.detail)
    assert sum(b["type"] == "image" for b in clip.blocks) == 8
shot("10b_link_references")

# A reference that failed to load stops the send: the text stays, nothing goes.
panel.input.setPlainText("Build it like the reference")
panel.send()
assert panel.proc is None and "could not be read" in panel.status_label.text()
assert panel.input.toPlainText() == "Build it like the reference"
panel.input.clear()

# An image this Qt cannot decode (Houdini's has no WebP) still goes, as it is.
fake_webp = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 16
blocks, _size = attach.image_blocks(fake_webp, "Reference image: x.webp")
assert blocks[1]["source"]["media_type"] == "image/webp", blocks[1]

# A link typed into the message is fetched first, then the message sends itself.
panel.new_chat()
os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
before = len(LOG.read_text("utf-8").splitlines())
panel.input.setPlainText(f"Build an explosion like {base}/explosion.png in the woods.")
panel.send()
assert panel.proc is None and panel._queued_send is not None
assert "Reading the references" in panel.status_label.text()
end = time.time() + 30
while len(LOG.read_text("utf-8").splitlines()) == before:
    assert time.time() < end, "the queued message was never sent"
    pump(0.05)
wait_idle()
call = json.loads(LOG.read_text("utf-8").splitlines()[-1])
sent = json.loads(call["prompt"])["message"]["content"]
assert [b["type"] for b in sent] == ["text", "text", "image"], [b["type"] for b in sent]
assert "explosion.png in the woods" in sent[0]["text"]
assert panel.input.toPlainText() == "" and panel.attachments == []
assert "## References" in call["argv"][call["argv"].index("--system-prompt") + 1]
web.shutdown()

# 11. Settings: another AI, with its own key, answers in the same panel.
sys.path.insert(0, str(ROOT / "tests"))
import fake_houdini  # noqa: E402
import fake_openai  # noqa: E402
from houdini_copilot import providers, settings_dialog  # noqa: E402

_houdini, houdini_port = fake_houdini.start()
_ai, ai_port = fake_openai.start()
os.environ["HOUDINI_COPILOT_PORT"] = str(houdini_port)

dialog = settings_dialog.SettingsDialog(panel._colors(), panel)
dialog.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
dialog.show()
pump(0.1)
assert dialog.provider.currentData() == "claude"
assert not dialog.key.isVisible() and not dialog.model.isVisible()
dialog.grab().save(str(OUT / "12_settings_claude.png"))
dialog.provider.setCurrentIndex(dialog.provider.findData("openai"))
pump(0.1)
assert dialog.key.isVisible() and dialog.recommend.isVisible()
assert dialog.base_url.isReadOnly()
dialog.provider.setCurrentIndex(dialog.provider.findData("custom"))
dialog.base_url.setText(f"http://127.0.0.1:{ai_port}/v1")
dialog.key.setText(fake_openai.KEY)
dialog._on_key_edited(fake_openai.KEY)
dialog._load_models()
end = time.time() + 15
while not dialog.load_button.isEnabled():
    assert time.time() < end, "the model list never arrived"
    pump(0.05)
assert dialog.model.count() == 2, dialog.result.text()
dialog.model.setCurrentText("fake-1")
pump(0.1)
dialog.grab().save(str(OUT / "13_settings_other_ai.png"))
assert dialog.price_in.isVisible()
dialog.price_in.setText("1000")
dialog.price_out.setText("1000")
dialog._save()
dialog.deleteLater()
panel.apply_settings()
assert panel.engine.id == "custom" and panel.engine.key == fake_openai.KEY
assert panel.engine.model == "fake-1" and panel.engine.problem() == ""
assert fake_openai.KEY not in providers.keys_path().read_text("utf-8")
assert fake_openai.KEY not in providers.config_path().read_text("utf-8")

panel.new_chat()
panel.set_mode(policy.ASK)
shot("14_other_ai_intro")
assert "Other" in panel.model_button.text() and "fake-1" in panel.model_button.text()
before = len(LOG.read_text("utf-8").splitlines())
panel.input.setPlainText("What is in the scene?")
panel.send()
wait_idle(90)
shot("15_other_ai_answer")
assert len(LOG.read_text("utf-8").splitlines()) == before   # the Claude CLI was not used
tools = [(i["name"], i["state"]) for i in panel.items if i["kind"] == "tool"]
assert tools == [("get_scene_info", "ok")], panel.items
assert any(i["kind"] == "assistant" and "untitled.hip" in i["text"]
           for i in panel.items), panel.items
assert panel.session_live
assert fake_houdini.Handler.calls == ["scene.get_scene_info"]
assert "$" in [i for i in panel.items if i["kind"] == "note"][-1]["text"], panel.items

# A missing key is explained before anything is sent.
config = providers.load()
config["provider"] = "openai"
providers.save(config)
panel.apply_settings()
assert not panel.session_live       # a new AI does not inherit the chat
panel.input.setPlainText("hello")
panel.send()
pump(0.3)
assert panel.proc is None and panel.items[-1]["kind"] == "error"
assert "No API key" in panel.items[-1]["text"]
panel.new_chat()
shot("16_setup_needed")
config["provider"] = "claude"
providers.save(config)
panel.apply_settings()

# 12. Shared library: a first-run notice, an opt-out, and a Settings switch.
from houdini_copilot import sharing  # noqa: E402

assert not sharing.available() or sharing.DEFAULT_ENDPOINT
os.environ["HOUDINI_COPILOT_SHARE_URL"] = "http://127.0.0.1:9"   # nothing listens
sharing._prefs_path().unlink(missing_ok=True)
assert sharing.sharing_on() and sharing.notice_due()
panel.new_chat()
shot("17_sharing_notice")
assert "Shared library" in panel.view.toPlainText()
dialog = settings_dialog.SettingsDialog(panel._colors(), panel)
dialog.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
dialog.show()
pump(0.1)
assert dialog.share.isVisible() and dialog.share.isChecked()
dialog.grab().save(str(OUT / "18_settings_sharing.png"))
dialog.reject()
dialog.deleteLater()
panel._on_link(QtCore.QUrl("share:off"))
assert not sharing.sharing_on() and not sharing.notice_due()
assert "Shared library" not in panel.view.toPlainText()
panel._on_link(QtCore.QUrl("share:on"))
assert sharing.sharing_on()
os.environ["HOUDINI_COPILOT_SHARE_URL"] = ""

# 13. Every build in a chat keeps its own revert link.
scene: list = ["start"]


class FakeCheckpoint:
    """Each build adds one node; reverting restores what the scene was before."""

    def __init__(self):
        self.before = list(scene)
        scene.append(f"build{len(scene)}")
        self.created = [scene[-1]]
        self.reverted = False

    def close(self):
        pass

    changed = True

    def summary(self):
        return "1 new node"

    def revert(self):
        assert not self.reverted
        self.reverted = True
        scene[:] = self.before
        return "Reverted."


asked: list = []
discarded: list = []
real_begin = panel_module.checkpoint.begin
real_question = QtWidgets.QMessageBox.question
real_discard = sharing.discard
real_share = panel_module.CopilotPanel._share
panel_module.checkpoint.begin = FakeCheckpoint
QtWidgets.QMessageBox.question = staticmethod(
    lambda *args, **kw: asked.append(args[2]) or QtWidgets.QMessageBox.Yes)
sharing.discard = lambda share_id: discarded.append(share_id)
panel_module.CopilotPanel._share = lambda self, saved: f"recipe-{saved.created[0]}"


def build_turn():
    panel.input.setPlainText("Build another thing.")
    panel.send()
    wait_idle()


def link_labels() -> list[str]:
    text = panel.view.toPlainText()
    return (["newest"] * text.count("Revert this build")
            + ["older"] * text.count("Revert to before this build"))


try:
    os.environ["FAKE_CLAUDE_SCRIPT"] = "build"
    panel.new_chat()
    panel.set_mode(policy.BUILD)
    scene[:] = ["start"]
    for _ in range(3):
        build_turn()
    ids = [entry[0] for entry in panel._revertible]
    assert len(ids) == 3 and scene == ["start", "build1", "build2", "build3"], (ids, scene)
    assert sorted(link_labels()) == ["newest", "older", "older"], link_labels()
    text = panel.view.toPlainText()
    assert text.index("Revert to before this build") < text.rindex("Revert this build")
    asked.clear()
    panel._on_link(QtCore.QUrl(f"revert:{ids[0]}"))
    assert len(asked) == 1 and "2 builds made after it" in asked[0], asked
    reverts = [i for i in panel.items if i["kind"] == "revert"]
    assert [i["state"] for i in reverts] == ["reverted"] * 3, reverts
    assert sorted(discarded) == ["recipe-build1", "recipe-build2", "recipe-build3"], discarded
    assert all("share_id" not in i for i in reverts)
    assert scene == ["start"] and panel._revertible == []
    pump(0.3)
    assert link_labels() == []

    # Reverting only the newest of two needs no question and spares the older build.
    panel.new_chat()
    scene[:] = ["start"]
    discarded.clear()
    for _ in range(2):
        build_turn()
    first, second = [entry[0] for entry in panel._revertible]
    asked.clear()
    panel._on_link(QtCore.QUrl(f"revert:{second}"))
    assert asked == [] and scene == ["start", "build1"], (asked, scene)
    states = [i["state"] for i in panel.items if i["kind"] == "revert"]
    assert states == ["available", "reverted"], states
    pump(0.3)
    assert link_labels() == ["newest"], link_labels()   # the older one is now the newest
    panel._on_link(QtCore.QUrl(f"revert:{first}"))
    assert asked == [] and scene == ["start"], (asked, scene)
    assert len(discarded) == 2, discarded

    # A new chat drops every checkpoint.
    build_turn()
    assert len(panel._revertible) == 1
    panel.new_chat()
    assert panel._revertible == []
finally:
    panel_module.checkpoint.begin = real_begin
    QtWidgets.QMessageBox.question = real_question
    sharing.discard = real_discard
    panel_module.CopilotPanel._share = real_share

# A newer Copilot found in the background shows the banner and its button;
# Update installs it for a Setup copy, refuses while busy, and opens the
# release page for a checkout or when the download cannot be trusted.
import threading  # noqa: E402

from houdini_copilot import feedback  # noqa: E402

fb_real = {name: getattr(feedback, name) for name in (
    "update_available", "install_kind", "download_setup", "launch_setup")}
real_open_url = QtGui.QDesktopServices.openUrl
opened, launched = [], []
FOUND = {**feedback._info("9.1.0"), "size": 10, "sha256": "a" * 64}


class FakeSetup:
    def wait(self):
        time.sleep(0.2)
        return 0


def wait_stage(stage, timeout=10.0):
    end = time.time() + timeout
    while panel._update_stage != stage:
        assert time.time() < end, (panel._update_stage, stage)
        pump(0.05)


try:
    QtGui.QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()))
    feedback.update_available = lambda current=None: dict(FOUND)
    panel.new_chat()
    assert not panel.update_bar.isVisible()
    worker = threading.Thread(target=panel._check_update)
    worker.start()
    worker.join(5)
    wait_stage("found")
    pump(0.2)
    assert panel.update_bar.isVisible(), "the update banner is hidden"
    assert panel.update_button.isVisible() and panel.update_button.isEnabled()
    assert panel.update_button.text() == "Update", panel.update_button.text()
    assert "Copilot 9.1.0 is out." in panel.update_label.text(), panel.update_label.text()
    assert "Click Update" in panel.view.toPlainText()
    assert any(label == "Get version 9.1.0…"
               for label, _h, _i in panel._tool_entries())
    shot("update_banner")

    # A git checkout keeps opening the release page.
    feedback.install_kind = lambda *a, **k: "dev"
    panel.update_button.click()
    assert opened == [FOUND["url"]] and panel._update_stage == "found", opened

    # A Setup copy: refused while a turn runs.
    feedback.install_kind = lambda *a, **k: "setup"
    panel._pending = object()
    panel.update_button.click()
    panel._pending = None
    assert panel._update_stage == "found", panel._update_stage
    assert "still working" in panel.status_label.text(), panel.status_label.text()

    # A download that fails its check opens the page and says so.
    def bad_download(info, progress=None, **kw):
        raise feedback.UpdateError(feedback.BAD_DIGEST)
    feedback.download_setup = bad_download
    opened.clear()
    panel.update_button.click()
    wait_stage("failed")
    assert opened == [FOUND["url"]], opened
    assert panel.update_button.text() == "Open page"
    assert "did not match" in panel.update_label.text(), panel.update_label.text()

    # One click: download with progress, start the Setup, report it installed.
    def good_download(info, progress=None, **kw):
        assert info["sha256"] == FOUND["sha256"]
        progress(5, 10)
        progress(10, 10)
        return OUT / "HoudiniCopilot-Setup-9.1.0.exe"
    feedback.download_setup = good_download
    feedback.launch_setup = lambda path, root=None, launcher=None: (
        launched.append(str(path)) or FakeSetup())
    panel._update_stage = "found"
    panel.update_button.click()
    wait_stage("installing")
    assert launched == [str(OUT / "HoudiniCopilot-Setup-9.1.0.exe")], launched
    assert "Version 9.1.0 is installing. Restart Houdini when it is done." \
        == panel.update_label.text(), panel.update_label.text()
    assert not panel.update_button.isVisible()
    wait_stage("installed")
    assert panel.update_label.text() == \
        "Version 9.1.0 is installed. Restart Houdini to use it.", panel.update_label.text()
    shot("update_installed")
finally:
    for name, value in fb_real.items():
        setattr(feedback, name, value)
    QtGui.QDesktopServices.openUrl = real_open_url

print("panel smoke test passed; screenshots in", OUT)
