"""The learning paths dialog: pick a course and a lesson for Teach mode."""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtWidgets

from . import learnpaths

TICK = "✓"
SLUG_ROLE = QtCore.Qt.UserRole
INDEX_ROLE = QtCore.Qt.UserRole


class LearnPathsDialog(QtWidgets.QDialog):
    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Learning paths")
        self.setObjectName("copilotLearnPaths")
        self.resize(760, 460)
        self.colors = colors
        self.choice: tuple[str, int] | None = None
        self._paths = learnpaths.all_paths()
        self._confirm_reset = False

        self._build()
        self._style()
        self._fill_paths()
        if self.paths.count():
            self.paths.setCurrentRow(0)
        else:
            self._refresh_buttons()

    # ------------------------------------------------------------------ UI

    def _build(self):
        title = QtWidgets.QLabel("Learning paths")
        title.setObjectName("section")
        hint = QtWidgets.QLabel(
            "Each lesson is a small project you build with the Teach mentor. "
            "It guides you and never hands over the answer.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)

        self.paths = QtWidgets.QListWidget()
        self.paths.setMinimumWidth(250)
        self.paths.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.paths.currentRowChanged.connect(self._show_path)

        self.summary = QtWidgets.QLabel()
        self.summary.setObjectName("dim")
        self.summary.setWordWrap(True)
        self.lessons = QtWidgets.QListWidget()
        self.lessons.currentRowChanged.connect(self._refresh_buttons)
        self.lessons.itemDoubleClicked.connect(lambda _item: self._start())
        self.goal = QtWidgets.QLabel()
        self.goal.setObjectName("goal")
        self.goal.setWordWrap(True)

        right = QtWidgets.QVBoxLayout()
        right.setSpacing(6)
        right.addWidget(self.summary)
        right.addWidget(self.lessons, 1)
        right.addWidget(self.goal)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.paths, 0)
        body.addLayout(right, 1)

        self.start = QtWidgets.QToolButton(text="Start lesson")
        self.start.setObjectName("primary")
        self.start.clicked.connect(self._start)
        self.mark = QtWidgets.QToolButton(text="Mark as done")
        self.mark.setObjectName("plain")
        self.mark.setToolTip("Tick this lesson without doing it again")
        self.mark.clicked.connect(self._mark_done)
        self.restart = QtWidgets.QToolButton(text="Start over")
        self.restart.setObjectName("plain")
        self.restart.setToolTip("Clear the progress of this path")
        self.restart.clicked.connect(self._start_over)
        self.close_button = QtWidgets.QToolButton(text="Close")
        self.close_button.setObjectName("plain")
        self.close_button.clicked.connect(self.reject)

        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.mark)
        buttons.addWidget(self.restart)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.start)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(body, 1)
        layout.addLayout(buttons)

    def _style(self):
        c = self.colors
        self.setStyleSheet(f"""
            QLabel#section {{ font-size: large; font-weight: 600; }}
            QLabel#dim {{ color: {c['dim']}; }}
            QLabel#goal {{
                border: 1px solid {c['border']}; border-left: 3px solid {c['accent']};
                border-radius: 4px; padding: 8px 10px; background: {c['user_bg']};
            }}
            QListWidget {{
                background: {c['input_bg']}; border: 1px solid {c['border']};
                border-radius: 5px; padding: 3px; outline: 0;
            }}
            QListWidget::item {{ padding: 6px 8px; border-radius: 4px; }}
            QListWidget::item:selected {{
                background: {c['user_bg']}; color: {c['text']};
                border-left: 3px solid {c['accent']};
            }}
            QToolButton#plain, QToolButton#primary {{
                padding: 5px 14px; border: 1px solid {c['border']};
                border-radius: 5px; background: transparent; color: {c['text']};
            }}
            QToolButton#primary {{ border-color: {c['accent']}; }}
            QToolButton#plain:hover, QToolButton#primary:hover {{
                border-color: {c['accent']};
            }}
            QToolButton:disabled {{ color: {c['dim']}; border-color: {c['border']}; }}
        """)

    # ------------------------------------------------------------- content

    def _current(self) -> dict | None:
        row = self.paths.currentRow()
        return self._paths[row] if 0 <= row < len(self._paths) else None

    def _path_text(self, path: dict) -> str:
        total = len(path["lessons"])
        done = learnpaths.progress(path["slug"])
        return f"{path['title']}\n{path['level'].capitalize()}  ·  {done} of {total}"

    def _fill_paths(self):
        self.paths.clear()
        for path in self._paths:
            item = QtWidgets.QListWidgetItem(self._path_text(path))
            item.setData(SLUG_ROLE, path["slug"])
            self.paths.addItem(item)

    def _refresh_path_rows(self):
        for row, path in enumerate(self._paths):
            self.paths.item(row).setText(self._path_text(path))

    def _lesson_text(self, index: int, lesson: dict, finished: bool) -> str:
        mark = TICK if finished else "  "
        return f"{mark}   {index + 1}. {lesson['title']}"

    def _show_path(self, _row: int = 0, keep: int | None = None):
        self._confirm_reset = False
        path = self._current()
        self.lessons.blockSignals(True)
        self.lessons.clear()
        if path is None:
            self.summary.setText("")
            self.lessons.blockSignals(False)
            self._refresh_buttons()
            return
        self.summary.setText(path["summary"])
        finished = learnpaths._done(path["slug"])
        for index, lesson in enumerate(path["lessons"]):
            self.lessons.addItem(self._lesson_text(index, lesson, index in finished))
        target = keep if keep is not None else learnpaths.next_lesson(path["slug"])
        self.lessons.blockSignals(False)
        self.lessons.setCurrentRow(0 if target is None else target)
        self._refresh_buttons()

    def _lesson_index(self) -> int | None:
        path = self._current()
        row = self.lessons.currentRow()
        if path is None or not 0 <= row < len(path["lessons"]):
            return None
        return row

    def _refresh_buttons(self, _row: int = 0):
        path = self._current()
        index = self._lesson_index()
        has = path is not None and index is not None
        self.start.setEnabled(has)
        self.mark.setEnabled(has)
        self.restart.setEnabled(path is not None)
        self.goal.setVisible(has)
        if not has:
            return
        slug = path["slug"]
        finished = index in learnpaths._done(slug)
        resuming = (learnpaths.progress(slug) > 0
                    and index == learnpaths.next_lesson(slug))
        self.start.setText("Continue" if resuming else "Start lesson")
        self.mark.setText("Done" if finished else "Mark as done")
        self.mark.setEnabled(not finished)
        self.restart.setText("Really start over?" if self._confirm_reset
                             else "Start over")
        self.goal.setText("Goal: " + path["lessons"][index]["goal"])

    # ------------------------------------------------------------- actions

    def _start(self):
        path = self._current()
        index = self._lesson_index()
        if path is None or index is None:
            return
        self.choice = (path["slug"], index)
        self.accept()

    def _mark_done(self):
        path = self._current()
        index = self._lesson_index()
        if path is None or index is None:
            return
        learnpaths.mark_done(path["slug"], index)
        self._refresh_path_rows()
        after = learnpaths.next_lesson(path["slug"])
        self._show_path(keep=after if after is not None else index)

    def _start_over(self):
        path = self._current()
        if path is None:
            return
        if not self._confirm_reset:
            self._confirm_reset = True
            self.restart.setText("Really start over?")
            return
        learnpaths.reset(path["slug"])
        self._refresh_path_rows()
        self._show_path()
