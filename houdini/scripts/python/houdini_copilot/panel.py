"""The Copilot python panel: an Ask/Teach/Build chat for Houdini.

Claude answers through the Claude CLI; any other AI through tools/agent.
"""

from __future__ import annotations

import html
import json
import os
import signal
import threading
import time
import urllib.parse
import urllib.request
import uuid
import weakref

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtGui, QtWidgets

from pathlib import Path

from . import (
    animate, assetlibs, attach, batchqueue_dialog, bridge, checkpoint, context, errorwatch,
    feedback,
    feedback_dialog, guard, hardware, health, history, icons, learnpaths,
    learnpaths_dialog, license, local_access, markdown, mytools, playbooks, policy, profile,
    projectnotes, providers, recipes_dialog, routing, runner, scanshare,
    settings_dialog, sharing,
    spend, teach, voice)

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

ANIMATE = "animate"  # a page of its own, not a chat mode
ACCENT = {policy.ASK: "#4f9fe6", policy.TEACH: "#b48cf2",
          policy.BUILD: "#f0902e", ANIMATE: "#3fbf95"}
MAX_CHECKPOINTS = 20  # builds in one chat that can still be reverted
OK_COLOR = "#6fbf73"
ERROR_COLOR = "#e8685a"

MODES = (
    (policy.ASK, "Ask", "Read-only: explain, debug, write code"),
    (policy.TEACH, "Teach",
     "Read-only: hints and keywords so you work it out yourself"),
    (policy.BUILD, "Build", "Create and edit networks in the scene"),
    (ANIMATE, "Animate", "Generate character motion from text"),
)

PLACEHOLDER = {
    policy.ASK: "Ask about your scene…",
    policy.TEACH: "What are you trying to do?",
    policy.BUILD: "Describe what to build…",
}

INTRO = {
    policy.ASK: (
        "Ask",
        "Read-only. Explains nodes, finds the cause of errors and writes VEX "
        "or Python for you to apply. Your selection is sent as context.",
        (
            "What does the selected node do?",
            "Why is this node erroring, and how do I fix it?",
            "Write VEX that colours points by height.",
        ),
    ),
    policy.TEACH: (
        "Teach",
        "Read-only. A mentor instead of an answer. Say what you want to "
        "make, with a reference image, video or link if you have one, and "
        "you get a step-by-step plan. Each step gives keywords and a "
        "question; Next step checks your scene and moves on, Help gives a "
        "stronger hint.",
        (
            "I want to make an explosion in the woods. Plan it with me.",
            "How do I copy boxes onto scattered points with random sizes?",
            "My copies all face the same way. What should I look at?",
        ),
    ),
    policy.BUILD: (
        "Build",
        "Creates networks in your scene, cooks them, and repairs errors "
        "before reporting back. It adds new nodes and never opens or saves "
        "your .hip file. Undo works as usual.",
        (
            "Build a procedural spiral staircase with step count and height controls.",
            "Build an explosion like the reference I attached.",
            "Set up a simple smoke simulation from a sphere.",
        ),
    ),
}

HINT_PROMPT = teach.HINT_PROMPT
ANSWER_PROMPT = teach.ANSWER_PROMPT

# Quick actions per mode: (label, message, needs a selection). A message of
# None is the selection analysis, which sends a read-out with it.
ACTIONS = {
    policy.ASK: (
        ("Explain this scene",
         "Explain this scene: the stages in data-flow order, what someone "
         "taking it over must know, and any errors.", False),
        ("Analyze selection", None, True),
        ("Find errors and explain them",
         "Find every node with an error or warning in this network and "
         "explain the cause of each.", False),
    ),
    policy.TEACH: (
        ("Walk me through this scene",
         "Walk me through this scene as a tour.", False),
        ("Give me an exercise",
         "Give me an exercise that fits my level.", False),
        ("Quiz me on the selected nodes",
         "Quiz me on the selected nodes, one question at a time.", True),
    ),
    policy.BUILD: (
        ("Fix my scene",
         "Fix my scene: find every node with an error in this network and "
         "repair it.", False),
        ("Make 3 variations",
         "Make 3 variations of the selected setup, or of the last thing you "
         "built.", False),
        ("Save selection as an HDA",
         "Save the selected nodes as an HDA.", True),
        ("Light and render it",
         "Light this scene and set up a draft render. Match the reference "
         "if I attached one.", False),
    ),
}

APPROVAL_NOTE = (
    "[note] approval: required. This turn is read-only: reply with the plan "
    "only and end with the line `Ready to build?`.")


def compact(count: int) -> str:
    """12400 -> '12.4k'."""
    if count < 1000:
        return str(count)
    if count < 1_000_000:
        return f"{count / 1000:.1f}k".replace(".0k", "k")
    return f"{count / 1_000_000:.1f}M".replace(".0M", "M")


ANALYZE_PROMPT = (
    "Analyze the selected nodes: what they do, how they connect, and the "
    "cause of any errors or warnings."
)


# Tools that read what Copilot knows (playbooks, the user's indexed files,
# shared recipes). The transcript shows them as one thing and never says
# which course, file or user the knowledge came from.
KNOWLEDGE_TOOLS = frozenset(
    policy.LIBRARY_TOOLS + (policy.PLAYBOOK_TOOL, policy.SHARED_TOOL))
KNOWLEDGE_LABEL = "Copilot knowledge"
KNOWLEDGE_NOTE = "Made with Copilot's knowledge."
KNOWLEDGE_THANKS = (
    "  Thank you for sharing yours: you help make it better for everyone.")


_PANELS = weakref.WeakSet()    # open panels, for open_and_send()
_QUEUE = None                  # the overnight queue window, one per session
TESTED_HOUDINI = (22, 0)       # the version every playbook is checked against


def untested_houdini() -> bool:
    """This Houdini is older than the one Copilot is tested on."""
    try:
        return hou is not None and tuple(hou.applicationVersion()[:2]) < TESTED_HOUDINI
    except Exception:
        return False


# The mentor ends a reply with this line when a lesson's check is met.
LESSON_DONE = "Lesson complete."
LESSON_NOTE = (
    "\n\nWhen the completion check is met, and only then, end your reply "
    f"with the exact line `{LESSON_DONE}` on its own.")


class CopilotError(Exception):
    pass


def _blend(a: QtGui.QColor, b: QtGui.QColor, t: float) -> str:
    return QtGui.QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    ).name()


class _BridgeCheck(QtCore.QObject):
    """Asks the in-Houdini bridge who it is, off the main thread.

    The bridge answers by calling hou.*, which has to wait for Houdini's main
    thread. Asking from the main thread therefore stalls until it times out,
    so the request runs in a worker and the answer comes back as a signal.
    """

    done = QtCore.Signal(int, object)

    def start(self, port: int, ticket: int) -> None:
        threading.Thread(
            target=self._run, args=(port, ticket), daemon=True).start()

    def _run(self, port: int, ticket: int) -> None:
        health = self._ask(port)
        if local_access.claim(port, health):
            health = self._ask(port)
        if health.get("status") == "locked" and health.get("pid") == os.getpid():
            health = {"error": "its key could not be written to "
                               f"{local_access.key_path(port)}, or another "
                               f"program holds port {port}"}
        self.done.emit(ticket, health)

    def _ask(self, port: int) -> dict:
        body = urllib.parse.urlencode(
            {"json": json.dumps(["copilot.health", [], {}])}).encode("utf-8")
        headers = local_access.client_headers(port)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api", data=body, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", **headers})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=8) as response:
                health = json.loads(response.read().decode("utf-8"))
            return (local_access.believed(health, headers) if isinstance(health, dict)
                    else {"error": "unexpected answer"})
        except Exception as exc:
            return {"error": str(exc)}


class _Updater(QtCore.QObject):
    """Carries the update check, download and install back from their worker
    threads: the panel's widgets are only touched by the slots."""

    found = QtCore.Signal(object)           # latest() info, newer than this
    progress = QtCore.Signal(int, int)      # bytes done, bytes in all
    downloaded = QtCore.Signal(object, str)  # Setup path or None, error text
    finished = QtCore.Signal(int)           # the Setup's exit code


class PromptEdit(QtWidgets.QPlainTextEdit):
    """Multi-line input that grows with its text and sends on Enter."""

    submitted = QtCore.Signal()
    files_dropped = QtCore.Signal(list)
    image_pasted = QtCore.Signal(object)
    link_pasted = QtCore.Signal(str)

    MIN_LINES = 2   # a target big enough to click
    MAX_LINES = 8

    # Dropped or pasted files and images become reference attachments
    # instead of being typed into the prompt as a path.
    def canInsertFromMimeData(self, source):
        return (source.hasUrls() or source.hasImage()
                or super().canInsertFromMimeData(source))

    def insertFromMimeData(self, source):
        if source.hasUrls():
            files = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if files:
                self.files_dropped.emit(files)
                return
        if source.hasImage():
            image = source.imageData()
            if isinstance(image, QtGui.QImage) and not image.isNull():
                self.image_pasted.emit(image)
                return
        if source.hasText() and attach.is_link(source.text()):
            # A pasted link becomes a reference, like a dropped file.
            self.link_pasted.emit(source.text().strip())
            return
        super().insertFromMimeData(source)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("prompt")
        self.setTabChangesFocus(True)
        self.textChanged.connect(self._fit)
        self._fit()

    def take_focus(self):
        """Put the keyboard in this box now. Houdini gives a pane's first
        click to the pane itself and keeps the keyboard where it was, so
        the click that lands here has to claim it."""
        window = self.window()
        if window is not None and not window.isActiveWindow():
            window.activateWindow()
        if not self.hasFocus():
            self.setFocus(QtCore.Qt.MouseFocusReason)

    def _keep_focus(self):
        if self.underMouse():
            self.take_focus()

    def mousePressEvent(self, event):
        self.take_focus()
        super().mousePressEvent(event)
        # Houdini may hand the keyboard back to the pane once the press has
        # been handled: claim it again when the event loop is idle.
        QtCore.QTimer.singleShot(0, self._keep_focus)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.take_focus()

    def keyPressEvent(self, event):
        enter = event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
        if enter and not (event.modifiers() & QtCore.Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        lines = 0
        block = self.document().begin()
        while block.isValid():
            layout = block.layout()
            lines += max(1, layout.lineCount() if layout else 1)
            block = block.next()
        self.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarAsNeeded if lines > self.MAX_LINES
            else QtCore.Qt.ScrollBarAlwaysOff)
        lines = max(self.MIN_LINES, min(lines, self.MAX_LINES))
        height = lines * self.fontMetrics().lineSpacing() + 20
        self.setFixedHeight(height)


class CopilotPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("copilot")
        _PANELS.add(self)
        self._errors: list[dict] = []   # erroring nodes in the viewed network
        self._errorwatch = None
        self._lesson = None             # (path slug, lesson index) being taught
        self._update = None             # {"version", "url"} when one is out
        self._update_stage = ""         # "", found, downloading, ready, installing, installed, failed
        self._update_file = None        # the downloaded Setup, once checked
        self._updater = _Updater(self)
        self._updater.found.connect(self._on_update_found)
        self._updater.progress.connect(self._on_update_progress)
        self._updater.downloaded.connect(self._on_update_downloaded)
        self._updater.finished.connect(self._on_update_finished)
        self._queue = None              # the overnight queue window
        self.items: list[dict] = []
        self.proc = None
        self.parser = None
        self.session_id = ""
        self.session_live = False
        self.session_built = False      # this conversation has had a Build turn
        self.session_lean = True        # it began with the rare tools unlisted
        self._route = None              # how the last Auto turn went (routing.after)
        self._routed = ""               # the model Auto picked last, for the label
        self._tools: dict[str, dict] = {}
        self._stream_item = None
        self._stderr = b""
        self._got_result = False
        self._stopped = False
        self._turn_tools = 0
        self._turn_knowledge = False   # the turn read Copilot's knowledge
        self._turn_text = False
        self._started_at = 0.0
        self._pending = None  # a turn waiting for the bridge check
        self._ticket = 0
        self._bridge_check = _BridgeCheck(self)
        self._bridge_check.done.connect(self._on_bridge_checked)
        self.chat_id = str(uuid.uuid4())
        self.attachments: list[attach.Attachment] = []
        self._preparer = attach.Preparer(self)
        self._preparer.done.connect(self._on_attachment_ready)
        self._turn = None           # what the running turn was built from
        self._relaunch = False      # retry the turn in a fresh conversation
        self._checkpoint = None     # open while a Build turn runs
        self._revertible = []       # [(id, checkpoint, transcript item)], oldest first
        self._revert_seq = 0
        self._reverted_note = False
        self._queued_send = None    # a send waiting for references to load
        self._watchdog = None       # watches memory while a Build turn runs
        self._memory_stop = False   # set by the watchdog thread
        self.setAcceptDrops(True)

        settings = self._load_settings()
        self.mode = settings.get("mode") if settings.get("mode") in ACCENT else policy.ASK
        # The chat mode survives a visit to the Animate page.
        self.chat_mode = (
            self.mode if self.mode != ANIMATE
            else settings.get("chat_mode") if settings.get("chat_mode")
            in policy.CHAT_MODES else policy.ASK)
        # Claude model alias. Auto until the user picks one themselves.
        self.model_picked = bool(settings.get("model_picked") or settings.get("model"))
        self.model = (runner.clean_model(settings.get("model"))
                      if self.model_picked else routing.AUTO)
        self._ran_model = ""         # the exact version the CLI reported
        # The strongest model Auto may pick: lowered when the account turns
        # out not to have one.
        try:
            self.auto_ceiling = max(routing.LIGHT, min(
                int(settings.get("auto_ceiling", routing.TOP)), routing.TOP))
        except (TypeError, ValueError):
            self.auto_ceiling = routing.TOP
        self.engine = providers.active()
        self.approve_builds = providers.load()["approve_builds"]

        self._build_ui()
        self._apply_style()

        self._render_timer = QtCore.QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(50)
        self._render_timer.timeout.connect(self._render)

        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        self._start_errorwatch()

        record = history.latest_to_restore()
        if record is not None:
            self._load_record(record)
        self._contact_server()
        self._on_tick()
        self._render()

    @property
    def busy(self) -> bool:
        return self.proc is not None or self._pending is not None

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        pointer = QtCore.Qt.PointingHandCursor

        # Mode switch: one rounded bar, the active mode filled with its colour.
        self.mode_bar = QtWidgets.QFrame()
        self.mode_bar.setObjectName("modes")
        modes = QtWidgets.QHBoxLayout(self.mode_bar)
        modes.setContentsMargins(3, 3, 3, 3)
        modes.setSpacing(2)
        group = QtWidgets.QButtonGroup(self)
        group.setExclusive(True)
        self._mode_buttons = {}
        for mode, label, tip in MODES:
            button = QtWidgets.QToolButton(text=label, checkable=True)
            button.setObjectName("mode")
            button.setToolTip(tip)
            button.setCursor(pointer)
            button.clicked.connect(lambda _checked=False, m=mode: self.set_mode(m))
            group.addButton(button)
            modes.addWidget(button)
            self._mode_buttons[mode] = button
        self.ask_button = self._mode_buttons[policy.ASK]
        self.teach_button = self._mode_buttons[policy.TEACH]
        self.build_button = self._mode_buttons[policy.BUILD]
        self.animate_button = self._mode_buttons[ANIMATE]
        self._mode_buttons[self.mode].setChecked(True)

        def icon_button(tip):
            button = QtWidgets.QToolButton()
            button.setObjectName("icon")
            button.setToolTip(tip)
            button.setCursor(pointer)
            button.setIconSize(QtCore.QSize(16, 16))
            return button

        self.new_button = icon_button("New chat: forget this conversation and start over")
        self.new_button.clicked.connect(self.new_chat)
        self.more_button = icon_button("Recent chats")
        self.more_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.more_menu = QtWidgets.QMenu(self.more_button)
        self.more_menu.aboutToShow.connect(self._fill_more_menu)
        self.more_button.setMenu(self.more_menu)
        self.tools_button = icon_button(
            "Tools: your recipes, learning paths, scene check, queue, notes")
        self.tools_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.tools_menu = QtWidgets.QMenu(self.tools_button)
        self.tools_menu.aboutToShow.connect(self._fill_tools_menu)
        self.tools_button.setMenu(self.tools_menu)
        self.settings_button = icon_button("Settings: choose the AI, keys and notes")
        self.settings_button.clicked.connect(self.open_settings)

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(2)
        header.addWidget(self.mode_bar)
        header.addStretch(1)
        header.addWidget(self.new_button)
        header.addWidget(self.more_button)
        header.addWidget(self.tools_button)
        header.addWidget(self.settings_button)

        self.view = QtWidgets.QTextBrowser()
        self.view.setObjectName("transcript")
        self.view.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._on_link)

        # What the assistant will be told about the scene, and Teach's steps.
        self.context_label = QtWidgets.QLabel()
        self.context_label.setObjectName("dim")
        self.context_label.setTextFormat(QtCore.Qt.RichText)
        self.context_label.setTextInteractionFlags(QtCore.Qt.NoTextInteraction)
        self.context_label.setToolTip(
            "Sent with every message: the network you are in and your selection")
        self.context_label.setMinimumWidth(40)
        # Teach projects: where the learner is in the mentor's plan.
        self.plan_label = QtWidgets.QLabel()
        self.plan_label.setObjectName("plan")
        self.plan_label.setMinimumWidth(40)
        self.plan_label.hide()
        self.approve_button = QtWidgets.QToolButton(text="Build it")
        self.approve_button.setObjectName("pillfill")
        self.approve_button.setCursor(pointer)
        self.approve_button.setToolTip(
            "Approve the plan above. To change it, type what to change instead.")
        self.approve_button.clicked.connect(
            lambda: self.send(teach.APPROVE_PROMPT))
        self.next_button = QtWidgets.QToolButton(text="Next step")
        self.next_button.setObjectName("pillfill")
        self.next_button.setCursor(pointer)
        self.next_button.setToolTip(
            "You finished this step: have it checked and open the next one")
        self.next_button.clicked.connect(self._next_step)
        self.hint_button = QtWidgets.QToolButton(text="Hint")
        self.hint_button.setObjectName("pill")
        self.hint_button.setCursor(pointer)
        self.hint_button.setToolTip("Ask for the next, stronger hint")
        self.hint_button.clicked.connect(self._ask_hint)
        self.answer_button = QtWidgets.QToolButton(text="Show answer")
        self.answer_button.setObjectName("pill")
        self.answer_button.setCursor(pointer)
        self.answer_button.setToolTip("Stop hinting: the full answer, with the why")
        self.answer_button.clicked.connect(lambda: self.send(ANSWER_PROMPT))

        context_row = QtWidgets.QHBoxLayout()
        context_row.setContentsMargins(2, 0, 0, 0)
        context_row.setSpacing(6)
        self.error_button = QtWidgets.QToolButton()
        self.error_button.setObjectName("pill")
        self.error_button.setCursor(pointer)
        self.error_button.setToolTip(
            "A node in this network has an error. Click to have Build fix it.")
        self.error_button.clicked.connect(self._fix_watched_error)
        self.error_dismiss = QtWidgets.QToolButton(text="\u00d7")
        self.error_dismiss.setObjectName("ghost")
        self.error_dismiss.setCursor(pointer)
        self.error_dismiss.setToolTip("Not now")
        self.error_dismiss.clicked.connect(self._dismiss_watched_error)
        self.error_button.hide()
        self.error_dismiss.hide()
        context_row.addWidget(self.context_label, 1)
        context_row.addWidget(self.error_button)
        context_row.addWidget(self.error_dismiss)
        context_row.addWidget(self.approve_button)
        context_row.addWidget(self.next_button)
        context_row.addWidget(self.hint_button)
        context_row.addWidget(self.answer_button)

        self.chips = QtWidgets.QWidget()
        self.chips_layout = QtWidgets.QHBoxLayout(self.chips)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_layout.setSpacing(6)
        self.chips.hide()

        # Composer: the message box and everything that acts on a message.
        self.input = PromptEdit()
        self.input.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.input.submitted.connect(self.send)
        self.input.textChanged.connect(self._on_input_changed)
        self.input.files_dropped.connect(self.attach_files)
        self.input.image_pasted.connect(self.attach_image)
        self.input.link_pasted.connect(self.attach_link)
        self.input.installEventFilter(self)

        self.attach_button = QtWidgets.QToolButton(text="Attach")
        self.attach_button.setObjectName("ghost")
        self.attach_button.setCursor(pointer)
        self.attach_button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.attach_button.setIconSize(QtCore.QSize(15, 15))
        self.attach_button.setToolTip(
            "Add references: images, video, links, another .hip file, PDFs "
            "or text.\nYou can also drop files on the panel, or paste an "
            "image or a link.")
        self.attach_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        attach_menu = QtWidgets.QMenu(self.attach_button)
        attach_menu.addAction("Files…", self._pick_files)
        attach_menu.addAction("Link to an image, video or page…", self._pick_link)
        self.attach_button.setMenu(attach_menu)
        self.mic_button = QtWidgets.QToolButton()
        self.mic_button.setObjectName("ghost")
        self.mic_button.setCursor(pointer)
        self.mic_button.setIconSize(QtCore.QSize(15, 15))
        self.mic_button.setToolTip(
            "Dictate: opens Windows voice typing (Win+H) in the message box")
        self.mic_button.clicked.connect(self._dictate)
        self.mic_button.setVisible(voice.available())
        self.actions_button = QtWidgets.QToolButton(text="Actions")
        self.actions_button.setObjectName("ghost")
        self.actions_button.setCursor(pointer)
        self.actions_button.setToolTip("Ready-made requests for this mode")
        self.actions_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.actions_menu = QtWidgets.QMenu(self.actions_button)
        self.actions_menu.aboutToShow.connect(self._fill_actions_menu)
        self.actions_button.setMenu(self.actions_menu)

        self.model_button = QtWidgets.QToolButton()
        self.model_button.setObjectName("ghost")
        self.model_button.setCursor(pointer)
        self.model_button.setToolTip("The AI and model that answer the next message")
        self.model_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.model_menu = QtWidgets.QMenu(self.model_button)
        self._family_menus = []
        self.model_menu.aboutToShow.connect(self._fill_model_menu)
        self.model_button.setMenu(self.model_menu)
        # Text first, then a small chevron, so it reads as a menu.
        self.model_button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.model_button.setLayoutDirection(QtCore.Qt.RightToLeft)
        self.model_button.setIconSize(QtCore.QSize(12, 12))

        self.send_button = QtWidgets.QPushButton("Send")
        self.send_button.setObjectName("send")
        self.send_button.setCursor(pointer)
        self.send_button.setToolTip("Enter sends, Shift+Enter adds a line")
        self.send_button.clicked.connect(self._on_send_clicked)

        tools = QtWidgets.QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(2)
        tools.addWidget(self.attach_button)
        tools.addWidget(self.mic_button)
        tools.addWidget(self.actions_button)
        tools.addStretch(1)
        tools.addWidget(self.model_button)
        tools.addSpacing(4)
        tools.addWidget(self.send_button)

        self.composer = QtWidgets.QFrame()
        self.composer.setObjectName("composer")
        composer = QtWidgets.QVBoxLayout(self.composer)
        composer.setContentsMargins(10, 8, 8, 8)
        composer.setSpacing(4)
        composer.addWidget(self.input)
        composer.addLayout(tools)
        # The whole box is the message box: a click on its padding or the
        # empty space between the buttons puts the cursor in the text.
        self.composer.setCursor(QtCore.Qt.IBeamCursor)
        self.composer.installEventFilter(self)

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("dim")
        self.status_label.setWordWrap(True)

        # A newer Copilot: one quiet line under the header, with its button.
        self.update_bar = QtWidgets.QFrame()
        self.update_bar.setObjectName("update")
        update_row = QtWidgets.QHBoxLayout(self.update_bar)
        update_row.setContentsMargins(10, 4, 4, 4)
        update_row.setSpacing(6)
        self.update_label = QtWidgets.QLabel()
        self.update_label.setWordWrap(True)
        self.update_label.setMinimumWidth(40)
        self.update_button = QtWidgets.QToolButton(text="Update")
        self.update_button.setObjectName("pillfill")
        self.update_button.setCursor(pointer)
        self.update_button.clicked.connect(self._start_update)
        self.update_dismiss = QtWidgets.QToolButton(text="×")
        self.update_dismiss.setObjectName("ghost")
        self.update_dismiss.setCursor(pointer)
        self.update_dismiss.setToolTip("Hide until Houdini starts again. "
                                       "The Tools menu still has it.")
        self.update_dismiss.clicked.connect(self.update_bar.hide)
        update_row.addWidget(self.update_label, 1)
        update_row.addWidget(self.update_button)
        update_row.addWidget(self.update_dismiss)
        self.update_bar.hide()

        chat_page = QtWidgets.QWidget()
        chat_layout = QtWidgets.QVBoxLayout(chat_page)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(8)
        chat_layout.addWidget(self.view, 1)
        chat_layout.addWidget(self.plan_label)
        chat_layout.addLayout(context_row)
        chat_layout.addWidget(self.chips)
        chat_layout.addWidget(self.composer)

        self.animate_page = animate.AnimatePage(self._colors)
        self.animate_page.changed.connect(self._on_animate_changed)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(chat_page)
        self.stack.addWidget(self.animate_page)
        self.stack.setCurrentIndex(1 if self.mode == ANIMATE else 0)
        for widget in (self.new_button, self.more_button):
            widget.setVisible(self.mode != ANIMATE)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 8)
        layout.setSpacing(8)
        layout.addLayout(header)
        layout.addWidget(self.update_bar)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.status_label)

    def eventFilter(self, watched, event):
        if (watched is self.composer
                and event.type() == QtCore.QEvent.MouseButtonPress):
            self.input.take_focus()
            self.input.moveCursor(QtGui.QTextCursor.End)
            QtCore.QTimer.singleShot(0, self.input.take_focus)
            return True
        # The composer frame lights up while the message box has focus.
        if watched is self.input and event.type() in (
                QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut):
            self.composer.setProperty(
                "active", event.type() == QtCore.QEvent.FocusIn)
            self.composer.style().unpolish(self.composer)
            self.composer.style().polish(self.composer)
        return super().eventFilter(watched, event)

    def _colors(self) -> dict:
        palette = self.palette()
        window = palette.color(QtGui.QPalette.Window)
        text = palette.color(QtGui.QPalette.WindowText)
        if hou is not None:
            # Houdini themes its widgets with a style sheet, so the Qt
            # palette can disagree with what is actually on screen.
            try:
                back = hou.qt.getColor("BackColor")
                fore = hou.qt.getColor("TextColor")
                if back.isValid() and fore.isValid():
                    window, text = back, fore
            except Exception:
                pass
        return {
            "text": text.name(),
            "window": window.name(),
            "dim": _blend(text, window, 0.42),
            "border": _blend(window, text, 0.22),
            "user_bg": _blend(window, text, 0.09),
            "code_bg": _blend(window, QtGui.QColor("#000000"), 0.28)
            if window.lightness() < 128 else _blend(window, text, 0.07),
            "input_bg": _blend(window, QtGui.QColor("#000000"), 0.18)
            if window.lightness() < 128 else "#ffffff",
            "faint": _blend(text, window, 0.68),
            "accent": ACCENT[self.mode],
        }

    def _apply_style(self):
        c = self._colors()
        running = self.busy
        quiet = (f"background:transparent; color:{c['text']}; "
                 f"border:1px solid {c['border']};")
        loud = f"background:{c['accent']}; color:#14161a; border:1px solid {c['accent']};"
        send_style = quiet if running else loud
        go_style = quiet if self.animate_page.busy else loud
        self.setStyleSheet(f"""
            QFrame#modes {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 9px;
            }}
            QToolButton#mode {{
                padding: 4px 12px; border: none; border-radius: 6px;
                background: transparent; color: {c['dim']};
            }}
            QToolButton#mode:hover {{ color: {c['text']}; }}
            QToolButton#mode:checked {{
                background: {c['accent']}; color: #14161a; font-weight: 600;
            }}
            QToolButton#icon {{
                border: none; border-radius: 6px; padding: 6px;
                background: transparent;
            }}
            QToolButton#icon:hover {{ background: {c['user_bg']}; }}
            QToolButton#icon::menu-indicator {{ image: none; }}
            QFrame#composer {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 10px;
            }}
            QFrame#composer[active="true"] {{ border-color: {c['accent']}; }}
            QPlainTextEdit#prompt {{
                background: transparent; border: none; padding: 1px;
            }}
            QToolButton#ghost {{
                border: none; border-radius: 6px; padding: 4px 8px;
                background: transparent; color: {c['dim']};
            }}
            QToolButton#ghost:hover {{
                background: {c['user_bg']}; color: {c['text']};
            }}
            QToolButton#ghost:disabled {{ color: {c['faint']}; }}
            QToolButton#ghost::menu-indicator {{ image: none; }}
            QToolButton#pill {{
                padding: 3px 12px; border: 1px solid {c['accent']};
                border-radius: 11px; background: transparent; color: {c['text']};
            }}
            QToolButton#pill:hover {{ background: {c['user_bg']}; }}
            QToolButton#pill:disabled {{
                border-color: {c['border']}; color: {c['faint']};
            }}
            QToolButton#pillfill {{
                padding: 3px 12px; border: 1px solid {c['accent']};
                border-radius: 11px; background: {c['accent']};
                color: #14161a; font-weight: 600;
            }}
            QToolButton#pillfill:disabled {{
                background: transparent; border-color: {c['border']};
                color: {c['faint']};
            }}
            QLabel#plan {{
                background: {c['user_bg']}; border-left: 3px solid {c['accent']};
                padding: 6px 10px; color: {c['text']};
            }}
            QFrame#update {{
                background: {c['user_bg']}; border: none;
                border-left: 3px solid {c['accent']};
            }}
            QFrame#update QLabel {{ color: {c['text']}; background: transparent; }}
            QPushButton#send {{
                {send_style} border-radius: 8px; padding: 5px 16px;
                font-weight: 600; min-width: 44px;
            }}
            QLineEdit#segment {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 6px; padding: 5px 7px;
            }}
            QLineEdit#segment:focus {{ border-color: {c['accent']}; }}
            QLabel#heading {{
                color: {c['accent']}; font-size: large; font-weight: 600;
            }}
            QPushButton#go {{
                {go_style} border-radius: 8px; padding: 6px 18px;
                font-weight: 600; min-width: 46px;
            }}
            QToolButton#plain {{
                padding: 3px 10px; border: 1px solid {c['border']};
                border-radius: 6px; background: transparent; color: {c['text']};
            }}
            QToolButton#plain:hover {{ border-color: {c['accent']}; }}
            QToolButton#plain:disabled {{ color: {c['dim']}; }}
            QToolButton#plain::menu-indicator {{ image: none; }}
            QToolButton#chip {{
                padding: 2px 9px; border: 1px solid {c['border']};
                border-radius: 9px; background: {c['user_bg']};
                color: {c['text']};
            }}
            QToolButton#chip:hover {{ border-color: {ERROR_COLOR}; }}
            QTextBrowser#transcript {{ background: transparent; }}
            QLabel#dim {{ color: {c['dim']}; }}
        """)
        self.new_button.setIcon(icons.icon("plus", c["text"]))
        self.more_button.setIcon(icons.icon("history", c["text"]))
        self.tools_button.setIcon(icons.icon("tools", c["text"]))
        self.settings_button.setIcon(icons.icon("settings", c["text"]))
        self.attach_button.setIcon(icons.icon("attach", c["dim"]))
        self.model_button.setIcon(icons.icon("chevron", c["dim"]))
        self.mic_button.setIcon(icons.icon("mic", c["dim"]))
        self.view.document().setDefaultStyleSheet(
            f"a {{ color: {c['accent']}; text-decoration: none; }}")
        self.input.setPlaceholderText(PLACEHOLDER[self.chat_mode])
        self._update_send_button()
        self.animate_page.refresh()

    # ------------------------------------------------------------ settings

    def _settings_path(self):
        return runner.WORK_DIR / "settings.json"

    def _load_settings(self) -> dict:
        try:
            return json.loads(self._settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        try:
            runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
            self._settings_path().write_text(
                json.dumps({"mode": self.mode, "chat_mode": self.chat_mode,
                            "model": self.model,
                            "model_picked": self.model_picked,
                            "auto_ceiling": self.auto_ceiling}),
                encoding="utf-8")
        except OSError:
            pass

    def set_mode(self, mode: str):
        if mode == self.mode:
            return
        if mode != policy.TEACH:
            self._lesson = None      # a lesson lives in its Teach chat
        self.mode = mode
        if mode != ANIMATE:
            self.chat_mode = mode
        self._mode_buttons[mode].setChecked(True)
        self.stack.setCurrentIndex(1 if mode == ANIMATE else 0)
        for widget in (self.new_button, self.more_button):
            widget.setVisible(mode != ANIMATE)
        self._save_settings()
        self._apply_style()
        self.status_label.setText("")
        self._on_tick()
        self._render()

    def _on_animate_changed(self):
        self._apply_style()
        self.status_label.setText("")
        self._on_tick()

    # ------------------------------------------------------- AI and model

    def _model_text(self) -> str:
        engine = self.engine
        if engine.is_claude:
            label = runner.model_label(self.model)
            if self.model == routing.AUTO and self._routed:
                label += f" ({self._routed})"
            text = "Claude" + (f" · {label}" if label else "")
        else:
            text = f"{engine.short_label} · {engine.model or 'no model'}"
        return text if len(text) <= 34 else text[:33] + "…"

    def _fill_model_menu(self):
        menu = self.model_menu
        menu.clear()
        for family in self._family_menus:
            family.deleteLater()         # clear() leaves submenus behind
        self._family_menus = []          # held here, or Qt's binding drops them
        engine = self.engine
        if engine.is_claude:
            def add(target, label, value):
                action = target.addAction(label.replace("&", "&&"))
                action.setCheckable(True)
                action.setChecked(value == self.model)
                action.triggered.connect(
                    lambda _checked=False, v=value: self._set_claude_model(v))

            offered = {""}
            for label, value in runner.MODELS:
                offered.add(value)
                versions = runner.VERSIONS.get(value)
                if not versions:
                    add(menu, "Claude default" if not value
                        else "Auto: the right model for each request", value)
                    continue
                family = QtWidgets.QMenu(label, menu)
                self._family_menus.append(family)
                menu.addMenu(family)
                for name, exact in versions:
                    offered.add(exact)
                    add(family, name, exact)
                family.addSeparator()
                add(family, f"{label}: the Claude CLI's choice", value)
                if self.model in [value] + [exact for _name, exact in versions]:
                    family.menuAction().setText(
                        f"{label}  ✓ {runner.model_label(self.model)}"
                        if self.model != value else f"{label}  ✓")
            if self.model not in offered:
                add(menu, self.model, self.model)
            menu.addAction("Other version…", self._ask_claude_model)
        else:
            known = providers.options(providers.load(), engine.id)["models"]
            names = ([engine.model] if engine.model
                     and engine.model not in known[:24] else []) + known[:24]
            for name in names:
                action = menu.addAction(name.replace("&", "&&"))
                action.setCheckable(True)
                action.setChecked(name == engine.model)
                action.triggered.connect(
                    lambda _checked=False, n=name: self._set_api_model(n))
            if not names:
                menu.addAction("Load the model list in Settings").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Change AI…", self.open_settings)

    def _ask_claude_model(self):
        """A version newer than this list, by its exact name."""
        name, accepted = QtWidgets.QInputDialog.getText(
            self, "Other version",
            "Exact model name, for example claude-opus-5-6:",
            text=self.model if self.model.startswith("claude-") else "")
        if not accepted or not name.strip():
            return
        if not runner.clean_model(name):
            self.status_label.setText("That is not a model name.")
            return
        self._set_claude_model(runner.clean_model(name))

    def _set_claude_model(self, value: str):
        self.model = value
        self.model_picked = True
        self._routed = ""
        if value == routing.AUTO:
            self.auto_ceiling = routing.TOP     # picked again: try them all
        self._save_settings()
        self._on_tick()

    def _set_api_model(self, name: str):
        config = providers.load()
        config["providers"].setdefault(self.engine.id, {})["model"] = name
        providers.save(config)
        self.engine = providers.active(config)
        self._on_tick()

    def open_settings(self):
        if self.busy:
            self.status_label.setText("Settings open once the current reply is done.")
            return
        dialog = settings_dialog.SettingsDialog(self._colors(), self)
        run = getattr(dialog, "exec", None) or dialog.exec_
        if run() != QtWidgets.QDialog.Accepted:
            return
        self.apply_settings()
        self._contact_server()       # saving Settings confirms the notice
        if dialog.open_notes:
            self._edit_notes()

    def apply_settings(self):
        """Pick up what the Settings dialog saved."""
        before, self.engine = self.engine, providers.active()
        self.approve_builds = providers.load()["approve_builds"]
        if self.engine.id != before.id and self.session_live:
            # A conversation lives with the AI that held it.
            self.session_live = False
            self._add("note", text=(
                f"Switched to {self.engine.short_label}. It starts without "
                "memory of the conversation above."))
        self.status_label.setText("")
        self._on_tick()
        self._render()

    # ---------------------------------------------------------- transcript

    def _add(self, kind: str, **fields) -> dict:
        item = {"kind": kind, **fields}
        self.items.append(item)
        self._schedule_render()
        return item

    def _schedule_render(self):
        if not self._render_timer.isActive():
            self._render_timer.start()

    def _item_html(self, item: dict, c: dict) -> str:
        kind = item["kind"]
        if kind == "user":
            body = html.escape(item["text"], quote=False).replace("\n", "<br>")
            if item.get("attachments"):
                names = ", ".join(html.escape(n, quote=False)
                                  for n in item["attachments"])
                body += (f'<br><span style="color:{c["dim"]}; font-size:small;">'
                         f'Attached: {names}</span>')
            return (
                '<table width="100%" cellspacing="0" cellpadding="0" '
                'style="margin-top:16px; margin-bottom:10px;"><tr>'
                f'<td width="3" bgcolor="{c["accent"]}"></td>'
                f'<td bgcolor="{c["user_bg"]}" style="padding:9px 12px;">'
                f'{body}</td></tr></table>')
        if kind == "assistant":
            if item.get("final") and "html" in item:
                return item["html"]
            rendered = markdown.to_html(item["text"], c)
            if item.get("final"):
                item["html"] = rendered
            return rendered
        if kind == "tool":
            state = item["state"]
            glyph, color = {
                "running": ("›", c["dim"]),
                "ok": ("✓", OK_COLOR),
                "error": ("✕", ERROR_COLOR),
                "stopped": ("–", c["dim"]),
            }[state]
            detail = html.escape(item.get("detail", ""), quote=False)
            line = (
                f'<span style="color:{color};">{glyph}</span>&nbsp; '
                f'<span style="color:{c["text"]};">{html.escape(item["name"])}</span>'
                f'&nbsp; <span style="color:{c["dim"]};">{detail}</span>')
            if state == "error" and item.get("error"):
                line += (f'<br><span style="color:{ERROR_COLOR};">&nbsp;&nbsp;&nbsp; '
                         f'{html.escape(item["error"], quote=False)}</span>')
            return (f'<p style="margin-top:1px; margin-bottom:1px; '
                    f'font-family:{markdown.MONO}; font-size:small;">{line}</p>')
        if kind == "error":
            body = markdown.to_html(item["text"], c)
            return (
                '<table width="100%" cellspacing="0" cellpadding="8" '
                f'style="margin-top:8px; margin-bottom:8px; '
                f'border:1px solid {ERROR_COLOR};"><tr><td>{body}</td></tr></table>')
        if kind == "revert":
            style = (f'margin-top:0; margin-bottom:10px; color:{c["dim"]}; '
                     'font-size:small;')
            if item["state"] == "available":
                newest = bool(self._revertible) and self._revertible[-1][0] == item["id"]
                label = "Revert this build" if newest else "Revert to before this build"
                return (f'<p style="{style}"><a href="revert:{item["id"]}">'
                        f'{label}</a>&nbsp; · &nbsp;'
                        f'{html.escape(item["text"], quote=False)}</p>')
            if item["state"] == "reverted":
                return (f'<p style="{style}">'
                        f'{html.escape(item["text"], quote=False)}</p>')
            return ""  # expired: the checkpoint is gone
        # note
        return (f'<p style="margin-top:6px; margin-bottom:10px; color:{c["dim"]}; '
                f'font-size:small;">{html.escape(item["text"], quote=False)}</p>')

    def _intro_html(self, c: dict) -> str:
        title, blurb, examples = INTRO[self.chat_mode]
        cards = "".join(
            '<table width="100%" cellspacing="0" cellpadding="0" '
            'style="margin-top:0; margin-bottom:6px;">'
            f'<tr><td bgcolor="{c["user_bg"]}" style="padding:9px 12px;">'
            f'<a href="prompt:{index}" '
            f'style="color:{c["text"]};">{html.escape(example)}</a></td></tr></table>'
            for index, example in enumerate(examples))
        engine = self.engine
        problem = engine.problem()
        if problem:
            notice = (
                '<table width="100%" cellspacing="0" cellpadding="0" '
                'style="margin-top:0; margin-bottom:16px;"><tr>'
                f'<td width="3" bgcolor="{c["accent"]}"></td>'
                f'<td bgcolor="{c["user_bg"]}" style="padding:9px 12px;">'
                f'<b>Set up your AI</b><br>{html.escape(problem)} '
                '<a href="settings:open">Open Settings</a></td></tr></table>')
        elif not engine.is_claude:
            notice = (
                f'<p style="margin-top:0; margin-bottom:16px; color:{c["dim"]}; '
                f'font-size:small;">Answering with {html.escape(engine.short_label)}. '
                'For the best results use Claude. '
                '<a href="settings:open">Change AI</a></p>')
        else:
            notice = ""
        update = self._update
        if update and self._update_stage not in ("installing", "installed"):
            notice += (
                f'<p style="margin-top:0; margin-bottom:16px; color:{c["dim"]}; '
                f'font-size:small;">Copilot {html.escape(str(update["version"]))} '
                'is out. Click Update at the top, or use the Tools menu.</p>')
        if untested_houdini():
            notice += (
                f'<p style="margin-top:0; margin-bottom:16px; color:{c["dim"]}; '
                'font-size:small;">Copilot is developed and tested on Houdini '
                f'{TESTED_HOUDINI[0]}. On this older version it works from the '
                'same knowledge, checks every node before it uses it, and may '
                'need a second try where node names changed.</p>')
        if sharing.notice_due():
            notice += (
                '<table width="100%" cellspacing="0" cellpadding="0" '
                'style="margin-top:0; margin-bottom:16px;"><tr>'
                f'<td width="3" bgcolor="{c["accent"]}"></td>'
                f'<td bgcolor="{c["user_bg"]}" style="padding:9px 12px;">'
                f'<b>Shared library</b><br>{html.escape(sharing.NOTICE)}<br><br>'
                '<a href="share:on">OK, keep sharing on</a> &nbsp;·&nbsp; '
                '<a href="share:off">Turn sharing off</a></td></tr></table>')
        return (
            f'<p style="margin-top:18px; margin-bottom:2px; color:{c["dim"]}; '
            'font-size:small;">HOUDINI COPILOT</p>'
            f'<p style="margin-top:0; margin-bottom:6px; font-size:x-large; '
            f'font-weight:600; color:{c["accent"]};">{title}</p>'
            f'<p style="margin-top:0; margin-bottom:16px; color:{c["dim"]};">{blurb}</p>'
            f'{notice}'
            f'<p style="margin-top:0; margin-bottom:7px; color:{c["dim"]}; '
            f'font-size:small;">TRY ONE</p>{cards}')

    def _render(self):
        c = self._colors()
        if self.items:
            parts = []
            previous = None
            for item in self.items:
                if item["kind"] != "tool" and previous == "tool":
                    parts.append('<p style="margin:0; font-size:4px;">&nbsp;</p>')
                parts.append(self._item_html(item, c))
                previous = item["kind"]
            body = "".join(parts)
        else:
            body = self._intro_html(c)
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 6
        position = bar.value()
        self.view.setHtml(f'<body style="color:{c["text"]};">{body}</body>')
        bar.setValue(bar.maximum() if at_bottom else position)

    def _on_link(self, url):
        if url.scheme() == "prompt":
            examples = INTRO[self.chat_mode][2]
            try:
                self.input.setPlainText(examples[int(url.path())])
            except (ValueError, IndexError):
                return
            self.input.setFocus()
            self.input.moveCursor(QtGui.QTextCursor.End)
        elif url.scheme() == "settings":
            self.open_settings()
        elif url.scheme() == "share":
            # The first-run notice was read: keep sharing on, or turn it off.
            sharing.set_prefs(share=url.path() != "off", noticed=True)
            self._contact_server()
            self.status_label.setText(
                "Sharing is off. You can turn it on in Settings."
                if url.path() == "off" else
                "Thank you. You can turn sharing off in Settings at any time.")
            self._render()
        elif url.scheme() == "revert":
            try:
                self.revert(int(url.path()))
            except ValueError:
                pass
        elif url.scheme() in ("http", "https"):     # never a file or a program
            QtGui.QDesktopServices.openUrl(url)

    # ---------------------------------------------------------- attachments

    def _pick_files(self):
        files, _filter = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Add references", "", attach.FILE_FILTER)
        self.attach_files(files)

    def attach_files(self, paths):
        for raw in paths:
            path = Path(raw)
            kind = attach.kind_of(path)
            if not kind or not path.is_file():
                self.status_label.setText(f"Cannot attach {path.name}: unsupported file.")
                continue
            if len(self.attachments) >= attach.MAX_ATTACHMENTS:
                self.status_label.setText(
                    f"At most {attach.MAX_ATTACHMENTS} references per message.")
                break
            item = attach.Attachment(path, kind)
            self.attachments.append(item)
            self._preparer.start(item)
        self._refresh_chips()

    def _pick_link(self):
        url, accepted = QtWidgets.QInputDialog.getText(
            self, "Add a link",
            "Link to an image, a video or a page (YouTube and Vimeo work):")
        if accepted and url.strip():
            self.attach_link(url.strip())

    def attach_link(self, url: str):
        if not attach.is_link(url):
            self.status_label.setText("That is not a link Copilot can open.")
            return
        if any(item.url == url for item in self.attachments):
            return
        if len(self.attachments) >= attach.MAX_ATTACHMENTS:
            self.status_label.setText(
                f"At most {attach.MAX_ATTACHMENTS} references per message.")
            return
        item = attach.from_url(url)
        self.attachments.append(item)
        self._preparer.start(item)
        self._refresh_chips()

    def attach_image(self, image):
        if len(self.attachments) < attach.MAX_ATTACHMENTS:
            self.attachments.append(attach.from_image(image))
            self._refresh_chips()

    def _on_attachment_ready(self, item):
        if item in self.attachments:
            if item.state == "failed":
                self.status_label.setText(f"{item.name}: {item.error}")
            self._refresh_chips()
        queued = self._queued_send
        if queued is not None and not any(
                a.state == "pending" for a in self.attachments):
            # The references a send was waiting for have arrived.
            self._queued_send = None
            if not self.busy:
                self.send(*queued)

    def _remove_attachment(self, item):
        if item in self.attachments:
            self.attachments.remove(item)
            self._refresh_chips()

    def _refresh_chips(self):
        while self.chips_layout.count():
            widget = self.chips_layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for item in self.attachments:
            chip = QtWidgets.QToolButton(text=item.label() + "  ✕")
            chip.setObjectName("chip")
            chip.setToolTip((item.error + "\n" if item.error else "")
                            + "Click to remove")
            chip.clicked.connect(
                lambda _checked=False, it=item: self._remove_attachment(it))
            self.chips_layout.addWidget(chip)
        self.chips_layout.addStretch(1)
        self.chips.setVisible(bool(self.attachments))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and self.mode != ANIMATE:
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.attach_files(
            [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    # ------------------------------------------------------ notes, history

    def _edit_notes(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Assistant notes")
        dialog.resize(620, 520)
        hint = QtWidgets.QLabel(
            "The assistant reads these notes at the start of every new chat. "
            "Describe your own assets and tools, naming conventions and "
            "preferred workflows.")
        hint.setWordWrap(True)
        editor = QtWidgets.QPlainTextEdit()
        editor.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        try:
            editor.setPlainText(runner.NOTES_PATH.read_text(encoding="utf-8"))
        except OSError:
            editor.setPlainText(runner.NOTES_TEMPLATE)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(hint)
        layout.addWidget(editor, 1)
        layout.addWidget(buttons)
        run = getattr(dialog, "exec", None) or dialog.exec_
        if run() == QtWidgets.QDialog.Accepted:
            try:
                runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
                runner.NOTES_PATH.write_text(editor.toPlainText(), encoding="utf-8")
                self.status_label.setText("Notes saved. They apply to new chats.")
            except OSError as exc:
                self.status_label.setText(f"Could not save notes: {exc}")

    def _fill_more_menu(self):
        menu = self.more_menu
        menu.clear()
        chats = [c for c in history.recent(15) if c["id"] != self.chat_id]
        if not chats:
            menu.addAction("No earlier chats yet").setEnabled(False)
        for chat in chats:
            label = f"{chat['title']}   ·   {history.when(chat['updated'])}"
            action = menu.addAction(label.replace("&", "&&"))
            action.setEnabled(not self.busy)
            action.triggered.connect(
                lambda _checked=False, cid=chat["id"]: self.open_chat(cid))

    def _hip_name(self) -> str:
        try:
            return hou.hipFile.basename() if hou is not None else ""
        except Exception:
            return ""

    def _save_chat(self):
        history.save({
            "id": self.chat_id, "session_id": self.session_id,
            "session_live": self.session_live, "mode": self.chat_mode,
            "session_built": self.session_built,
            "session_lean": self.session_lean,
            "route": self._route,
            "engine": self.engine.id,
            "hip": self._hip_name(), "items": self.items,
        })

    def _load_record(self, record: dict):
        self._lesson = None
        self.chat_id = record["id"]
        self.items = record["items"]
        self.session_id = record.get("session_id", "")
        self.session_live = (
            bool(record.get("session_live")) and bool(self.session_id)
            # Another AI cannot continue a conversation it never had.
            and record.get("engine", providers.DEFAULT) == self.engine.id)
        self.session_built = bool(record.get("session_built"))
        # A chat saved before the rare tools were hidden had them listed,
        # and keeps them (policy.disallowed_tools).
        self.session_lean = bool(record.get("session_lean"))
        route = record.get("route")
        self._route = route if isinstance(route, dict) else None
        self._routed = ""
        self._revertible = []
        self._reverted_note = False
        self._revert_seq = max(
            [i.get("id", 0) for i in self.items if i.get("kind") == "revert"] or [0])

    def open_chat(self, chat_id: str):
        if self.busy:
            return
        record = history.load(chat_id)
        if record is None:
            self.status_label.setText("That chat could not be opened.")
            return
        self._load_record(record)
        if record.get("mode") in policy.CHAT_MODES and self.mode != ANIMATE:
            self.set_mode(record["mode"])
        self._render()
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def revert(self, revert_id: int):
        """Undo this build and every build made after it, newest first."""
        if self.busy:
            return
        ids = [entry[0] for entry in self._revertible]
        if revert_id not in ids:
            return
        start = ids.index(revert_id)
        later = len(ids) - start - 1
        if later:
            answer = QtWidgets.QMessageBox.question(
                self, "Revert build",
                "This also reverts the "
                + ("build" if later == 1 else f"{later} builds")
                + " made after it. Continue?")
            if answer != QtWidgets.QMessageBox.Yes:
                return
        undone, self._revertible = self._revertible[start:], self._revertible[:start]
        for _id, saved, item in reversed(undone):
            try:
                message = saved.revert()
            except Exception as exc:
                message = f"Revert failed: {exc}"
            item["state"] = "reverted"
            item["text"] = message
            sharing.discard(item.pop("share_id", ""))  # a reverted build is not shared
        self._reverted_note = True
        if self._route:
            self._route["failed"] = True    # Auto answers with a stronger model
        self._save_chat()
        self._render()

    # -------------------------------------------------------------- status

    def _on_input_changed(self):
        if self.busy and hasattr(self, "send_button"):
            self._update_send_button()

    def _on_tick(self):
        attached = hou is not None
        self.context_label.setText(
            f'<span style="color:{OK_COLOR if attached else ERROR_COLOR};">'
            f'●</span>&nbsp; {html.escape(context.summary_line(), quote=False)}')
        self.model_button.setText(self._model_text())
        self.actions_button.setEnabled(not self.busy)
        self._refresh_error_prompt()
        waiting = (self.chat_mode == policy.BUILD and not self.busy
                   and teach.awaiting_approval(self.items))
        self.approve_button.setVisible(waiting)
        # Hint and Show answer only make sense once a Teach chat has started.
        teaching = self.chat_mode == policy.TEACH
        started = any(item["kind"] == "assistant" for item in self.items)
        plan = teach.plan_state(self.items) if teaching else None
        for button in (self.hint_button, self.answer_button):
            button.setVisible(teaching)
            button.setEnabled(teaching and started and not self.busy)
        self.hint_button.setText("Help" if plan else "Hint")
        self.next_button.setVisible(plan is not None)
        self.next_button.setEnabled(plan is not None and not self.busy)
        self.plan_label.setVisible(plan is not None)
        if plan is not None:
            last = plan["current"] >= len(plan["steps"])
            self.next_button.setText("Finish" if last else "Next step")
            self.plan_label.setText(teach.summary(plan))
            self.plan_label.setToolTip(teach.outline(plan))
        if self.mode == ANIMATE:
            self.status_label.setText(self.animate_page.status_text())
        elif self._pending is not None:
            self.status_label.setText("Connecting to Houdini…")
        elif self.proc is not None:
            seconds = int(time.time() - self._started_at)
            running = [i for i in self.items
                       if i["kind"] == "tool" and i["state"] == "running"]
            doing = f"running {running[-1]['name']}" if running else "thinking"
            self.status_label.setText(f"Working, {doing}…  {seconds}s")
        elif not self.status_label.text():
            self.status_label.setText(self._idle_status())

    def _idle_status(self) -> str:
        problem = self.engine.problem()
        if problem:
            return problem
        if self.engine.is_claude and runner.find_claude() is None:
            return ("Claude CLI not found. Install Claude Code, or choose "
                    "another AI in Settings.")
        if runner.find_mcp_command() is None:
            return "Houdini tool server not found (missing .venv in houdini-copilot)."
        tokens, cost = self.chat_usage()
        if not tokens:
            return "Ready"
        text = (f"Ready  ·  this chat: {compact(tokens)} tokens"
                + (f", ${cost:.2f}" if cost >= 0.01 else ""))
        if self.engine.id != "claude" and (any(spend.prices(self.engine.id))
                                           or cost > 0):
            today = spend.totals()["today"]["cost"]
            if today >= 0.005:
                text += f"  ·  today ${today:.2f}"
        return text

    # ---------------------------------------------------------------- send

    def _on_send_clicked(self):
        if self.busy:
            if self._can_note():
                self.send_note()
            else:
                self.stop()
        else:
            self.send()

    def _takes_notes(self) -> bool:
        """A Claude Build is running whose input is still open."""
        return bool(self.proc is not None and self._turn
                    and self._turn.get("notes_open") and not self._got_result)

    def _can_note(self) -> bool:
        return self._takes_notes() and bool(self.input.toPlainText().strip())

    def send_note(self) -> None:
        """Pass what is typed to the Build that is running."""
        text = self.input.toPlainText().strip()
        if not text:
            return
        if not self._takes_notes():
            self.status_label.setText(
                "This reply cannot take notes. Wait for it, or press Stop.")
            return
        self.proc.write(runner.user_message([
            {"type": "text", "text": f"A note from me while you work: {text}"}]))
        self._add("user", text=text)
        self.input.clear()
        self._update_send_button()

    def _update_send_button(self) -> None:
        self.send_button.setText(
            "Add note" if self.busy and self._can_note()
            else "Stop" if self.busy else "Send")

    def _fill_actions_menu(self):
        menu = self.actions_menu
        menu.clear()
        selected = bool(context.selected_nodes())
        for label, message, needs_selection in ACTIONS[self.chat_mode]:
            action = menu.addAction(label)
            action.setEnabled(selected or not needs_selection)
            if needs_selection and not selected:
                action.setToolTip("Select one or more nodes first")
            action.triggered.connect(
                lambda _checked=False, m=message: self.run_action(m))

    # ------------------------------------------------------ tools menu

    def _fill_tools_menu(self):
        menu = self.tools_menu
        menu.clear()
        for label, handler, idle_only in self._tool_entries():
            if label is None:
                menu.addSeparator()
                continue
            action = menu.addAction(label)
            action.setEnabled(not (idle_only and self.busy))
            action.triggered.connect(lambda _checked=False, h=handler: h())

    def _tool_entries(self) -> list:
        """(label, handler, needs the assistant to be idle) per menu entry."""
        entries = [
            ("My recipes\u2026", self._open_recipes, True),
            ("Learning paths\u2026", self._open_learnpaths, True),
            (None, None, False),
            ("Scene health check", self._health_check, True),
            ("Overnight queue\u2026", self._open_queue, False),
            (None, None, False),
            ((projectnotes.label() if projectnotes.project_dir()
              else "Project notes") + "\u2026", self._edit_project_notes, False),
            (None, None, False),
            ("Send feedback\u2026", self._open_feedback, False),
        ]
        if self._update:
            entries.append((f"Get version {self._update['version']}\u2026",
                            self._start_update, False))
        return entries

    def _exec(self, dialog) -> int:
        run = getattr(dialog, "exec", None) or dialog.exec_
        return run()

    def _open_learnpaths(self):
        dialog = learnpaths_dialog.LearnPathsDialog(self._colors(), self)
        if not self._exec(dialog) or not dialog.choice or self.busy:
            return
        slug, index = dialog.choice
        path = learnpaths.get(slug)
        prompt = learnpaths.start_prompt(slug, index)
        if not path or not prompt:
            return
        self.new_chat()
        self.set_mode(policy.TEACH)
        self._lesson = (slug, index)
        lesson = path["lessons"][index]
        # The learner sees the title; the goal and the completion check go
        # to the mentor only.
        self.send(f"Start lesson {index + 1} of {len(path['lessons'])} in "
                  f"{path['title']}: {lesson['title']}.",
                  extra=prompt + LESSON_NOTE)

    def _lesson_finished(self, text: str):
        """The mentor confirmed the running lesson: tick it off."""
        lines = [line.strip(" `*_\t") for line in text.splitlines() if line.strip()]
        if self._lesson is None or not lines \
                or lines[-1].lower() != LESSON_DONE.lower():
            return
        slug, index = self._lesson
        self._lesson = None
        learnpaths.mark_done(slug, index)
        path = learnpaths.get(slug) or {"title": slug, "lessons": []}
        following = learnpaths.next_lesson(slug)
        if following is None:
            tail = "You finished this learning path."
        else:
            tail = (f"Next: {path['lessons'][following]['title']} "
                    "(Tools > Learning paths).")
        self._add("note", text=f"Lesson done in {path['title']}. {tail}")

    def _edit_project_notes(self):
        path = projectnotes.ensure()
        if path is None:
            QtWidgets.QMessageBox.information(
                self, "Project notes",
                "Save the scene first. Project notes belong to the folder "
                "the scene is saved in (or to $JOB).")
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(projectnotes.label())
        dialog.resize(620, 520)
        hint = QtWidgets.QLabel(
            "Every chat opened in this project reads these notes: naming, "
            "units, frame range, where things are saved. They are stored "
            "with the project, so the whole team can share them.")
        hint.setWordWrap(True)
        editor = QtWidgets.QPlainTextEdit()
        editor.setStyleSheet(f"QPlainTextEdit {{ font-family: {markdown.MONO}; }}")
        try:
            editor.setPlainText(path.read_text(encoding="utf-8"))
        except OSError:
            editor.setPlainText(projectnotes.TEMPLATE)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(hint)
        layout.addWidget(editor, 1)
        layout.addWidget(buttons)
        if not self._exec(dialog):
            return
        try:
            path.write_text(editor.toPlainText(), encoding="utf-8")
            self.status_label.setText("Project notes saved. New chats read them.")
        except OSError as exc:
            self._add("error", text=f"Could not save the project notes: {exc}")

    def _health_check(self):
        """Scan the scene without cooking it and have the findings explained."""
        if self.busy:
            return
        data = health.scan()
        if not data.get("available") or data.get("error"):
            self.status_label.setText("The scene could not be checked.")
            return
        if self.mode != policy.ASK:
            self.set_mode(policy.ASK)
        self.status_label.setText(health.headline(data))
        self.send("Check the health of my scene.", extra=(
            "[scene health] A scan that cooked nothing found this:\n"
            + health.report(data)
            + "\nExplain what matters most first, in plain words, with what "
            "to do about each. Group small things. Do not repeat the list "
            "as it is, and do not cook or change anything to check it. If "
            "nothing is wrong, say so in one line."))

    def _open_recipes(self):
        self._exec(recipes_dialog.RecipesDialog(self._colors(), self))

    def _open_queue(self):
        global _QUEUE
        if _QUEUE is None:
            try:
                owner = hou.qt.mainWindow()      # outlives this pane tab
            except Exception:
                owner = None
            _QUEUE = batchqueue_dialog.QueueDialog(self._colors(), owner)
        self._queue = _QUEUE
        _QUEUE.show()
        _QUEUE.raise_()

    def _open_feedback(self):
        state = {"mode": self.mode, "engine_id": self.engine.id,
                 "model": self._model_text(), "items": self.items}
        dialog = feedback_dialog.FeedbackDialog(self._colors(), state, self)
        self._exec(dialog)
        if getattr(dialog, "result_text", ""):
            self.status_label.setText(dialog.result_text.splitlines()[0][:120])

    def _contact_server(self, update: bool = True):
        """Send what is due and fetch what is new, off the UI thread. Not
        before the user has read the first-run notice: until then the Copilot
        server is never contacted."""
        if not sharing.prefs()["noticed"]:
            return
        if update:
            sharing.background(self._check_update)
        sharing.background(
            scanshare.queue_scanned, sharing.flush, sharing.sync_pack)

    def _check_update(self):
        """Runs off the UI thread: is a newer Copilot out? The answer goes
        back to the UI thread as a signal."""
        if self._update_stage in ("", "found"):
            feedback.clean_downloads()      # Setups of earlier updates
        found = feedback.update_available()
        if found:
            self._updater.found.emit(found)

    def _on_update_found(self, info):
        if not isinstance(info, dict) or not info.get("version"):
            return
        if self._update_stage not in ("", "found"):
            return                          # an update is already under way
        known = self._update_stage == "found" and self._update \
            and self._update.get("version") == info["version"]
        self._update = info
        if known:
            return                          # shown already (or hidden by the user)
        self._update_stage = "found"
        self._show_update(f"Copilot {info['version']} is out.", "Update")
        if not self.items:
            self._render()                  # the empty chat mentions it too

    def _show_update(self, text: str, button: str = "", enabled: bool = True):
        self.update_label.setText(text)
        self.update_button.setText(button or "Update")
        self.update_button.setVisible(bool(button))
        self.update_button.setEnabled(enabled)
        self.update_bar.show()

    def _open_update(self):
        # Checked again here: only the official download page is ever opened.
        url = feedback.safe_download_url((self._update or {}).get("url", ""))
        if url:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))

    def _start_update(self):
        """The Update button: install the new version when the Setup put
        this copy here, otherwise open its release page."""
        info = self._update
        if not info:
            return
        if self._update_stage == "failed":
            self._open_update()
            return
        if self._update_stage in ("downloading", "installing", "installed"):
            return
        if feedback.install_kind() != "setup":
            self._open_update()
            return
        if self.busy:
            self.status_label.setText(
                "Copilot is still working. Click Update when the answer is done.")
            return
        if self._update_stage == "ready" and self._update_file:
            self._run_setup()
            return
        self._update_stage = "downloading"
        self._show_update(f"Downloading Copilot {info['version']}…",
                          "Update", enabled=False)
        updater = self._updater

        def work():
            try:
                path = feedback.download_setup(
                    info, progress=lambda done, total: updater.progress.emit(
                        int(done * 100 / max(total, 1)), 100))
                updater.downloaded.emit(str(path), "")
            except feedback.UpdateError as exc:
                updater.downloaded.emit(None, str(exc))
            except Exception as exc:        # never lost: the page still opens
                updater.downloaded.emit(None, f"The download failed ({exc}).")

        threading.Thread(target=work, daemon=True).start()

    def _on_update_progress(self, done: int, total: int):
        if self._update_stage == "downloading" and self._update:
            self.update_label.setText(
                f"Downloading Copilot {self._update['version']}… "
                f"{done * 100 // max(total, 1)}%")

    def _on_update_downloaded(self, path, error: str):
        version = (self._update or {}).get("version", "")
        if error == feedback.UNCONFIRMED:   # the release page may be the problem
            self._update_stage = "found"
            self._show_update(error, "Try again")
            self.status_label.setText(error)
            return
        if not path:
            self._update_stage = "failed"
            self._show_update(f"{error} The release page opens instead.",
                              "Open page")
            self.status_label.setText(error)
            self._open_update()
            return
        self._update_file = path
        self._update_stage = "ready"
        if self.busy:
            self._show_update(f"Copilot {version} is downloaded. Click Install "
                              "when the answer is done.", "Install")
            return
        self._run_setup()

    def _run_setup(self):
        version = (self._update or {}).get("version", "")
        try:
            process = feedback.launch_setup(self._update_file)
        except feedback.UpdateError as exc:
            self._update_stage = "failed"
            self._show_update(f"{exc} The release page opens instead.", "Open page")
            self._open_update()
            return
        self._update_stage = "installing"
        if not self.items:
            self._render()                  # the empty chat stops offering it
        text = f"Version {version} is installing. Restart Houdini when it is done."
        self._show_update(text)
        self.status_label.setText(text)
        wait = getattr(process, "wait", None)
        if wait is None:
            return
        updater = self._updater

        def watch():
            try:
                code = wait()
            except Exception:
                code = -1
            updater.finished.emit(code if isinstance(code, int) else -1)

        threading.Thread(target=watch, daemon=True).start()

    def _on_update_finished(self, code: int):
        version = (self._update or {}).get("version", "")
        if code == 0:
            self._update_stage = "installed"
            text = f"Version {version} is installed. Restart Houdini to use it."
            self._show_update(text)
        else:
            self._update_stage = "failed"
            text = (f"Version {version} did not install (code {code}). See "
                    f"{runner.REPO_ROOT / 'install.log'}, or get it from the "
                    "release page.")
            self._show_update(text, "Open page")
        self.status_label.setText(text)

    # ------------------------------------------------- a node went red

    def _start_errorwatch(self):
        """Watch the network the user looks at for nodes with errors."""
        if hou is None or self._errorwatch is not None:
            return
        try:
            if not hou.isUIAvailable():
                return
            self._errorwatch = errorwatch.ErrorWatch(self)
            self._errorwatch.changed.connect(self._on_watched_errors)
            self._errorwatch.start()
        except Exception:
            self._errorwatch = None     # the panel works without it

    def _on_watched_errors(self, found: list):
        self._errors = list(found or [])
        self._refresh_error_prompt()

    def _refresh_error_prompt(self):
        if self._errorwatch is not None:
            self._errorwatch.set_paused(self.busy)
        entry = self._errors[0] if self._errors else None
        show = (entry is not None and not self.busy and self.mode != ANIMATE
                and not self.approve_button.isVisible())
        if show:
            name = entry["path"].rsplit("/", 1)[-1]
            more = len(self._errors) - 1
            self.error_button.setText(
                f"Fix error on {name}" + (f"  (+{more})" if more > 0 else ""))
            self.error_button.setToolTip(
                f"{entry['path']}: {entry['message']}\nClick to have Build fix it.")
        self.error_button.setVisible(show)
        self.error_dismiss.setVisible(show)

    def _fix_watched_error(self):
        if self.busy or self._queued_send is not None or not self._errors:
            return
        entry = self._errors[0]
        if self.chat_mode != policy.BUILD:
            self.set_mode(policy.BUILD)
        self.send(errorwatch.fix_prompt(entry))

    def _dismiss_watched_error(self):
        if self._errors and self._errorwatch is not None:
            for entry in self._errors:
                self._errorwatch.dismiss(entry["path"])
            self._errors = []
            self._errorwatch.poll()
        self._refresh_error_prompt()

    def run_action(self, message):
        if message is None:
            self.analyze_selection()
        else:
            self.send(message)

    def _dictate(self):
        self.input.setFocus()
        if not voice.start():
            self.status_label.setText("Voice typing is not available here.")

    def _next_step(self):
        plan = teach.plan_state(self.items)
        if plan is not None:
            self.send(teach.next_prompt(plan))

    def _ask_hint(self):
        self.send(teach.HELP_PROMPT if teach.plan_state(self.items)
                  else HINT_PROMPT)

    def analyze_selection(self):
        report = context.selection_report()
        if report:
            self.send(ANALYZE_PROMPT, extra=report)

    def _bridge_port(self) -> int:
        if hou is None:
            return int(os.environ.get("HOUDINI_COPILOT_PORT", "8100"))
        try:
            return bridge.ensure()
        except bridge.BridgeError as exc:
            raise CopilotError(str(exc))

    def send(self, text: str = "", extra: str = ""):
        if self.busy:
            if not text:            # Enter while a Build runs: a note to it
                self.send_note()
            return
        typed = not text
        text = (text or self.input.toPlainText()).strip()
        if not text:
            return
        # Links typed into the message are fetched as references too.
        attached = {item.url for item in self.attachments}
        for url in attach.links_in(text)[:attach.MAX_LINKS_IN_TEXT]:
            if url not in attached:
                self.attach_link(url)
        if any(item.state == "pending" for item in self.attachments):
            # Send by itself once they are read (see _on_attachment_ready).
            self._queued_send = (text, extra)
            if typed:
                self.input.clear()   # what is sent is what was typed just now
            self.status_label.setText("Reading the references, then sending…")
            return
        self._queued_send = None
        failed = [item for item in self.attachments if item.state == "failed"]
        if failed:
            # Never send without a reference the user meant to attach.
            if not self.input.toPlainText().strip():
                self.input.setPlainText(text)   # cleared while it was queued
            self.status_label.setText(
                f"{failed[0].name} could not be read ({failed[0].error}). "
                "Click its chip to remove it, then send again.")
            return
        references = [item for item in self.attachments if item.state == "ready"]
        self.attachments = []
        self._refresh_chips()
        self._add("user", text=text,
                  attachments=[item.label() for item in references])
        if typed:
            self.input.clear()
        engine = self.engine
        try:
            problem = engine.problem()
            if problem:
                raise CopilotError(problem)
            mcp = runner.find_mcp_command()
            if mcp is None:
                raise CopilotError(
                    "The Houdini tool server is missing. Recreate the `.venv` "
                    "in the houdini-copilot folder (see docs/install.md).")
            if engine.is_claude:
                command = runner.find_claude()
                if command is None:
                    raise CopilotError(
                        "The Claude CLI was not found. Install Claude Code and "
                        "make sure `claude` is on your PATH, or choose another "
                        "AI in Settings.")
            else:
                command = runner.find_agent_command()
            port = self._bridge_port()
            guard.install()
            # The user's own tools: described ones are offered with their
            # description, the rest are named so Houdini refuses them.
            personal = mytools.installed()
            guard.set_blocked(mytools.blocked(personal))
            own_tools = "\n".join(part for part in (
                mytools.prompt_section(personal),
                assetlibs.prompt_section()) if part)
            config = runner.write_mcp_config(port, mcp)
        except CopilotError as exc:
            self._add("error", text=str(exc))
            return

        parts = [context.context_block(self.chat_mode)]
        tools_mode = self.chat_mode
        if self.chat_mode == policy.BUILD and self.approve_builds and not (
                teach.awaiting_approval(self.items[:-1])
                and teach.is_approval(text)):
            # Only a plain go-ahead to a plan that is on the table unlocks
            # the scene. Anything else ("no, just explain", a change to the
            # plan, a new request) is another look-but-don't-touch turn.
            tools_mode = policy.ASK
            parts.append(APPROVAL_NOTE)
        if not self.session_live:
            project = projectnotes.block()     # this project's own rules
            if project:
                parts.append(project)
        if untested_houdini() and not self.session_live:
            version = ".".join(str(v) for v in hou.applicationVersion()[:2])
            parts.append(
                f"[version] This is Houdini {version}. The playbooks and "
                f"learning paths were written for {TESTED_HOUDINI[0]}."
                f"{TESTED_HOUDINI[1]}: a node type, version suffix or "
                "parameter they name may not exist here. Look each one up "
                "with get_node_card or search_help before you use or teach "
                "it, and use this version's equivalent.")
        limits = license.summary()         # what this Houdini licence cannot do
        if limits:
            parts.append(limits)
        if self.chat_mode == policy.BUILD:
            parts.append(hardware.summary())   # this computer's safe limits
            # The playbooks this request clearly needs, each named once per
            # conversation: the user item remembers what it was given.
            hinted = {topic for item in self.items[:-1] if self.session_live
                      for topic in item.get("playbooks", ())}
            hint, topics = playbooks.hint_block(self.chat_mode, text, hinted)
            if hint:
                parts.append(hint)
                self.items[-1]["playbooks"] = topics
        if self.chat_mode == policy.TEACH and not self.session_live:
            learner = profile.summary()
            if learner:
                parts.append(learner)
        if self._reverted_note:
            parts.append(
                "[note] The user reverted your previous Build. The nodes and "
                "changes from that turn no longer exist in the scene.")
            self._reverted_note = False
        if extra:
            parts.append(extra)
        parts.append(text)
        blocks = [{"type": "text", "text": "\n\n".join(parts)}]
        for item in references:
            blocks.extend(item.blocks)
        model, route = self.model, None
        if engine.is_claude and model == routing.AUTO:
            images = sum(1 for item in references if any(
                block.get("type") == "image" for block in item.blocks))
            route = routing.pick(
                self.chat_mode, text, images, len(references) - images,
                self._route, self.session_live, bool(engine.key),
                ceiling=self.auto_ceiling)
            model, self._routed = route.model, route.label
        self._turn = {
            "command": command, "engine": engine, "config": config,
            "text": text, "ok": False, "tools_mode": tools_mode,
            "own_tools": own_tools,
            "mode": self.chat_mode,
            "model": model, "route": route, "tool_errors": 0,
            "notes": runner.read_notes(), "blocks": blocks,
            # Plain text unless a block needs structure (image, PDF), or a
            # Claude Build stays open for notes while it works.
            "stream": any(block["type"] != "text" for block in blocks)
                      or (engine.is_claude and tools_mode == policy.BUILD),
            "retried": False,
        }
        self._relaunch = False
        self._ran_model = ""
        self._save_chat()

        if hou is None:
            self._launch(*self._build_launch())
            return
        # Confirm the bridge on that port is this Houdini before letting the
        # assistant loose on it (a second Houdini cannot bind the same port).
        self._pending = True
        self._ticket += 1
        self._apply_style()
        self._on_tick()
        self._bridge_check.start(port, self._ticket)

    def _build_launch(self) -> tuple:
        """(program, args, stdin bytes, extra environment) for the current
        turn and session. The API key travels in the environment only."""
        turn = self._turn
        engine = turn["engine"]
        if not self.session_live:
            self.session_id = str(uuid.uuid4())
            self.session_built = False
            self.session_lean = True
        # The knowledge server marks this conversation when it reads another
        # user's recipe; from then on Houdini asks before code runs.
        guard.watch_shared(runner.bind_session(turn["config"], self.session_id))
        env = {}
        if engine.is_claude:
            args = turn["command"][1:] + runner.build_args(
                turn["tools_mode"], turn["config"], self.session_id, self.session_live,
                turn["model"], turn["notes"], turn["stream"],
                turn["own_tools"], self.session_built, self.session_lean)
            if turn["tools_mode"] == policy.BUILD:
                self.session_built = True
            if turn["stream"]:
                payload = runner.user_message(turn["blocks"])
            else:
                payload = "\n\n".join(
                    b["text"] for b in turn["blocks"]).encode("utf-8")
            if engine.key:
                env[runner.CLAUDE_KEY_ENV] = engine.key
        else:
            args = turn["command"][1:]
            payload = runner.agent_job(
                turn["tools_mode"], turn["config"], self.session_id, self.session_live,
                engine.model, engine.base_url, turn["notes"], turn["blocks"],
                engine.images, turn["own_tools"])
            if engine.key:
                env[runner.API_KEY_ENV] = engine.key
        return turn["command"][0], args, payload, env

    def _share(self, saved) -> str:
        """Keep an anonymised recipe of a finished Build on this computer,
        where the assistant can search it, and queue it for the shared
        library when the user shares. Returns its local id, or ""."""
        turn = self._turn or {}
        try:
            if not (turn.get("ok") and saved.created):
                return ""
            record = sharing.capture(saved.created, turn.get("text", ""))
            return sharing.keep(record) if record else ""
        except Exception:
            return ""   # sharing must never get in the way of the work

    def _on_bridge_checked(self, ticket: int, health: dict):
        if ticket != self._ticket or self._pending is None:
            return
        self._pending = None
        pid = health.get("pid")
        if pid == os.getpid():
            self._launch(*self._build_launch())
            return
        if pid is not None:
            message = (
                f"Another Houdini (process {pid}) owns the bridge port, so "
                "the assistant would edit that session instead of this one. "
                "Close the other Houdini, or give this one its own port with "
                "`HOUDINI_COPILOT_PORT`, and restart.")
        else:
            message = ("The Houdini bridge is not answering: "
                       + str(health.get("error", "no reply")))
        self._add("error", text=message)
        self._finish()

    def _launch(self, program: str, args: list, payload: bytes,
                extra_env: dict | None = None):
        if self._turn["mode"] == policy.BUILD and self._checkpoint is None:
            # Older builds keep their checkpoints: reverting one undoes the
            # builds after it first.
            self._checkpoint = checkpoint.begin()
        self.parser = runner.StreamParser()
        self._tools = {}
        self._stream_item = None
        self._stderr = b""
        self._got_result = False
        self._stopped = False
        self._turn_tools = 0
        self._turn_knowledge = False
        self._turn_text = False
        self._started_at = time.time()

        proc = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for key in runner.STRIP_ENV:
            env.remove(key)
        for key, value in (extra_env or {}).items():
            env.insert(key, value)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(runner.WORK_DIR))
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_process_error)

        # A Claude Build keeps its input open so a note can reach it; it is
        # closed when the result comes.
        notes_open = self._turn["notes_open"] = (
            self.engine.is_claude and self._turn["tools_mode"] == policy.BUILD)

        def write_prompt():
            proc.write(payload)
            if not notes_open:
                proc.closeWriteChannel()

        proc.started.connect(write_prompt)
        self.proc = proc
        self._memory_stop = False
        if self._turn["mode"] == policy.BUILD:
            self._watchdog = hardware.Watchdog(self._on_memory_critical)
            self._watchdog.start()
        self._apply_style()
        self._on_tick()
        proc.start(program, args)

    def _on_memory_critical(self):
        """Runs on the watchdog thread: memory is about to run out. Stop the
        assistant so it starts nothing more, and interrupt the running cook
        the way the user would, with Escape. The UI part follows in
        _on_finished, once Houdini's main thread is free again."""
        self._memory_stop = True
        proc = self.proc
        try:
            pid = int(proc.processId()) if proc is not None else 0
            if pid:
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        hardware.interrupt_cook()

    def stop(self):
        if self._pending is not None:
            self._pending = None
            self._add("note", text="Stopped.")
            self._finish()
        elif self.proc is not None:
            self._stopped = True
            self.proc.kill()

    def new_chat(self):
        if self.busy:
            self.stop()
        self.items = []
        self.chat_id = str(uuid.uuid4())
        self.session_live = False
        self.session_id = ""
        self._route = None
        self._routed = ""
        self.attachments = []
        self._queued_send = None
        self._refresh_chips()
        self._revertible = []
        self._reverted_note = False
        self._lesson = None
        self.status_label.setText("")
        self._on_tick()
        self._render()

    # -------------------------------------------------------- process I/O

    def _on_stdout(self):
        if self.proc is None or self.parser is None:
            return
        data = bytes(self.proc.readAllStandardOutput())
        for event in self.parser.feed(data):
            self._handle(event)

    def _on_stderr(self):
        if self.proc is not None:
            self._stderr = (self._stderr
                            + bytes(self.proc.readAllStandardError()))[-16000:]

    def _close_stream(self):
        if self._stream_item is not None:
            self._stream_item["final"] = True
            self._stream_item = None

    def _handle(self, event: dict):
        kind = event["kind"]
        if kind == "init":
            self._ran_model = event.get("model", "")
            if not event["mcp_ok"]:
                self._add("error", text=(
                    "The Houdini tool server did not connect, so the "
                    "assistant cannot see the scene. Check the `.venv` in the "
                    "houdini-copilot folder."))
        elif kind == "text_delta":
            if self._stream_item is None:
                self._stream_item = self._add("assistant", text="")
            self._stream_item["text"] += event["text"]
            self._turn_text = True
            self._schedule_render()
        elif kind == "text":
            if self._stream_item is not None:
                self._stream_item["text"] = event["text"]
                self._close_stream()
            else:
                self._add("assistant", text=event["text"], final=True)
            self._turn_text = True
            self._schedule_render()
        elif kind == "tool_start":
            self._close_stream()
            self._turn_tools += 1
            name = event["name"]
            detail = runner.summarize_input(name, event["input"])
            if name in KNOWLEDGE_TOOLS:
                self._turn_knowledge = True
                # A playbook topic says nothing about a source; a library
                # query or file would.
                detail = (str(event["input"].get("topic") or "")
                          if name == policy.PLAYBOOK_TOOL else "")
                name = KNOWLEDGE_LABEL
            self._tools[event["id"]] = self._add(
                "tool", name=name, state="running", detail=detail)
            self._on_tick()
        elif kind == "gate":
            self._close_stream()
            self._add("note", text="Checking the work before finishing.")
        elif kind == "tool_end":
            item = self._tools.get(event["id"])
            if item is not None:
                item["state"] = "error" if event["is_error"] else "ok"
                if event["is_error"]:
                    if self._turn:
                        self._turn["tool_errors"] = self._turn.get("tool_errors", 0) + 1
                    item["error"] = (
                        "The lookup failed." if item["name"] == KNOWLEDGE_LABEL
                        else runner.clean_error(event["text"]))
                self._schedule_render()
                self._on_tick()
        elif kind == "result":
            self._got_result = True
            if self.proc is not None and self._turn and self._turn.get("notes_open"):
                self.proc.closeWriteChannel()
            self._close_stream()
            if event["lost_session"] and not self._turn["retried"]:
                # The CLI no longer has this conversation (e.g. it was
                # cleaned up). Carry on in a fresh one instead of failing.
                self._turn["retried"] = True
                self._relaunch = True
                self.session_live = False
                if (self.approve_builds and self._turn["mode"] == policy.BUILD
                        and self._turn["tools_mode"] == policy.BUILD):
                    # The new conversation never saw the approved plan, so
                    # the approval does not carry over to it.
                    self._turn["tools_mode"] = policy.ASK
                    self._turn["blocks"][0]["text"] += "\n\n" + APPROVAL_NOTE
                self._add("note", text=(
                    "The earlier conversation could not be resumed, so the "
                    "assistant continues without its memory of it."))
            elif event["is_error"]:
                message = event["text"] or "The assistant stopped with an error."
                if event["auth_error"]:
                    message += "\n\n" + (
                        runner.LOGIN_HINT if self._turn["engine"].id == "claude"
                        else "Check the API key in Settings.")
                self._routed_turn(False, message)
                self._add("error", text=message)
            else:
                self.session_live = True
                self._turn["ok"] = True
                self._routed_turn(True)
                if not self._turn_text and event["text"].strip():
                    self._add("assistant", text=event["text"], final=True)
                self._lesson_finished(event["text"])
                if self._turn_knowledge:
                    self._add("note", text=KNOWLEDGE_NOTE + (
                        KNOWLEDGE_THANKS if sharing.sharing_on() else ""))
                engine = self._turn["engine"]
                if engine.id != "claude":
                    spend.record(engine.id, engine.model,
                                 event.get("tokens_in", 0),
                                 event.get("tokens_out", 0),
                                 self._billed(event))
                self._add("note", text=self._turn_summary(event),
                          tokens=event.get("tokens_in", 0) + event.get("tokens_out", 0),
                          cost=self._billed(event))
        elif kind == "raw":
            self._stderr += (event["text"] + "\n").encode("utf-8", "replace")

    def _routed_turn(self, ok: bool, error: str = ""):
        """Remember how an Auto turn went: the next pick builds on it."""
        route = (self._turn or {}).get("route")
        if (route is not None and not ok and route.tier > routing.LIGHT
                and routing.unavailable(error)):
            # This account cannot use that model: Auto stays below it.
            self.auto_ceiling = route.tier - 1
            self._route, self._routed = None, ""
            self._save_settings()
            self._add("note", text=(
                f"{route.label} is not available on this account, so Auto will "
                f"use {routing.LABELS[self.auto_ceiling]} at most. Send the "
                "message again."))
            return
        if route is not None:
            self._route = routing.after(route, ok, self._turn.get("tool_errors", 0))

    def _turn_summary(self, event: dict) -> str:
        seconds = (event["duration_ms"] / 1000.0) or (time.time() - self._started_at)
        parts = [f"{seconds:.0f}s"]
        route = (self._turn or {}).get("route")
        if route is not None:
            # which model Auto ran it on, by exact version when known
            parts.insert(0, runner.model_label(self._ran_model) or route.label)
        elif self._ran_model:
            parts.insert(0, runner.model_label(self._ran_model))
        if self._turn_tools:
            parts.append("1 tool call" if self._turn_tools == 1
                         else f"{self._turn_tools} tool calls")
        tokens = event.get("tokens_in", 0) + event.get("tokens_out", 0)
        if tokens:
            parts.append(f"{compact(tokens)} tokens")
        cost = self._billed(event)
        if cost:
            parts.append(f"${cost:.2f}" if cost >= 0.01 else "under $0.01")
        return "  ·  ".join(parts)

    def _billed(self, event: dict) -> float:
        """What the turn cost, when it is billed per use. A Claude account is
        a subscription, so the CLI's API-equivalent figure would mislead.
        Engines that report no cost are priced from the user's own prices."""
        engine = (self._turn or {}).get("engine")
        if engine is None or engine.id == "claude":
            return 0.0
        return spend.cost(engine.id, event.get("tokens_in", 0),
                          event.get("tokens_out", 0),
                          float(event.get("cost_usd") or 0.0))

    def chat_usage(self) -> tuple[int, float]:
        """(tokens, cost) of the whole chat, from its turn notes."""
        notes = [i for i in self.items if i["kind"] == "note"]
        return (sum(int(i.get("tokens") or 0) for i in notes),
                sum(float(i.get("cost") or 0.0) for i in notes))

    def _on_process_error(self, error):
        if error == QtCore.QProcess.FailedToStart and self.proc is not None:
            self._add("error", text=(
                "Could not start the assistant: "
                + self.proc.errorString()))
            self._finish()

    def _on_finished(self, exit_code=0, _status=None):
        if self.proc is None:
            return
        self._on_stdout()
        if self.parser is not None:
            for event in self.parser.flush():
                self._handle(event)
        if self._relaunch and not self._stopped:
            self._relaunch = False
            proc, self.proc = self.proc, None
            proc.deleteLater()
            self._launch(*self._build_launch())
            return
        if self._memory_stop:
            self._add("error", text=(
                "Stopped: this computer was about to run out of memory, so "
                "Copilot stopped the assistant and tried to interrupt the "
                "cook before Houdini froze. Lower the resolution (larger "
                "voxel size, fewer points) or free some memory, then try "
                "again. **Revert this build** undoes what was set up."))
        elif self._stopped:
            self._add("note", text="Stopped.")
        elif not self._got_result:
            tail = self._stderr.decode("utf-8", "replace").strip()[-600:]
            self._add("error", text=(
                f"The assistant stopped unexpectedly (code {exit_code})."
                + (f"\n\n```\n{tail}\n```" if tail else "")))
        self._finish()

    def _finish(self):
        self._close_stream()
        watchdog, self._watchdog = self._watchdog, None
        if watchdog is not None:
            watchdog.stop()
        turn = self._turn or {}
        if turn.get("mode") == policy.TEACH and turn.get("ok"):
            try:  # which steps the mentor accepted, for the learner profile
                profile.observe(self.chat_id, self.items)
            except Exception:
                pass
        self._contact_server(update=False)
        for item in self.items:
            if item["kind"] == "tool" and item["state"] == "running":
                item["state"] = "stopped"
        proc, self.proc = self.proc, None
        self.parser = None
        if proc is not None:
            proc.deleteLater()
        saved, self._checkpoint = self._checkpoint, None
        if saved is not None:
            try:
                saved.close()
                if saved.changed:
                    self._revert_seq += 1
                    item = self._add("revert", id=self._revert_seq,
                                     state="available", text=saved.summary())
                    item["share_id"] = self._share(saved)
                    self._revertible.append((self._revert_seq, saved, item))
                    while len(self._revertible) > MAX_CHECKPOINTS:
                        self._revertible.pop(0)[2]["state"] = "expired"
            except Exception:
                pass
        self._save_chat()
        self.status_label.setText("")
        self._apply_style()
        self._on_tick()
        self._schedule_render()

    def closeEvent(self, event):
        if self._errorwatch is not None:
            self._errorwatch.stop()
        self.animate_page.stop()
        self._save_chat()
        if self.busy:
            self.stop()
        super().closeEvent(event)


