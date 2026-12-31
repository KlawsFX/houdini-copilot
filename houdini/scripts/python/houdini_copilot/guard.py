"""Limits on what the assistant can do to files, enforced inside Houdini.

Two rules that the tool lists alone cannot hold, because some tools take
free-form code or a path:

1. The scene file belongs to the user: the assistant never opens, replaces,
   renames or saves it. The scene tools are denied by policy, but Build also
   has `execute_python` and `execute_hscript`, and a model asked to "start a
   new scene and save it" will reach for those. So when a call comes through
   the bridge (any assistant, any AI), `hou.hipFile` cannot
   clear, load or save, and hscript cannot run mnew, mread, mwrite or quit.
   The error tells the model why, so it reports back instead of trying
   another way.

2. Screenshots are "read-only" tools, offered in Ask and Teach, yet they
   take an output path. Whatever path the model gives, the picture is
   written into Copilot's own captures folder, so a read-only mode cannot
   create or overwrite a file somewhere else.

3. Personal tools the user has not described are not the assistant's to
   use (mytools.py). The panel names them before each turn; if any tool
   call, including free-form Python, leaves a new node of such a type in
   the scene, the node is removed and the call fails with the reason.

4. A recipe another user shared is text written by a stranger, and Build
   can run Python. Every published recipe was checked and reviewed, and the
   assistant is told to take only the technique, but once a conversation
   has read one, the user decides what code runs: each call that runs or
   plants Python or HScript (`execute_python`, `execute_hscript`, a script
   parameter, an asset file or its sections, an expression or a `backtick`
   text that does more than maths and lookups) is shown to them first, with
   all of the code. With nobody to ask, it does not run.

The user's own saves, Houdini's menus and scripts that do not come through
the bridge are untouched. Test rigs that reset the scene through the bridge
wrap those lines in `with guard.trusted():`.

This stops an over-eager model, not a hostile program: code that runs in
Houdini's Python can always find a way around a Python-level guard.
"""

from __future__ import annotations

import re
import sys
import tempfile
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from . import sharing_schema

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

BRIDGE = "houdini_copilot_bridge"
HIP_CALLS = ("clear", "load", "save", "saveAndIncrementFileName",
             "saveAndBackup", "saveAsBackup", "setName")
HSCRIPT_COMMANDS = ("mnew", "mread", "mwrite", "quit", "exit")
CAPTURE_COMMANDS = ("viewport.capture_screenshot",
                    "viewport.capture_network_editor")
MESSAGE = (
    "Houdini Copilot does not open, replace, rename or save the .hip file. "
    "That is the user's to do: tell them, and do not try another way.")

PRIVATE_TOOL = (
    "{names} is one of the user's own tools and has no description, so "
    "Copilot may not use it. The node was removed. Build this with standard "
    "nodes, and tell the user they can describe the tool under Settings > "
    "My tools if they want it used.")

# Commands that run code as it is given.
CODE_COMMANDS = ("code.execute_python", "code.execute_hscript",
                 "code.evaluate_expression")
# Parameters that hold a script: Python nodes, render and frame scripts,
# callbacks. VEX (snippet, vexpression) is not among them.
SCRIPT_PARM = re.compile(
    r"^(python|t?(pre|post)(render|frame|write))$|(?<!de)script|callback", re.I)
EXPRESSION_COMMANDS = ("parameters.set_expression", "vex.create_vex_expression")
ASSET_COMMANDS = ("hda.install_hda", "hda.reload_hda")
PLAIN_SECTIONS = ("help", "iconsvg")     # of an asset; any other may hold code
ANSWER_SECONDS = 100           # a later answer finds the call already given up
ASK = (
    "Copilot read a recipe another user shared, so it asks before it runs "
    "code.\n\nIt wants to {what}. Read all of it below ({lines}) and run it "
    "only if it does what you asked for.")
DECLINED = (
    "The user did not allow this code to run. They are asked because this "
    "conversation read a shared recipe. Do the step with the node and "
    "parameter tools instead, or tell the user what you wanted to run and "
    "why. Do not try another way to run it.")
NOBODY = (
    "This code was not run: the conversation read a shared recipe and "
    "nobody is there to approve code. Use the node and parameter tools.")

_shared_mark = None            # Path: exists once this conversation read one
_allowed: set[str] = set()     # conversations where the user said "run all"

