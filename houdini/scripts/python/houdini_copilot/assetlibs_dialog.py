"""The Asset libraries dialog: list folders of ready-made assets and say how
they are brought into Houdini."""

from __future__ import annotations

import threading
import time

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtWidgets

from . import assetlibs

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

INTRO = (
    "Folders of ready-made assets: buildings, trees, rocks, cars, props. "
    "Copilot lists the file names so it knows what you have and where, and "
    "brings an asset in when a request needs one.\n"
    "The assets stay where they are. They, their names and your notes are "
    "never sent to the Copilot hub. Only a workflow you show here is shared "
    "when you share recipes: the nodes and settings, without any path or "
    "file name.")
NOTES_HINT = (
    "How these assets are used. For example: units and up axis (\"in "
    "centimetres, scale by 0.01\"), where the materials and textures are, "
    "which node you load them with, what the folders mean.")
EMPTY = ("No asset library yet. Add a folder that holds your assets "
         "(USD, FBX, Alembic, OBJ, bgeo, glTF, VDB or digital assets).")


class AssetLibrariesDialog(QtWidgets.QDialog):
    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Asset libraries")
        self.resize(780, 540)
        self.colors = colors
        self._current = ""
        self._thread = None
        self._stop = False
        self._result = ""
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)
        self._build()
        self._fill()

    def _build(self):
        c = self.colors
        intro = QtWidgets.QLabel(INTRO)
        intro.setWordWrap(True)
        intro.setObjectName("dim")

        self.list = QtWidgets.QListWidget()
        self.list.setMinimumWidth(230)
        self.list.currentItemChanged.connect(self._show)

        self.name = QtWidgets.QLineEdit()
        self.name.setPlaceholderText("Name of the library")
        self.detail = QtWidgets.QLabel()
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.notes = QtWidgets.QPlainTextEdit()
        self.notes.setPlaceholderText(NOTES_HINT)
        self.workflow = QtWidgets.QLabel()
        self.workflow.setObjectName("dim")
        self.workflow.setWordWrap(True)
        self.learn = QtWidgets.QToolButton(text="Learn from selected nodes")
        self.learn.setObjectName("plain")
        self.learn.setToolTip(
            "Bring one asset of this library into the scene your way, select "
            "those nodes, then press this. Copilot repeats the same network "
            "for the other assets.")
        self.learn.clicked.connect(self._learn)
        self.forget = QtWidgets.QToolButton(text="Forget")
        self.forget.setObjectName("plain")
        self.forget.clicked.connect(self._forget)
        flow = QtWidgets.QHBoxLayout()
        flow.addWidget(self.workflow, 1)
        flow.addWidget(self.forget, 0, QtCore.Qt.AlignTop)
        flow.addWidget(self.learn, 0, QtCore.Qt.AlignTop)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(6)
        right.addWidget(self.name)
        right.addWidget(self.detail)
        right.addWidget(self.notes, 1)
        right.addLayout(flow)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.list)
        body.addLayout(right, 1)

        self.status = QtWidgets.QLabel()
        self.status.setObjectName("dim")
        self.status.setWordWrap(True)

        buttons = QtWidgets.QDialogButtonBox()
        self.add_button = buttons.addButton(
            "Add a folder…", QtWidgets.QDialogButtonBox.ActionRole)
        self.rescan_button = buttons.addButton(
            "Scan again", QtWidgets.QDialogButtonBox.ActionRole)
        self.remove_button = buttons.addButton(
            "Remove", QtWidgets.QDialogButtonBox.DestructiveRole)
        close = buttons.addButton(QtWidgets.QDialogButtonBox.Close)
        self.add_button.clicked.connect(self._add)
        self.rescan_button.clicked.connect(self._rescan)
        self.remove_button.clicked.connect(self._remove)
        close.clicked.connect(self.accept)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(intro)
        layout.addLayout(body, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setStyleSheet(f"""
            QLabel#dim {{ color: {c['dim']}; }}
            QListWidget, QPlainTextEdit, QLineEdit {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 4px;
            }}
            QListWidget::item {{ padding: 5px 6px; }}
            QListWidget::item:selected {{
                background: {c['user_bg']}; color: {c['text']};
            }}
            QPlainTextEdit:focus, QLineEdit:focus {{ border-color: {c['accent']}; }}
            QToolButton#plain {{
                padding: 5px 12px; border: 1px solid {c['border']};
                border-radius: 5px; background: transparent; color: {c['text']};
            }}
            QToolButton#plain:hover {{ border-color: {c['accent']}; }}
            QToolButton#plain:disabled {{ color: {c['dim']}; }}
        """)

    # ------------------------------------------------------------------ list

    def _fill(self, select: str = ""):
        self._current = ""
        self.libraries = assetlibs.load()
        self.list.blockSignals(True)
        self.list.clear()
        row = 0
        for lib_id, lib in sorted(self.libraries.items(),
                                  key=lambda kv: kv[1]["name"].lower()):
            item = QtWidgets.QListWidgetItem(
                f"{lib['name']}  ({lib['count']})")
            item.setData(QtCore.Qt.UserRole, lib_id)
            self.list.addItem(item)
            if lib_id == select:
                row = self.list.count() - 1
        self.list.blockSignals(False)
        if self.list.count():
            self.list.setCurrentRow(row)
            self._show(self.list.currentItem())
        else:
            self.name.clear()
            self.notes.clear()
            self.detail.setText(EMPTY)
            self.workflow.setText("")
        self._enable()

    def _enable(self):
        busy = self._thread is not None
        has = bool(self._current)
        for widget in (self.name, self.notes):
            widget.setEnabled(has)
        self.learn.setEnabled(has and not busy and hou is not None)
        self.forget.setVisible(
            has and bool(self.libraries[self._current]["workflows"]))
        self.add_button.setEnabled(not busy)
        self.rescan_button.setEnabled(has and not busy)
        self.remove_button.setEnabled(has and not busy)

    def _commit(self):
        """Write the name and notes being edited."""
        if self._current:
            assetlibs.update(self._current, self.name.text(),
                             self.notes.toPlainText())

    def _show(self, item, _previous=None):
        self._commit()
        lib_id = item.data(QtCore.Qt.UserRole) if item is not None else ""
        self._current = ""
        self.libraries = assetlibs.load()
        lib = self.libraries.get(lib_id)
        if lib is None:
            self._enable()
            return
        self.name.setText(lib["name"])
        self.notes.setPlainText(lib["notes"])
        formats = ", ".join(f"{fmt} {count}" for fmt, count in sorted(
            lib["formats"].items(), key=lambda kv: -kv[1]))
        parts = [lib["root"],
                 f"{lib['count']} assets" + (" or more" if lib["clipped"] else "")
                 + (f" ({formats})" if formats else "")]
        if lib["scanned"]:
            parts.append("listed " + time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(lib["scanned"])))
        self.detail.setText("\n".join(parts))
        shown = sorted(lib["workflows"])
        self.workflow.setText(
            "You showed how to bring in: " + ", ".join(shown) if shown else
            "Brought in with Houdini's standard nodes, and your notes above.")
        self._current = lib_id
        self._enable()

    # --------------------------------------------------------------- actions

    def _add(self):
        self._commit()
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose a folder of assets")
        if folder:
            self._scan(folder)

    def _rescan(self):
        self._commit()
        if self._current:
            self._scan(self.libraries[self._current]["root"])

    def _scan(self, folder: str):
        if self._thread is not None:
            return
        self._stop = False
        self._result = ""

        def work():
            self._result = assetlibs.add(folder, stop=lambda: self._stop)

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()
        self.status.setText(f"Listing the assets in {folder}…")
        self._timer.start()
        self._enable()

    def _poll(self):
        if self._thread is None or self._thread.is_alive():
            return
        self._timer.stop()
        self._thread = None
        if self._result:
            count = assetlibs.load().get(self._result, {}).get("count", 0)
            self.status.setText(
                f"{count} assets listed. Copilot knows them from your next "
                "message." if count else
                "No asset files were found in that folder.")
        elif not self._stop:
            self.status.setText("That folder could not be listed.")
        self._fill(self._result)

    def _remove(self):
        if not self._current:
            return
        name = self.libraries[self._current]["name"]
        sure = QtWidgets.QMessageBox.question(
            self, "Remove library",
            f"Stop using {name}? The folder and its files are not touched.")
        if sure != QtWidgets.QMessageBox.Yes:
            return
        lib_id, self._current = self._current, ""
        assetlibs.remove(lib_id)
        self.status.setText(f"{name} is no longer used.")
        self._fill()

    def _learn(self):
        if not self._current or hou is None:
            return
        self._commit()
        try:
            paths = [node.path() for node in hou.selectedNodes()]
        except Exception:
            paths = []
        lib_id = self._current
        self.status.setText(assetlibs.capture_workflow(lib_id, paths))
        self._fill(lib_id)

    def _forget(self):
        if not self._current:
            return
        self._commit()
        lib_id = self._current
        for fmt in list(self.libraries[lib_id]["workflows"]):
            assetlibs.forget_workflow(lib_id, fmt)
        self.status.setText("Back to Houdini's standard nodes and your notes.")
        self._fill(lib_id)

    def done(self, code):
        self._commit()
        self._stop = True
        self._timer.stop()
        super().done(code)
