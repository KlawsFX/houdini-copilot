"""The Send feedback dialog: a note, and the exact report that goes with it."""

from __future__ import annotations

import threading

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtWidgets

from . import feedback, sharing

MONO = "Consolas, 'Courier New', monospace"
PRIVACY = ("No file, scene, path or name is included. Only the text shown "
           "above is sent.")


class _Sender(QtCore.QObject):
    """Sends the report off the UI thread."""

    done = QtCore.Signal(bool)

    def start(self, report: dict) -> None:
        threading.Thread(target=self._run, args=(report,), daemon=True).start()

    def _run(self, report: dict) -> None:
        try:
            self.done.emit(feedback.send(report))
        except Exception:
            self.done.emit(False)


class FeedbackDialog(QtWidgets.QDialog):
    """`state` is {"mode", "engine_id", "model", "items"} from the panel.
    After exec, `result_text` says what happened ("" when cancelled)."""

    def __init__(self, colors: dict, state: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Send feedback")
        self.setObjectName("copilotFeedback")
        self.resize(600, 640)
        self.colors = colors
        self.state = state
        self.result_text = ""
        self.has_hub = sharing.available()
        self._sender = _Sender(self)
        self._sender.done.connect(self._on_sent)
        self._report: dict = {}

        label = QtWidgets.QLabel("What happened? What did you expect?")
        label.setObjectName("section")
        self.note = QtWidgets.QPlainTextEdit()
        self.note.setPlaceholderText("Describe the problem in a few sentences.")
        self.note.setFixedHeight(110)
        self.note.textChanged.connect(self._refresh)

        preview_label = QtWidgets.QLabel("Exactly what is sent")
        preview_label.setObjectName("section")
        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setObjectName("preview")

        privacy = QtWidgets.QLabel(PRIVACY)
        privacy.setObjectName("dim")
        privacy.setWordWrap(True)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

        self.buttons = QtWidgets.QDialogButtonBox()
        self.go = self.buttons.addButton(
            "Send" if self.has_hub else "Save to file",
            QtWidgets.QDialogButtonBox.AcceptRole)
        self.cancel = self.buttons.addButton(
            "Cancel", QtWidgets.QDialogButtonBox.RejectRole)
        self.go.clicked.connect(self._go)
        self.cancel.clicked.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addWidget(label)
        layout.addWidget(self.note)
        layout.addWidget(preview_label)
        layout.addWidget(self.preview, 1)
        layout.addWidget(privacy)
        layout.addWidget(self.status)
        layout.addWidget(self.buttons)
        self._style()
        self._refresh()

    def _style(self):
        c = self.colors
        self.setStyleSheet(f"""
            QLabel#section {{ font-weight: 600; }}
            QLabel#dim {{ color: {c.get('dim', '#888888')}; }}
            QPlainTextEdit {{
                background: {c.get('input_bg', '#222222')};
                border: 1px solid {c.get('border', '#555555')};
                border-radius: 5px; padding: 5px 8px;
            }}
            QPlainTextEdit:focus {{ border-color: {c.get('accent', '#4a9eff')}; }}
            QPlainTextEdit#preview {{
                font-family: {MONO}; font-size: 11px;
                color: {c.get('dim', '#888888')};
            }}
            QPushButton {{
                padding: 5px 14px; border: 1px solid {c.get('border', '#555555')};
                border-radius: 5px; background: transparent;
                color: {c.get('text', '#cccccc')};
            }}
            QPushButton:hover {{ border-color: {c.get('accent', '#4a9eff')}; }}
            QPushButton:disabled {{ color: {c.get('dim', '#888888')}; }}
        """)

    def _refresh(self):
        self._report = feedback.build_report(self.note.toPlainText(), self.state)
        self.preview.setPlainText(feedback.preview(self._report))

    def _go(self):
        self._refresh()
        self.go.setEnabled(False)
        self.note.setReadOnly(True)
        if self.has_hub:
            self.status.setText("Sending…")
            self._sender.start(self._report)
        else:
            self._save()

    def _save(self):
        try:
            path = feedback.save_local(self._report)
        except OSError as exc:
            self._finish(f"Could not save the report: {exc}", False)
            return
        self._finish(f"Saved to {path}\nEmail that file to the maintainer.", True)

    def _on_sent(self, ok: bool):
        if ok:
            self._finish("Sent. Thank you, this helps.", True)
        else:
            self.has_hub = False
            self.go.setText("Save to file")
            self._save()
            self.result_text = "Could not reach the server. " + self.result_text
            self.status.setText(self.result_text)

    def _finish(self, text: str, ok: bool):
        self.result_text = text
        self.status.setText(text)
        self.go.hide()
        self.cancel.setText("Close")
        self.note.setReadOnly(True)
        if not ok:
            self.go.show()
            self.go.setEnabled(True)
            self.note.setReadOnly(False)