_blocked: dict = {}            # "Category/type name" -> hou.NodeType
_trusted = threading.local()
_wrapped: set[int] = set()     # ids of the functions this module put in place
_installed = False


@contextmanager
def trusted():
    """Let the enclosed lines through: test rigs, and the job runner's copy
    of the scene to a file of its own (handlers/job_handlers.py)."""
    _trusted.depth = getattr(_trusted, "depth", 0) + 1
    try:
        yield
    finally:
        _trusted.depth -= 1


def from_bridge() -> bool:
    """True when the current call was started by the tool bridge."""
    if getattr(_trusted, "depth", 0):
        return False
    frame = sys._getframe(1)
    while frame is not None:
        if str(frame.f_globals.get("__name__", "")).startswith(BRIDGE):
            return True
        frame = frame.f_back
    return False


def blocked_hscript(command) -> bool:
    """True when any command on the line would open, replace or save the scene."""
    for part in re.split(r"[;\n]", str(command)):
        words = part.strip().split()
        if words and words[0].lower() in HSCRIPT_COMMANDS:
            return True
    return False


def captures_dir() -> Path:
    return Path(tempfile.gettempdir()) / "houdini_copilot" / "captures"


def capture_path(requested) -> str:
    """Where a screenshot really goes: Copilot's captures folder, keeping
    only a cleaned-up file name from whatever path was asked for."""
    asked = Path(str(requested or "capture.png").replace("\\", "/"))
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", asked.stem)[:60].strip(".") or "capture"
    suffix = asked.suffix.lower() if asked.suffix.lower() in (
        ".png", ".jpg", ".jpeg") else ".png"
    folder = captures_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return (folder / (stem + suffix)).as_posix()


def _guard_hip(original):
    def guarded(*args, **kwargs):
        if from_bridge():
            raise PermissionError(MESSAGE)
        return original(*args, **kwargs)
    guarded.__name__ = getattr(original, "__name__", "guarded")
    guarded.__doc__ = getattr(original, "__doc__", None)
    return guarded


def set_blocked(keys) -> int:
    """Name the personal tools the assistant may not use ("Category/type").
    Returns how many of them exist in this Houdini session."""
    _blocked.clear()
    if hou is None:
        return 0
    categories = hou.nodeTypeCategories()
    for key in keys or ():
        category, _, name = str(key).partition("/")
        try:
            node_type = categories[category].nodeTypes().get(name)
        except Exception:
            node_type = None
        if node_type is not None:
            _blocked[str(key)] = node_type
    protect_tools()
    return len(_blocked)


def _instances() -> dict:
    found = {}
    for key, node_type in _blocked.items():
        try:
            found[key] = {node.sessionId(): node for node in node_type.instances()}
        except Exception:
            found[key] = {}
    return found


def _remove_new(before: dict) -> list[str]:
    """Delete nodes of blocked types that were not there before. Returns the
    types that were used."""
    used = []
    for key, nodes in _instances().items():
        fresh = [node for sid, node in nodes.items() if sid not in before.get(key, {})]
        for node in fresh:
            try:
                node.destroy()
            except Exception:
                pass
        if fresh:
            used.append(key)
    return used


def _checked(handler):
    def checked(*args, **kwargs):
        if not _blocked or getattr(_trusted, "depth", 0):
            return handler(*args, **kwargs)
        before = _instances()
        try:
            result = handler(*args, **kwargs)
        finally:
            used = _remove_new(before)
        if used:
            raise PermissionError(PRIVATE_TOOL.format(names=", ".join(used)))
        return result
    checked.__name__ = getattr(handler, "__name__", "checked")
    checked._copilot_marks = _marks(handler) | {"tools"}
    return checked


def protect_tools() -> bool:
    """Put the personal-tool check around every bridge command."""
    try:
        from houdini_copilot_bridge import dispatcher
        registry = dispatcher._handler_registry
    except Exception:
        return False
    for command, handler in list(registry.items()):
        if "tools" not in _marks(handler):
            registry[command] = _checked(handler)
    return True


def _marks(handler) -> frozenset:
    """Which of this module's guards already wrap a bridge handler."""
    return frozenset(getattr(handler, "_copilot_marks", ()))


