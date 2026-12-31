"""The My recipes dialog: the networks the user kept, searchable, and a button
that rebuilds one in the current scene. No AI is involved in a rebuild."""

from __future__ import annotations

import time

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtWidgets

from . import recipes, sharing_schema

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

EMPTY_TEXT = ("Recipes appear here when you keep something Build made. "
              "Each one can then be rebuilt in any scene with one click.")
MAX_SHOWN_WARNINGS = 8


def _when(kept: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(kept))


class RecipesDialog(QtWidgets.QDialog):
    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("My recipes")
        self.setObjectName("copilotRecipes")
        self.resize(760, 520)
        self.colors = colors
        self._all: list[dict] = []
        self._shown: list[dict] = []
        self._build()
        self._style()
        self.reload()

    # ------------------------------------------------------------------ UI

    def _build(self):
        title = QtWidgets.QLabel("My recipes")
        title.setObjectName("section")
        intro = QtWidgets.QLabel(
            "Networks you kept after a Build, saved on this computer. Rebuild "
            "one in the scene you have open, without asking the assistant.")
        intro.setObjectName("dim")
        intro.setWordWrap(True)

        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search by request, node type or code")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)

        self.list = QtWidgets.QListWidget()
        self.list.setMinimumWidth(280)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(QtCore.Qt.ElideRight)
        self.list.currentRowChanged.connect(self._select)
        self.list.itemDoubleClicked.connect(lambda _item: self._rebuild())

        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        # Houdini's own style sheet overrides setFont, so the monospace font
        # is set through a style sheet.
        self.preview.setStyleSheet(
            "QPlainTextEdit { font-family: Consolas, 'DejaVu Sans Mono', "
            "'Courier New', monospace; }")

        self.no_match = QtWidgets.QLabel("No recipe matches that search.")
        self.no_match.setObjectName("dim")
        self.no_match.setAlignment(QtCore.Qt.AlignCenter)

        left = QtWidgets.QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.search)
        left.addWidget(self.list, 1)
        left.addWidget(self.no_match)
        body = QtWidgets.QHBoxLayout()
        body.setSpacing(12)
        body.addLayout(left, 4)
        body.addWidget(self.preview, 5)
        self.body = QtWidgets.QWidget()
        self.body.setLayout(body)
        body.setContentsMargins(0, 0, 0, 0)

        self.empty = QtWidgets.QLabel(EMPTY_TEXT)
        self.empty.setObjectName("empty")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(QtCore.Qt.AlignCenter)

        self.result = QtWidgets.QLabel()
        self.result.setObjectName("dim")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        self.rebuild_button = QtWidgets.QToolButton(text="Rebuild in scene")
        self.rebuild_button.setObjectName("primary")
        self.rebuild_button.setToolTip(
            "Build this network in the open scene. Ctrl+Z removes it again.")
        self.rebuild_button.clicked.connect(self._rebuild)
        self.delete_button = QtWidgets.QToolButton(text="Delete")
        self.delete_button.setObjectName("plain")
        self.delete_button.setToolTip("Forget this recipe")
        self.delete_button.clicked.connect(self._delete)
        close = QtWidgets.QToolButton(text="Close")
        close.setObjectName("plain")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.rebuild_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        self._button_row = buttons

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(intro)
        layout.addWidget(self.body, 1)
        layout.addWidget(self.empty, 1)
        layout.addWidget(self.result)
        layout.addLayout(buttons)

    def _style(self):
        c = self.colors
        self.setStyleSheet(f"""
            QLabel#section {{ font-size: large; font-weight: 600; }}
            QLabel#dim {{ color: {c['dim']}; }}
            QLabel#empty {{
                color: {c['dim']}; border: 1px dashed {c['border']};
                border-radius: 6px; padding: 24px;
            }}
            QLineEdit {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 5px 8px; min-height: 18px;
            }}
            QLineEdit:focus {{ border-color: {c['accent']}; }}
            QListWidget, QPlainTextEdit {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 4px;
            }}
            QListWidget::item {{ padding: 6px 6px; }}
            QListWidget::item:selected {{
                background: {c['user_bg']}; color: {c['text']};
            }}
            QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
            QToolButton#plain, QToolButton#primary {{
                padding: 5px 12px; border: 1px solid {c['border']};
                border-radius: 5px; background: transparent; color: {c['text']};
            }}
            QToolButton#primary {{ border-color: {c['accent']}; }}
            QToolButton#plain:hover, QToolButton#primary:hover {{
                border-color: {c['accent']};
            }}
            QToolButton#plain:disabled, QToolButton#primary:disabled {{
                color: {c['dim']}; border-color: {c['border']};
            }}
        """)

    # --------------------------------------------------------------- list

    def reload(self):
        """Read the kept recipes again and show them."""
        self._all = recipes.list_local()
        has_any = bool(self._all)
        self.body.setVisible(has_any)
        self.empty.setVisible(not has_any)
        self._filter()

    def _filter(self, _text=None):
        self._shown = recipes.search(self.search.text(), self._all)
        self.list.blockSignals(True)
        self.list.clear()
        for item in self._shown:
            nodes = item["nodes"]
            line = " ".join(item["request"].split())
            if len(line) > 90:
                line = line[:89].rstrip() + "…"
            entry = QtWidgets.QListWidgetItem(
                f"{line}\n{nodes} node{'s' if nodes != 1 else ''}  ·  "
                f"{_when(item['kept'])}")
            entry.setToolTip(item["request"])
            self.list.addItem(entry)
        self.list.blockSignals(False)
        self.no_match.setVisible(bool(self._all) and not self._shown)
        if self._shown:
            self.list.setCurrentRow(0)
        self._select(self.list.currentRow())

    def current(self) -> dict | None:
        row = self.list.currentRow()
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def _select(self, _row=None):
        item = self.current()
        self.rebuild_button.setEnabled(item is not None)
        self.delete_button.setEnabled(item is not None)
        if item is None:
            self.preview.setPlainText("")
            return
        try:
            self.preview.setPlainText(sharing_schema.summarize(item["record"]))
        except (ValueError, KeyError, TypeError):
            self.preview.setPlainText(item["request"])

    # ------------------------------------------------------------- actions

    def _rebuild(self):
        item = self.current()
        if item is None:
            return
        result = recipes.rebuild(item["record"])
        count = result["count"]
        if hou is not None:
            self._select_created(result)
        lines = []
        if count:
            lines.append(f"Built {count} node{'s' if count != 1 else ''} in the "
                         "scene. Ctrl+Z removes them.")
        else:
            lines.append("Nothing was built.")
        warnings = result["warnings"]
        for text in warnings[:MAX_SHOWN_WARNINGS]:
            lines.append("• " + text)
        if len(warnings) > MAX_SHOWN_WARNINGS:
            lines.append(f"… and {len(warnings) - MAX_SHOWN_WARNINGS} more.")
        self.result.setText("\n".join(lines))

    @staticmethod
    def _select_created(result: dict):
        """Select what was built, so the user sees where it went."""
        try:
            first = True
            for path in result["created"] or result["containers"]:
                node = hou.node(path)
                if node is not None:
                    node.setSelected(True, clear_all_selected=first)
                    first = False
        except Exception:
            pass

    def _delete(self):
        item = self.current()
        if item is None:
            return
        sure = QtWidgets.QMessageBox.question(
            self, "Delete recipe",
            f"Delete this recipe?\n\n{item['request'][:200]}\n\nThis cannot be undone.")
        if sure != QtWidgets.QMessageBox.Yes:
            return
        recipes.delete(item["id"])
        self.result.setText("")
        self.reload()
