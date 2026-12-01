"""The Overnight queue window: line up caches and renders, press Start, go home."""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtGui, QtWidgets

from . import batchqueue

NOTE = ("The queue runs inside this Houdini, so leave Houdini open. Other work "
        "in this window waits between frames. If the computer is about to run "
        "out of memory, the queue stops safely and writes its report.")

COLUMNS = ("Node", "Start", "End", "Step", "Frames", "Status", "Output")
STATUS_TEXT = {"waiting": "waiting", "running": "running", "done": "done",
               "failed": "failed", "stopped": "stopped", "skipped": "skipped"}


def _stylesheet(c: dict) -> str:
    mono = "font-family: Consolas, 'Courier New', monospace;"
    return f"""
        QLabel#dim {{ color: {c['dim']}; }}
        QLabel#mono {{ {mono} }}
        QLabel#note {{
            color: {c['dim']}; border: 1px solid {c['border']};
            border-left: 3px solid {c['accent']}; border-radius: 4px;
            padding: 8px 10px; background: {c['user_bg']};
        }}
        QTableWidget {{
            background: {c['input_bg']}; border: 1px solid {c['border']};
            border-radius: 5px; gridline-color: {c['border']}; {mono}
        }}
        QHeaderView::section {{
            background: {c['user_bg']}; color: {c['dim']}; padding: 4px 6px;
            border: none; border-bottom: 1px solid {c['border']};
        }}
        QSpinBox {{
            background: {c['input_bg']}; border: 1px solid {c['border']};
            padding: 1px 4px; {mono}
        }}
        QListWidget {{
            background: {c['input_bg']}; border: 1px solid {c['border']};
            border-radius: 5px; {mono}
        }}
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
    """


def _seconds_text(seconds: float) -> str:
    return batchqueue.format_seconds(seconds)


class _PickDialog(QtWidgets.QDialog):
    """Pick the nodes to add; the nodes selected in the scene start ticked."""

    def __init__(self, colors: dict, entries: list[dict], ticked: set[str],
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add to the queue")
        self.setStyleSheet(_stylesheet(colors))
        self.resize(560, 380)
        self.entries = entries
        self.list = QtWidgets.QListWidget()
        for entry in entries:
            start, end, step = entry["frames"]
            text = f"{entry['path']}   {start}-{end}"
            if step != 1:
                text += f" by {step}"
            item = QtWidgets.QListWidgetItem(text)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if entry["path"] in ticked
                               else QtCore.Qt.Unchecked)
            item.setToolTip(f"{entry['label']}\nOutput: {entry['output'] or 'not set'}")
            self.list.addItem(item)
        empty = QtWidgets.QLabel(
            "No caches or renders were found in this scene. Add a Geometry "
            "ROP, a File Cache or a render node first.")
        empty.setObjectName("dim")
        empty.setWordWrap(True)
        empty.setVisible(not entries)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("Tick what the queue should run:"))
        layout.addWidget(self.list, 1)
        layout.addWidget(empty)
        layout.addWidget(buttons)

    def chosen(self) -> list[dict]:
        return [entry for number, entry in enumerate(self.entries)
                if self.list.item(number).checkState() == QtCore.Qt.Checked]