def protect_captures() -> bool:
    """Pin the screenshot tools to the captures folder. The bridge registers
    its handlers when it starts, which can be after this module loads, so
    the panel calls this again before every turn."""
    try:
        from houdini_copilot_bridge import dispatcher
        registry = dispatcher._handler_registry
    except Exception:
        return False
    done = True
    for command in CAPTURE_COMMANDS:
        handler = registry.get(command)
        if handler is None:
            done = False
        elif "captures" not in _marks(handler):
            def pinned(*args, _handler=handler, **kwargs):
                if "output_path" in kwargs:
                    kwargs["output_path"] = capture_path(kwargs["output_path"])
                elif args:
                    args = (capture_path(args[0]),) + tuple(args[1:])
                return _handler(*args, **kwargs)
            pinned._copilot_marks = _marks(handler) | {"captures"}
            registry[command] = pinned
    return done


def watch_shared(mark) -> None:
    """Name the file that appears when this conversation reads a recipe
    another user shared (the knowledge server makes it). The panel calls
    this before every turn."""
    global _shared_mark
    _shared_mark = Path(mark) if mark else None
    protect_scripts()


def shared_read() -> bool:
    """This conversation has read a recipe another user shared."""
    try:
        return _shared_mark is not None and _shared_mark.exists()
    except OSError:
        return True            # cannot tell: ask


def _all_text(value) -> str:
    """Every text in a value, however deep it lies: a parameter takes
    ["code"] just as it takes "code"."""
    found, left = [], [value]
    while left:
        item = left.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, dict):
            left.extend(item.values())
        elif isinstance(item, (list, tuple)):
            left.extend(item)
    text = "\n".join(reversed(found))
    return text if text.strip() else ""


def _plain_expression(text: str) -> bool:
    """Only maths and lookups, by the list shared recipes are held to. Others
    (pythonexprs(), system(), run() ...) can start a command or Python."""
    return ("\\" not in text and not sharing_schema.CODE_DENY.search(text)
            and sharing_schema._hscript_ok(text))


def _runs_backticks(text: str) -> bool:
    """Houdini runs what stands between backticks in any text parameter."""
    parts = text.split("`")
    return len(parts) > 1 and (len(parts) % 2 == 0 or "\\`" in text or not all(
        _plain_expression(part) for part in parts[1::2]))


def _script_name(name) -> bool:
    return isinstance(name, str) and bool(
        SCRIPT_PARM.search(name) or (
            sharing_schema._name_ok(name) and sharing_schema.SCRIPT_PARM_NAMES.match(name)))


def scripts_in(command: str, params: dict) -> list[tuple[str, str]]:
    """The code a bridge call would run or plant, as (what it does, code).
    Reads all of the call, whatever its size."""
    found = []
    if command in CODE_COMMANDS:
        code = "\n".join(_all_text(params.get(key)) for key in (
            "code", "command", "expression", "return_expression")
            if _all_text(params.get(key)))
        return [("run this " + ("HScript" if "hscript" in command else "code"),
                 code)] if code else []
    if command == "jobs.start":
        argv = params.get("command")
        return [("run this program",
                 " ".join(str(part) for part in argv))] if argv else []
    if command in ASSET_COMMANDS:
        path = _all_text(params.get("file_path"))
        return [("load this asset file, which can hold code that runs",
                 path)] if path else []
    if command in EXPRESSION_COMMANDS:
        text = _all_text(params.get("expression", params.get("vex_code")))
        python = str(params.get("language", "")).lower() == "python"
        if text and (python or not _plain_expression(text)):
            found.append((f"put this {'Python ' if python else ''}expression on "
                          f"{params.get('node_path')}/{params.get('parm_name')}", text))
        return found
    if command == "hda.set_hda_section_content":
        text = _all_text(params.get("content"))
        if text and str(params.get("section_name", "")).lower() not in PLAIN_SECTIONS:
            found.append((f"write the {params.get('section_name')} section of the "
                          f"asset at {params.get('node_path')}", text))
        return found

    left = [params]
    while left:
        value = left.pop()
        if isinstance(value, dict):
            name = value.get("parm_name") or value.get("name")
            if _script_name(name) and _all_text(value.get("value")):
                found.append((f"put this script in the parameter {name}",
                              _all_text(value["value"])))
            for key, item in value.items():
                if key not in ("parm_name", "name") and _script_name(key) \
                        and _all_text(item):
                    found.append((f"put this script in the parameter {key}",
                                  _all_text(item)))
                else:
                    left.append(item)
        elif isinstance(value, (list, tuple)):
            left.extend(value)
        elif isinstance(value, str) and _runs_backticks(value):
            found.append(("use this text, in which Houdini runs what stands "
                          "between the ` marks", value))
    return found


