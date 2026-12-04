"""The Settings dialog: which AI answers, its key and model, and the notes."""

from __future__ import annotations

import threading

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtGui, QtWidgets

from . import (
    assetlibs_dialog, hardware, libscan, license, mytools_dialog, profile, providers, runner,
    scanshare, sharing, spend)

SAVED_KEY_HINT = "A key is saved. Type a new one to replace it."


class _Worker(QtCore.QObject):
    """Fetches a model list off the UI thread."""

    done = QtCore.Signal(int, object, str)   # ticket, models or None, error

    def start(self, ticket: int, base_url: str, key: str) -> None:
        threading.Thread(target=self._run, args=(ticket, base_url, key),
                         daemon=True).start()

    def _run(self, ticket: int, base_url: str, key: str) -> None:
        try:
            self.done.emit(ticket, providers.list_models(base_url, key), "")
        except RuntimeError as exc:
            self.done.emit(ticket, None, str(exc))


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Copilot settings")
        self.setObjectName("copilotSettings")
        self.resize(560, 0)
        self.colors = colors
        self.config = providers.load()
        # Edits are kept per provider until Save, so switching back and
        # forth in the list loses nothing.
        self._edits = {p["id"]: providers.options(self.config, p["id"])
                       for p in providers.PROVIDERS}
        for provider_id, edit in self._edits.items():
            saved = self.config["providers"].get(provider_id) or {}
            for name in ("price_in", "price_out"):
                value = spend._number(saved.get(name))
                edit[name] = f"{value:g}" if value else ""
        self._new_keys: dict[str, str] = {}
        self._current = ""
        self._ticket = 0
        self._worker = _Worker(self)
        self._worker.done.connect(self._on_models)
        self.open_notes = False

        self._build()
        self._style()
        index = self.provider.findData(self.config["provider"])
        self.provider.setCurrentIndex(max(0, index))
        self._show_provider()

    # ------------------------------------------------------------------ UI

    def _build(self):
        title = QtWidgets.QLabel("AI")
        title.setObjectName("section")

        self.recommend = QtWidgets.QLabel(providers.RECOMMENDATION)
        self.recommend.setObjectName("recommend")
        self.recommend.setWordWrap(True)

        self.provider = QtWidgets.QComboBox()
        for preset in providers.PROVIDERS:
            label = preset["label"]
            if preset["id"] == providers.DEFAULT:
                label += "   ·   recommended"
            self.provider.addItem(label, preset["id"])
        self.provider.insertSeparator(2)
        self.provider.currentIndexChanged.connect(self._show_provider)

        self.note = QtWidgets.QLabel()
        self.note.setObjectName("dim")
        self.note.setWordWrap(True)

        self.key = QtWidgets.QLineEdit()
        self.key.setEchoMode(QtWidgets.QLineEdit.Password)
        self.key.textEdited.connect(self._on_key_edited)
        self.forget = QtWidgets.QToolButton(text="Remove")
        self.forget.setObjectName("plain")
        self.forget.setToolTip("Delete the saved key for this provider")
        self.forget.clicked.connect(self._forget_key)
        key_row = QtWidgets.QHBoxLayout()
        key_row.setSpacing(6)
        key_row.addWidget(self.key, 1)
        key_row.addWidget(self.forget)
        self.key_note = QtWidgets.QLabel(providers.key_storage_note())
        self.key_note.setObjectName("dim")
        self.key_note.setWordWrap(True)

        self.base_url = QtWidgets.QLineEdit()
        self.base_url.setPlaceholderText("https://example.com/v1")

        self.model = QtWidgets.QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.model.lineEdit().setPlaceholderText(
            "Type a model name, or load the list")
        self.load_button = QtWidgets.QToolButton(text="Load models")
        self.load_button.setObjectName("plain")
        self.load_button.setToolTip(
            "Ask the service which models it offers. Also tests the URL and key.")
        self.load_button.clicked.connect(self._load_models)
        model_row = QtWidgets.QHBoxLayout()
        model_row.setSpacing(6)
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.load_button)

        self.images = QtWidgets.QCheckBox(
            "This model can read images (screenshots and image references)")
        self.result = QtWidgets.QLabel()
        self.result.setObjectName("dim")
        self.result.setWordWrap(True)

        self.price_in = QtWidgets.QLineEdit()
        self.price_in.setPlaceholderText("input $")
        self.price_out = QtWidgets.QLineEdit()
        self.price_out.setPlaceholderText("output $")
        for field in (self.price_in, self.price_out):
            field.setValidator(QtGui.QRegularExpressionValidator(
                QtCore.QRegularExpression(r"\d{0,6}([.,]\d{0,6})?"), field))
        price_row = QtWidgets.QHBoxLayout()
        price_row.setSpacing(6)
        price_row.addWidget(self.price_in, 1)
        price_row.addWidget(self.price_out, 1)
        self.price_hint = QtWidgets.QLabel(
            "Copy these from your provider's pricing page. They are used "
            "only to show what a chat costs.")
        self.price_hint.setObjectName("dim")
        self.price_hint.setWordWrap(True)

        self.form = QtWidgets.QFormLayout()
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(8)
        self.form.setLabelAlignment(QtCore.Qt.AlignLeft)
        self.form.addRow("Provider", self.provider)
        self.form.addRow("", self.note)
        self.form.addRow("API key", key_row)
        self.form.addRow("", self.key_note)
        self.form.addRow("Base URL", self.base_url)
        self.form.addRow("Model", model_row)
        self.form.addRow("", self.images)
        self.form.addRow("", self.result)
        self.form.addRow("Price per 1M tokens", price_row)
        self.form.addRow("", self.price_hint)
        self._price_rows = (self.price_in, self.price_out, self.price_hint)
        self._key_rows = (self.key, self.forget, self.key_note)
        self._api_rows = (self.base_url, self.model, self.load_button,
                          self.images, self.result)

        notes_title = QtWidgets.QLabel("Assistant")
        notes_title.setObjectName("section")
        notes_text = QtWidgets.QLabel(
            "Standing notes the assistant reads at the start of every new "
            "chat: your own assets, naming rules and preferences.")
        notes_text.setObjectName("dim")
        notes_text.setWordWrap(True)
        notes_button = QtWidgets.QToolButton(text="Edit notes…")
        notes_button.setObjectName("plain")
        notes_button.clicked.connect(self._edit_notes)
        folder = QtWidgets.QLabel(f"Chats and settings live in {runner.WORK_DIR}")
        folder.setObjectName("dim")
        folder.setWordWrap(True)
        folder.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        notes_row = QtWidgets.QHBoxLayout()
        notes_row.addWidget(notes_text, 1)
        notes_row.addWidget(notes_button, 0, QtCore.Qt.AlignTop)

        self.approve = QtWidgets.QCheckBox(
            "Build: always show the plan and wait for my OK before changing the scene")
        self.approve.setChecked(self.config["approve_builds"])
        self.approve.setToolTip(
            "Off: only large builds ask first. On: every Build turn starts "
            "read-only with a plan, and builds after you approve it.")
        profile_text = QtWidgets.QLabel(
            "Teach remembers which techniques you solved alone and where you "
            "needed help, to pitch its hints. It stays on this computer.")
        profile_text.setObjectName("dim")
        profile_text.setWordWrap(True)
        profile_button = QtWidgets.QToolButton(text="Learning profile…")
        profile_button.setObjectName("plain")
        profile_button.clicked.connect(self._show_profile)
        profile_row = QtWidgets.QHBoxLayout()
        profile_row.addWidget(profile_text, 1)
        profile_row.addWidget(profile_button, 0, QtCore.Qt.AlignTop)

        tools_text = QtWidgets.QLabel(
            "Your own tools are used only when you describe how they work. "
            "Their contents and source code are never read or shared.")
        tools_text.setObjectName("dim")
        tools_text.setWordWrap(True)
        tools_button = QtWidgets.QToolButton(text="My tools…")
        tools_button.setObjectName("plain")
        tools_button.clicked.connect(self._show_tools)
        tools_row = QtWidgets.QHBoxLayout()
        tools_row.addWidget(tools_text, 1)
        tools_row.addWidget(tools_button, 0, QtCore.Qt.AlignTop)

        assets_text = QtWidgets.QLabel(
            "Folders of ready-made assets (buildings, trees, rocks, cars) "
            "Copilot can find and bring into the scene. The assets never "
            "leave this computer.")
        assets_text.setObjectName("dim")
        assets_text.setWordWrap(True)
        assets_button = QtWidgets.QToolButton(text="Asset libraries…")
        assets_button.setObjectName("plain")
        assets_button.clicked.connect(self._show_assets)
        assets_row = QtWidgets.QHBoxLayout()
        assets_row.addWidget(assets_text, 1)
        assets_row.addWidget(assets_button, 0, QtCore.Qt.AlignTop)

        machine_text = QtWidgets.QLabel(
            "Build sizes simulations to this computer's memory, stops before "
            "it runs out, and keeps to what your Houdini licence allows.")
        machine_text.setObjectName("dim")
        machine_text.setWordWrap(True)
        machine_button = QtWidgets.QToolButton(text="This computer…")
        machine_button.setObjectName("plain")
        machine_button.clicked.connect(self._show_hardware)
        machine_row = QtWidgets.QHBoxLayout()
        machine_row.addWidget(machine_text, 1)
        machine_row.addWidget(machine_button, 0, QtCore.Qt.AlignTop)

        files_title = QtWidgets.QLabel("My Houdini files")
        files_title.setObjectName("section")
        files_text = QtWidgets.QLabel(
            "Scan a folder of your scenes, assets and courses so Copilot can learn "
            "from how you work. Everything stays on this computer unless you "
            "share it.")
        files_text.setObjectName("dim")
        files_text.setWordWrap(True)
        files_button = QtWidgets.QToolButton(text="Scan a folder…")
        files_button.setObjectName("plain")
        files_button.clicked.connect(self._scan_files)
        files_row = QtWidgets.QHBoxLayout()
        files_row.addWidget(files_text, 1)
        files_row.addWidget(files_button, 0, QtCore.Qt.AlignTop)

        spend_text = QtWidgets.QLabel(
            "Tokens and price of what you spent through an API key, per day "
            "and per month.")
        spend_text.setObjectName("dim")
        spend_text.setWordWrap(True)
        spend_button = QtWidgets.QToolButton(text="Usage and cost…")
        spend_button.setObjectName("plain")
        spend_button.clicked.connect(self._show_spend)
        spend_row = QtWidgets.QHBoxLayout()
        spend_row.addWidget(spend_text, 1)
        spend_row.addWidget(spend_button, 0, QtCore.Qt.AlignTop)

        share_title = QtWidgets.QLabel("Shared library")
        share_title.setObjectName("section")
        self.share = QtWidgets.QCheckBox(
            "Share anonymised recipes of the builds I keep")
        self.share.setChecked(sharing.prefs()["share"])
        share_text = QtWidgets.QLabel(sharing.NOTICE)
        share_text.setObjectName("dim")
        share_text.setWordWrap(True)
        share_view = QtWidgets.QToolButton(text="See what is shared…")
        share_view.setObjectName("plain")
        share_view.clicked.connect(self._show_shared)
        share_row = QtWidgets.QHBoxLayout()
        share_row.addWidget(self.share, 1)
        share_row.addWidget(share_view)
        self.offline = QtWidgets.QCheckBox(
            "Never contact the Copilot server")
        self.offline.setToolTip(
            "Nothing is sent and nothing is downloaded: no shared recipes, "
            "no update check. Feedback is saved to a file instead.")
        self.offline.setChecked(sharing.prefs()["offline"])
        offline_text = QtWidgets.QLabel(
            "Stops every contact with the Copilot server: nothing is sent, "
            "shared recipes are not downloaded and updates are not checked. "
            "Your AI provider is not affected.")
        offline_text.setObjectName("dim")
        offline_text.setWordWrap(True)
        self.offline.toggled.connect(self._offline_toggled)
        self._offline_toggled(self.offline.isChecked())
        self._share_widgets = (share_title, self.share, share_text, share_view,
                               self.offline, offline_text)
        for widget in self._share_widgets:
            widget.setVisible(sharing.configured())

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(self.recommend)
        layout.addLayout(self.form)
        layout.addSpacing(8)
        layout.addWidget(notes_title)
        layout.addLayout(notes_row)
        layout.addWidget(self.approve)
        layout.addLayout(profile_row)
        layout.addLayout(tools_row)
        layout.addLayout(assets_row)
        layout.addLayout(machine_row)
        layout.addWidget(files_title)
        layout.addLayout(files_row)
        layout.addLayout(spend_row)
        layout.addWidget(folder)
        layout.addSpacing(8)
        layout.addWidget(share_title)
        layout.addLayout(share_row)
        layout.addWidget(share_text)
        layout.addWidget(self.offline)
        layout.addWidget(offline_text)
        layout.addStretch(1)
        layout.addWidget(buttons)

    def _style(self):
        c = self.colors
        self.setStyleSheet(f"""
            QLabel#section {{ font-size: large; font-weight: 600; }}
            QLabel#dim {{ color: {c['dim']}; }}
            QLabel#recommend {{
                border: 1px solid {c['border']}; border-left: 3px solid {c['accent']};
                border-radius: 4px; padding: 8px 10px; background: {c['user_bg']};
            }}
            QLineEdit, QComboBox {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 5px 8px; min-height: 18px;
            }}
            QLineEdit:focus, QComboBox:focus {{ border-color: {c['accent']}; }}
            QToolButton#plain {{
                padding: 5px 12px; border: 1px solid {c['border']};
                border-radius: 5px; background: transparent; color: {c['text']};
            }}
            QToolButton#plain:hover {{ border-color: {c['accent']}; }}
            QToolButton#plain:disabled {{ color: {c['dim']}; }}
        """)

    def _set_row_visible(self, widgets, visible: bool):
        for widget in widgets:
            widget.setVisible(visible)
            label = self.form.labelForField(widget)
            if label is not None:
                label.setVisible(visible)
        # Rows hold layouts, so find each layout's label through its widget.
        for row in range(self.form.rowCount()):
            field = self.form.itemAt(row, QtWidgets.QFormLayout.FieldRole)
            label = self.form.itemAt(row, QtWidgets.QFormLayout.LabelRole)
            if field is None or label is None or label.widget() is None:
                continue
            inner = field.layout()
            if inner is not None and inner.count():
                first = inner.itemAt(0).widget()
                if first in widgets:
                    label.widget().setVisible(visible)

    # ------------------------------------------------------------ provider

    def _stash(self):
        """Keep what is on screen for the provider that is being left."""
        if not self._current:
            return
        edit = self._edits[self._current]
        edit["base_url"] = self.base_url.text().strip().rstrip("/")
        edit["model"] = self.model.currentText().strip()
        edit["images"] = self.images.isChecked()
        edit["price_in"] = self.price_in.text().strip()
        edit["price_out"] = self.price_out.text().strip()

    def _show_provider(self, _index=None):
        self._stash()
        provider_id = self.provider.currentData()
        if provider_id is None:
            return
        self._current = provider_id
        preset = providers.BY_ID[provider_id]
        edit = self._edits[provider_id]
        api = preset["kind"] == providers.OPENAI
        note = preset["note"]
        if not preset["kind"] == providers.OPENAI:
            note += ("  Pick the Claude model from the model menu under the "
                     "message box.")
        self.note.setText(note.strip())
        self.note.setVisible(bool(note.strip()))
        self.recommend.setVisible(api)

        shows_key = preset["needs_key"] or provider_id == "custom"
        self._set_row_visible(self._key_rows, shows_key)
        self._set_row_visible(self._api_rows, api)
        self._set_row_visible(self._price_rows, provider_id != spend.SUBSCRIPTION)
        self.price_in.setText(edit["price_in"])
        self.price_out.setText(edit["price_out"])
        self.key.clear()
        self._refresh_key_hint()

        self.base_url.setText(edit["base_url"])
        self.base_url.setReadOnly(not (preset["local"] or provider_id == "custom"))
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems(edit["models"])
        self.model.setCurrentText(edit["model"])
        self.model.blockSignals(False)
        self.images.setChecked(edit["images"])
        self.result.setText("")
        self.adjustSize()

    def _has_key(self) -> bool:
        if self._current in self._new_keys:
            return bool(self._new_keys[self._current])
        return bool(providers.get_key(self._current))

    def _refresh_key_hint(self):
        saved = self._has_key()
        optional = not providers.BY_ID[self._current]["needs_key"]
        self.key.setPlaceholderText(
            SAVED_KEY_HINT if saved
            else "Only if your server needs one" if optional
            else "Paste your API key")
        self.forget.setEnabled(saved)

    def _on_key_edited(self, text: str):
        if text.strip():
            self._new_keys[self._current] = text.strip()
        else:
            self._new_keys.pop(self._current, None)
        self.forget.setEnabled(self._has_key())

    def _forget_key(self):
        self._new_keys[self._current] = ""
        self.key.clear()
        self._refresh_key_hint()

    def _key_for(self, provider_id: str) -> str:
        if provider_id in self._new_keys:
            return self._new_keys[provider_id]
        return providers.get_key(provider_id)

    # -------------------------------------------------------------- models

    def _load_models(self):
        self._ticket += 1
        self.load_button.setEnabled(False)
        self.result.setText("Asking the service…")
        self._worker.start(self._ticket, self.base_url.text(),
                           self._key_for(self._current))

    def _on_models(self, ticket: int, models, error: str):
        if ticket != self._ticket:
            return
        self.load_button.setEnabled(True)
        if models is None:
            self.result.setText(error)
            return
        typed = self.model.currentText().strip()
        self._edits[self._current]["models"] = models
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems(models)
        self.model.setCurrentText(typed if typed else (models[0] if models else ""))
        self.model.blockSignals(False)
        self.result.setText(
            f"Connected. {len(models)} models offered. Pick one that "
            "supports tool calling." if models
            else "Connected, but the service listed no models. Type the name.")

    # ---------------------------------------------------------------- save

    def _edit_notes(self):
        self.open_notes = True
        self._save()

    def _save(self):
        self._stash()
        self.config["provider"] = self._current
        self.config["approve_builds"] = self.approve.isChecked()
        for provider_id, edit in self._edits.items():
            preset = providers.BY_ID[provider_id]
            saved = {"model": edit["model"], "images": edit["images"],
                     "models": edit["models"][:400]}
            if edit["base_url"] != preset["base_url"].rstrip("/"):
                saved["base_url"] = edit["base_url"]
            for name in ("price_in", "price_out"):
                value = spend._number(edit[name].replace(",", "."))
                if value and provider_id != spend.SUBSCRIPTION:
                    saved[name] = value
            if any(saved[k] for k in ("model", "models")) or "base_url" in saved \
                    or "price_in" in saved or "price_out" in saved \
                    or edit["images"] != (not preset["local"]):
                self.config["providers"][provider_id] = saved
            else:
                self.config["providers"].pop(provider_id, None)
        providers.save(self.config)
        for provider_id, key in self._new_keys.items():
            providers.set_key(provider_id, key)
        if sharing.configured():
            sharing.set_prefs(share=self.share.isChecked(), noticed=True,
                              offline=self.offline.isChecked())
        self.accept()

    def _offline_toggled(self, offline: bool):
        """Offline means nothing can be shared either: show that."""
        self.share.setEnabled(not offline)

    def _show_tools(self):
        dialog = mytools_dialog.MyToolsDialog(self.colors, self)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()

    def _show_assets(self):
        dialog = assetlibs_dialog.AssetLibrariesDialog(self.colors, self)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()

    def _show_hardware(self):
        QtWidgets.QMessageBox.information(
            self, "This computer",
            hardware.report(hardware.detect(fresh=True)) + "\n\n" + license.report())

    def _show_profile(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Learning profile")
        dialog.resize(520, 380)
        text = QtWidgets.QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(profile.report())
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        reset = buttons.addButton("Reset profile", QtWidgets.QDialogButtonBox.ResetRole)

        def clear():
            profile.reset()
            text.setPlainText(profile.report())

        reset.clicked.connect(clear)
        buttons.rejected.connect(dialog.reject)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(text, 1)
        layout.addWidget(buttons)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()

    def _show_spend(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Usage and cost")
        dialog.resize(560, 420)
        text = QtWidgets.QPlainTextEdit()
        text.setReadOnly(True)
        # Houdini's own style sheet overrides setFont, and the table needs
        # a fixed-width font to line up.
        text.setStyleSheet(
            "QPlainTextEdit { font-family: Consolas, 'DejaVu Sans Mono', "
            "'Courier New', monospace; }")
        text.setPlainText(spend.report())
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        reset = buttons.addButton("Clear", QtWidgets.QDialogButtonBox.ResetRole)

        def clear():
            sure = QtWidgets.QMessageBox.question(
                dialog, "Clear usage",
                "Forget the recorded usage and cost? This cannot be undone.")
            if sure != QtWidgets.QMessageBox.Yes:
                return
            spend.clear()
            text.setPlainText(spend.report())

        reset.clicked.connect(clear)
        buttons.rejected.connect(dialog.reject)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(text, 1)
        layout.addWidget(buttons)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()

    def _scan_files(self):
        if libscan.python_command() is None:
            QtWidgets.QMessageBox.information(
                self, "My Houdini files",
                "Scanning needs the Copilot Python environment, which was "
                "not found next to this install.")
            return
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose a folder of your Houdini files")
        if not folder:
            return
        self._show_scan(folder)

    def _show_scan(self, folder: str):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("My Houdini files")
        dialog.resize(560, 0)
        job = libscan.ScanJob(dialog)

        where = QtWidgets.QLabel(folder)
        where.setWordWrap(True)
        where.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        own = QtWidgets.QCheckBox(
            "Share what Copilot learns from this folder with the Copilot "
            "knowledge hub, anonymised.")
        own_note = QtWidgets.QLabel(
            "The knowledge is shared, never the files: node types, wiring, "
            "changed settings and code, with names and paths removed. The "
            "files themselves, videos and lesson text stay on this computer.")
        own_note.setObjectName("dim")
        own_note.setWordWrap(True)
        can_share = bool(sharing.sharing_on())
        own.setChecked(can_share)      # sharing users send it unless they untick
        own.setVisible(can_share)
        own_note.setVisible(can_share)
        status = QtWidgets.QLabel("Ready. Scanning can take a while for a "
                                  "large folder.")
        status.setObjectName("dim")
        status.setWordWrap(True)

        buttons = QtWidgets.QDialogButtonBox()
        start = buttons.addButton("Start", QtWidgets.QDialogButtonBox.AcceptRole)
        stop = buttons.addButton("Stop", QtWidgets.QDialogButtonBox.ActionRole)
        close = buttons.addButton("Close", QtWidgets.QDialogButtonBox.RejectRole)
        stop.setEnabled(False)

        def on_progress(line: str):
            status.setText(line)

        def on_finished(ok: bool, summary: str):
            start.setEnabled(True)
            stop.setEnabled(False)
            own.setEnabled(can_share)
            if ok:
                scanshare.add_root(folder, own=bool(can_share and own.isChecked()))
                sharing.background(scanshare.queue_scanned)
                status.setText(f"{summary}\nStart a new chat to use it.")
            else:
                status.setText(summary)

        def on_start():
            start.setEnabled(False)
            stop.setEnabled(True)
            own.setEnabled(False)
            status.setText("Starting…")
            job.start(folder)

        def on_close():
            if job.running():
                job.stop()
            dialog.reject()

        job.progress.connect(on_progress)
        job.finished.connect(on_finished)
        start.clicked.connect(on_start)
        stop.clicked.connect(job.stop)
        close.clicked.connect(on_close)
        dialog.finished.connect(lambda _code: job.stop() if job.running() else None)

        layout = QtWidgets.QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(where)
        layout.addWidget(own)
        layout.addWidget(own_note)
        layout.addWidget(status)
        layout.addWidget(buttons)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()

    def _show_shared(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("What is shared")
        dialog.resize(640, 560)
        text = QtWidgets.QPlainTextEdit()
        text.setReadOnly(True)
        text.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        text.setPlainText(
            "Exactly what leaves this computer, word for word. Recipes wait "
            f"{sharing.HOLD_SECONDS // 60} minutes before they are sent, and "
            "reverting a build withdraws its recipe. Recipes are only "
            "collected for now, and a person reviews each one.\n\n"
            + sharing.shared_report())
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        close.rejected.connect(dialog.reject)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(text, 1)
        layout.addWidget(close)
        run = getattr(dialog, "exec", None) or dialog.exec_
        run()