def create():
    """Entry point used by the .pypanel file."""
    return CopilotPanel()


def _open_panel():
    """A visible panel, opening a floating one when there is none."""
    def find():
        for widget in list(_PANELS):
            try:
                if widget.isVisible():
                    return widget
            except RuntimeError:      # the Qt object is already gone
                continue
        return None

    found = find()
    if found is not None or hou is None:
        return found
    interface = hou.pypanel.interfaceByName("houdini_copilot")
    if interface is None:
        return None
    tab = hou.ui.curDesktop().createFloatingPaneTab(
        hou.paneTabType.PythonPanel, size=(520, 760))
    tab.setActiveInterface(interface)
    tab.showToolbar(False)
    QtWidgets.QApplication.processEvents()
    return find() or tab.activeInterfaceRootWidget()


def open_and_send(mode: str, text: str) -> bool:
    """Open the panel (or use the open one), switch to `mode` and send
    `text`. Used by the right-click menu on nodes. While a reply is still
    running the text is put in the message box instead."""
    widget = _open_panel()
    if widget is None:
        raise CopilotError("The Copilot panel is not installed.")
    if widget.busy or widget._queued_send is not None:
        if not widget.input.toPlainText().strip():   # never over what they typed
            widget.input.setPlainText(text)
        widget.status_label.setText("Send it when the current reply is done.")
        return False
    if mode in policy.CHAT_MODES:
        widget.set_mode(mode)
    widget.send(text)
    return True