class QueueDialog(QtWidgets.QDialog):
    """Non-modal: the panel shows it and keeps a reference."""

    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Overnight queue")
        self.setObjectName("copilotQueue")
        self.resize(780, 480)
        self.colors = colors
        self.jobs: list[batchqueue.Job] = []
        self.runner = batchqueue.QueueRunner(self)
        self.runner.progress.connect(self._on_progress)
        self.runner.finished.connect(self._on_finished)
        self._building = False
        self._build()
        self.setStyleSheet(_stylesheet(colors))
        self._set_running(False)

    # ------------------------------------------------------------------ UI

    def _button(self, text: str, slot, name: str = "plain", tip: str = ""):
        button = QtWidgets.QToolButton(text=text)
        button.setObjectName(name)
        if tip:
            button.setToolTip(tip)
        button.clicked.connect(slot)
        return button

    def _build(self):
        title = QtWidgets.QLabel("Overnight queue")
        title.setStyleSheet("font-size: large; font-weight: 600;")
        intro = QtWidgets.QLabel(
            "Line up the caches and renders of this scene. They run in this "
            "order, one frame at a time.")
        intro.setObjectName("dim")
        intro.setWordWrap(True)

        self.table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for column, width in ((1, 64), (2, 64), (3, 44)):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.Fixed)
            self.table.setColumnWidth(column, width)
        for column in (4, 5):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeToContents)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)

        self.add_button = self._button(
            "Add…", self._add, tip="Pick caches and renders from this scene")
        self.remove_button = self._button("Remove", self._remove)
        self.up_button = self._button("Up", lambda: self._move(-1))
        self.down_button = self._button("Down", lambda: self._move(1))
        self.start_button = self._button(
            "Start", self._start, "primary", "Run the queue from the top")
        self.stop_button = self._button(
            "Stop", self._stop, tip="Finish the current frame, then stop")
        self.report_button = self._button(
            "Open last report", self._open_report)

        edit_row = QtWidgets.QHBoxLayout()
        edit_row.setSpacing(6)
        for button in (self.add_button, self.remove_button, self.up_button,
                       self.down_button):
            edit_row.addWidget(button)
        edit_row.addStretch(1)
        edit_row.addWidget(self.report_button)
        edit_row.addWidget(self.stop_button)
        edit_row.addWidget(self.start_button)

        self.status = QtWidgets.QLabel("Nothing queued yet.")
        self.status.setObjectName("mono")
        self.status.setWordWrap(True)
        self.estimate = QtWidgets.QLabel("")
        self.estimate.setObjectName("dim")
        note = QtWidgets.QLabel(NOTE)
        note.setObjectName("note")
        note.setWordWrap(True)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(intro)
        layout.addWidget(self.table, 1)
        layout.addLayout(edit_row)
        layout.addWidget(self.status)
        layout.addWidget(self.estimate)
        layout.addWidget(note)

    # ---------------------------------------------------------------- table

    def add_jobs(self, jobs: list[batchqueue.Job]) -> None:
        """Append jobs (the panel or a test can call this directly)."""
        self.jobs.extend(jobs)
        self._rebuild()
        self._say(f"{len(self.jobs)} in the queue." if self.jobs else
                  "Nothing queued yet.")

    def _spin(self, job: batchqueue.Job, field: str, low: int):
        spin = QtWidgets.QSpinBox()
        spin.setRange(low, 10_000_000)
        spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        spin.setValue(int(round(getattr(job, field))))
        spin.valueChanged.connect(
            lambda value, j=job, f=field: self._edited(j, f, value))
        return spin

    def _edited(self, job: batchqueue.Job, field: str, value: int) -> None:
        if self._building:
            return
        setattr(job, field, float(value))
        self._refresh()

    def _rebuild(self, select: list[int] | None = None) -> None:
        self._building = True
        try:
            self.table.setRowCount(0)
            for row, job in enumerate(self.jobs):
                self.table.insertRow(row)
                item = QtWidgets.QTableWidgetItem(job.path)
                item.setToolTip(job.label or job.path)
                self.table.setItem(row, 0, item)
                self.table.setCellWidget(row, 1, self._spin(job, "start", -10_000_000))
                self.table.setCellWidget(row, 2, self._spin(job, "end", -10_000_000))
                self.table.setCellWidget(row, 3, self._spin(job, "step", 1))
                for column in (4, 5, 6):
                    self.table.setItem(row, column, QtWidgets.QTableWidgetItem(""))
        finally:
            self._building = False
        self._refresh()
        flags = (QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows)
        for row in select or []:
            if 0 <= row < self.table.rowCount():
                self.table.selectionModel().select(
                    self.table.model().index(row, 0), flags)

    def _refresh(self) -> None:
        """Update the read-only cells from the jobs."""
        dim = QtGui.QColor(self.colors["dim"])
        for row, job in enumerate(self.jobs):
            if row >= self.table.rowCount():
                break
            self.table.item(row, 4).setText(f"{job.frames_done} of {job.total}")
            status = STATUS_TEXT.get(job.status, job.status)
            if job.seconds and job.status != "waiting":
                status += f"  {_seconds_text(job.seconds)}"
            cell = self.table.item(row, 5)
            cell.setText(status)
            cell.setToolTip(job.error)
            if job.status in ("failed", "stopped"):
                cell.setForeground(QtGui.QBrush(QtGui.QColor("#e0605a")))
            else:
                cell.setForeground(QtGui.QBrush(dim if job.status == "waiting"
                                                else QtGui.QColor(self.colors["text"])))
            out = self.table.item(row, 6)
            out.setText(batchqueue._folder(job.output))
            out.setForeground(QtGui.QBrush(dim))

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    # -------------------------------------------------------------- actions

    def _add(self) -> None:
        entries = batchqueue.candidates()
        dialog = _PickDialog(self.colors, entries,
                             set(batchqueue.selected_paths()), self)
        run = getattr(dialog, "exec", None) or dialog.exec_   # PySide2
        if run() != QtWidgets.QDialog.Accepted:
            return
        self.add_jobs([batchqueue.job_from_candidate(e) for e in dialog.chosen()])

    def _remove(self) -> None:
        rows = set(self._selected_rows())
        if not rows:
            return
        self.jobs = [j for n, j in enumerate(self.jobs) if n not in rows]
        self._rebuild()
        self._say(f"{len(self.jobs)} in the queue." if self.jobs else
                  "Nothing queued yet.")

    def _move(self, direction: int) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        picked = [n in rows for n in range(len(self.jobs))]
        order = rows if direction < 0 else rows[::-1]
        for row in order:
            target = row + direction
            if 0 <= target < len(self.jobs) and not picked[target]:
                self.jobs[row], self.jobs[target] = self.jobs[target], self.jobs[row]
                picked[row], picked[target] = False, True
        self._rebuild(select=[n for n, flag in enumerate(picked) if flag])

    def _start(self) -> None:
        if not self.jobs:
            self._say("Add something to the queue first.")
            return
        if self.runner.running():
            return
        self._set_running(True)
        self._say("Starting…")
        self.runner.start(self.jobs)

    def _stop(self) -> None:
        if self.runner.running():
            self._say("Stopping after this frame…")
            self.runner.stop()

    def _open_report(self) -> None:
        report = batchqueue.latest_report()
        if report is None:
            self._say("There is no report yet. One is written when a run ends.")
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(report)))

    # -------------------------------------------------------------- running

    def _set_running(self, running: bool) -> None:
        for button in (self.add_button, self.remove_button, self.up_button,
                       self.down_button, self.start_button):
            button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.NoSelection if running
            else QtWidgets.QAbstractItemView.ExtendedSelection)
        for row in range(self.table.rowCount()):
            for column in (1, 2, 3):
                widget = self.table.cellWidget(row, column)
                if widget is not None:
                    widget.setEnabled(not running)

    def _say(self, text: str) -> None:
        self.status.setText(text)

    def _on_progress(self, index: int, frame: int, message: str) -> None:
        self._say(message)
        self._refresh()
        left = batchqueue.estimate_left(self.jobs)
        self.estimate.setText(
            "" if left is None else f"About {_seconds_text(left)} left (estimate).")

    def _on_finished(self, report_path: str) -> None:
        self._set_running(False)
        self._refresh()
        self.estimate.setText("")
        reason = self.runner.reason or "The queue ended."
        where = f" Report: {report_path}" if report_path else " The report could not be written."
        self._say(reason + where)

    def closeEvent(self, event) -> None:
        """Closing the window never kills a running queue: it only hides."""
        if self.runner.running():
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)
