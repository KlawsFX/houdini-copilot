"""The My tools dialog: describe your own tools so the assistant may use them."""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtWidgets

from . import mytools

INTRO = (
    "Your own and purchased digital assets. A tool is used by the assistant "
    "only when you describe it here: what it does, when to reach for it and "
    "how to set it up. Tools without a description are never used.\n"
    "The assistant is given your description and nothing else. It does not "
    "read what is inside a tool, and a tool's contents and source code are "
    "never shared with anyone.")
USED = "Used by the assistant"
UNUSED = "Not used: no description yet"


class MyToolsDialog(QtWidgets.QDialog):
    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("My tools")
        self.resize(760, 520)
        self.colors = colors
        self.installed = mytools.installed()
        saved = mytools.load()
        # key -> {"label", "knowledge", "file", "loaded"}; edits live here
        # until Save.
        self.tools: dict[str, dict] = {}
        for tool in self.installed:
            entry = saved.get(tool["key"], {})
            self.tools[tool["key"]] = {
                "label": tool["label"], "file": tool.get("file", ""),
                "knowledge": entry.get("knowledge", ""), "loaded": True}
        for key, entry in saved.items():
            self.tools.setdefault(key, {
                "label": entry.get("label", ""), "file": "",
                "knowledge": entry.get("knowledge", ""), "loaded": False})
        self._current = ""
        self._build()
        self._fill()

    def _build(self):
        c = self.colors
        intro = QtWidgets.QLabel(INTRO)
        intro.setWordWrap(True)
        intro.setObjectName("dim")

        self.list = QtWidgets.QListWidget()
        self.list.setMinimumWidth(250)
        self.list.currentItemChanged.connect(self._show)

        self.title = QtWidgets.QLabel()
        self.title.setObjectName("section")
        self.title.setWordWrap(True)
        self.detail = QtWidgets.QLabel()
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.editor = QtWidgets.QPlainTextEdit()
        self.editor.setPlaceholderText(
            "What it does. When to use it. Where it goes in the network and "
            "what it needs as input. The parameters that matter and typical "
            "values.")
        self.editor.textChanged.connect(self._edited)
        self.draft = QtWidgets.QToolButton(text="Start from the tool's interface")
        self.draft.setObjectName("plain")
        self.draft.setToolTip(
            "Fills in the tool's label, inputs and parameter names for you to "
            "complete. Made on this computer from the tool's interface only.")
        self.draft.clicked.connect(self._draft)
        self.state = QtWidgets.QLabel()
        self.state.setObjectName("dim")
        under = QtWidgets.QHBoxLayout()
        under.addWidget(self.state, 1)
        under.addWidget(self.draft)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(6)
        right.addWidget(self.title)
        right.addWidget(self.detail)
        right.addWidget(self.editor, 1)
        right.addLayout(under)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.list)
        body.addLayout(right, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(intro)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)
        self.setStyleSheet(f"""
            QLabel#section {{ font-size: large; font-weight: 600; }}
            QLabel#dim {{ color: {c['dim']}; }}
            QListWidget, QPlainTextEdit {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 4px;
            }}
            QListWidget::item {{ padding: 5px 6px; }}
            QListWidget::item:selected {{
                background: {c['user_bg']}; color: {c['text']};
            }}
            QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
            QToolButton#plain {{
                padding: 5px 12px; border: 1px solid {c['border']};
                border-radius: 5px; background: transparent; color: {c['text']};
            }}
            QToolButton#plain:hover {{ border-color: {c['accent']}; }}
            QToolButton#plain:disabled {{ color: {c['dim']}; }}
        """)

    # ------------------------------------------------------------------ list

    def _described(self, key: str) -> bool:
        return len(self.tools[key]["knowledge"].strip()) >= mytools.MIN_KNOWLEDGE

    def _item_text(self, key: str) -> str:
        entry = self.tools[key]
        mark = "●" if self._described(key) else "○"
        return f"{mark}  {entry['label'] or key.split('/', 1)[-1]}"

    def _fill(self):
        self.list.clear()
        for key in sorted(self.tools, key=lambda k: (
                not self.tools[k]["loaded"], self.tools[k]["label"].lower(), k)):
            item = QtWidgets.QListWidgetItem(self._item_text(key))
            item.setData(QtCore.Qt.UserRole, key)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.title.setText("No personal tools found")
            self.detail.setText(
                "Digital assets you install in Houdini (outside Houdini's own "
                "folders) appear here. Open this from inside Houdini with "
                "your assets loaded.")
            self.editor.setEnabled(False)
            self.draft.setEnabled(False)

    def _show(self, item, _previous=None):
        key = item.data(QtCore.Qt.UserRole) if item is not None else ""
        self._current = ""
        if not key:
            return
        entry = self.tools[key]
        self.title.setText(entry["label"] or key)
        parts = [key]
        if entry["file"]:
            parts.append(entry["file"])
        if not entry["loaded"]:
            parts.append("not loaded in this Houdini session")
        self.detail.setText("  ·  ".join(parts))
        self.editor.blockSignals(True)
        self.editor.setPlainText(entry["knowledge"])
        self.editor.blockSignals(False)
        self.draft.setEnabled(entry["loaded"])
        self._current = key
        self._refresh_state()

    def _refresh_state(self):
        if self._current:
            self.state.setText(USED if self._described(self._current) else UNUSED)

    def _edited(self):
        if not self._current:
            return
        self.tools[self._current]["knowledge"] = self.editor.toPlainText()
        item = self.list.currentItem()
        if item is not None:
            item.setText(self._item_text(self._current))
        self._refresh_state()

    def _draft(self):
        if not self._current:
            return
        text = mytools.draft_knowledge(self._current)
        if not text:
            self.state.setText("The tool's interface could not be read.")
            return
        existing = self.editor.toPlainText().strip()
        self.editor.setPlainText((existing + "\n\n" if existing else "") + text)

    def _save(self):
        saved = {}
        for key, entry in self.tools.items():
            if entry["knowledge"].strip():
                saved[key] = {"label": entry["label"],
                              "knowledge": entry["knowledge"].strip()}
        mytools.save(saved)
        self.accept()