def _shown(code: str) -> str:
    """The code as the user sees it: characters that are invisible or turn the
    text around are written out, so nothing in it can hide."""
    return "".join(
        char if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf")
        else f"\\u{ord(char):04x}" for char in code.replace("\r\n", "\n"))


def ask(what: str, code: str) -> str:
    """Show the user the code and return "run", "all" or "no" ("none" with
    nobody to ask). Replaced in tests. A Qt window: Houdini's own message
    box does not draw while the bridge holds the main thread."""
    if hou is None or not hou.isUIAvailable():
        return "none"
    try:
        try:
            from PySide6 import QtCore, QtGui, QtWidgets
        except ImportError:
            from PySide2 import QtCore, QtGui, QtWidgets
        dialog = QtWidgets.QDialog(hou.qt.mainWindow())
        dialog.setObjectName("copilot_ask_before_code")
        dialog.setWindowTitle("Houdini Copilot")
        dialog.setWindowFlags(dialog.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        layout = QtWidgets.QVBoxLayout(dialog)
        code = _shown(code)
        lines = code.count("\n") + 1
        label = QtWidgets.QLabel(ASK.format(
            what=_shown(what), lines="1 line" if lines == 1 else f"{lines} lines"))
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        view = QtWidgets.QPlainTextEdit(code)
        view.setReadOnly(True)               # long lines wrap: none runs out of sight
        font = QtGui.QFont("Consolas")
        font.setStyleHint(QtGui.QFont.Monospace)
        view.setFont(font)
        layout.addWidget(view, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        answer = {"value": "no"}        # closing the window means no
        for text, value in (("Run it", "run"), ("Run all in this chat", "all"),
                            ("Don't run", "no")):
            button = QtWidgets.QPushButton(text)
            button.setAutoDefault(value == "no")
            button.setDefault(value == "no")
            button.clicked.connect(
                lambda _checked=False, v=value: (answer.__setitem__("value", v),
                                                 dialog.accept()))
            row.addWidget(button)
        layout.addLayout(row)
        dialog.resize(720, 460)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()
        return answer["value"]
    except Exception:
        return "none"                   # could not ask: nothing runs


def _gated(handler, command: str):
    def gated(*args, **kwargs):
        if getattr(_trusted, "depth", 0) or not shared_read():
            return handler(*args, **kwargs)
        key = str(_shared_mark)
        if key not in _allowed:
            import time
            for what, code in scripts_in(command, kwargs):
                asked = time.time()
                answer = ask(what, code)
                if answer == "none":
                    raise PermissionError(NOBODY)
                if answer == "no" or time.time() - asked > ANSWER_SECONDS:
                    raise PermissionError(DECLINED)
                if answer == "all":
                    _allowed.add(key)
                    break
        return handler(*args, **kwargs)
    gated.__name__ = getattr(handler, "__name__", "gated")
    gated._copilot_marks = _marks(handler) | {"scripts"}
    return gated


def protect_scripts() -> bool:
    """Put the shared-recipe question around every bridge command. Cheap
    until a conversation has read a shared recipe."""
    try:
        from houdini_copilot_bridge import dispatcher
        registry = dispatcher._handler_registry
    except Exception:
        return False
    for command, handler in list(registry.items()):
        if "scripts" not in _marks(handler):
            registry[command] = _gated(handler, command)
    return True


def install() -> bool:
    """Put the guards in place, once per Houdini session. Safe to call again."""
    global _installed
    if hou is None:
        return False
    protect_captures()
    protect_scripts()
    if _installed:
        return True
    try:
        for name in HIP_CALLS:
            original = getattr(hou.hipFile, name, None)
            if original is not None and id(original) not in _wrapped:
                guarded = _guard_hip(original)
                _wrapped.add(id(guarded))
                setattr(hou.hipFile, name, staticmethod(guarded))
        run = hou.hscript
        if id(run) not in _wrapped:
            def hscript(command, *args, **kwargs):
                if blocked_hscript(command) and from_bridge():
                    raise PermissionError(MESSAGE)
                return run(command, *args, **kwargs)
            _wrapped.add(id(hscript))
            hou.hscript = hscript
        _installed = True
    except Exception:
        _installed = False
    return _installed
