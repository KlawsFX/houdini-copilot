"""The Animate page: text-to-motion segments in, a KineFX skeleton out."""

from __future__ import annotations

import random
import subprocess

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtGui, QtWidgets

from . import markdown, motion, runner

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

EXAMPLE = "A person walks forward cautiously"


def list_gpus() -> list[tuple[str, str]]:
    """[(index, label)] from nvidia-smi, least-used first. Empty if none."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4, creationflags=flags,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 4 and parts[0].isdigit():
            index, name, used, total = parts
            name = name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
            free = (int(total) - int(used)) / 1024.0
            gpus.append((int(used), index, f"GPU {index} · {name} · {free:.0f} GB free"))
    return [(index, label) for _used, index, label in sorted(gpus)]


def import_bvh(path, name: str, info: dict) -> str:
    """Create a geo with a KineFX Mocap Import of the BVH. Returns its path."""
    with hou.undos.group("Copilot: import motion"):
        geo = hou.node("/obj").createNode("geo", name, run_init_scripts=False)
        clip = geo.createNode("kinefx::mocapimport", "motion")
        clip.parm("filetype").set("biovision")
        clip.parm("bvhfile").set(str(path).replace("\\", "/"))
        clip.parm("scale").set(motion.suggest_scale(info["height"]))
        last = clip
        if info.get("static_root"):
            # Bypass this node to get the file's original root joint back.
            drop = geo.createNode("blast", "drop_static_root")
            drop.setInput(0, clip)
            drop.parm("group").set("@name=" + info["static_root"])
            drop.parm("grouptype").set("points")
            last = drop
        out = geo.createNode("null", "OUT_motion")
        out.setInput(0, last)
        out.setDisplayFlag(True)
        out.setRenderFlag(True)
        geo.layoutChildren()
        geo.setSelected(True, clear_all_selected=True)
    # Make the whole clip playable; the scene's frame rate is left alone
    # (Mocap Import plays back by time, so 30 fps motion stays real-time).
    end = max(2, int(round(info["seconds"] * hou.fps())) + 1)
    hou.playbar.setPlaybackRange(1, end)
    if hou.playbar.frameRange()[1] < end:
        hou.playbar.setFrameRange(hou.playbar.frameRange()[0], end)
    hou.setFrame(1)
    return geo.path()


class SegmentRow(QtWidgets.QWidget):
    removed = QtCore.Signal(object)
    submitted = QtCore.Signal()

    def __init__(self, text: str = "", seconds: float = 4.0, parent=None):
        super().__init__(parent)
        self.text = QtWidgets.QLineEdit(text)
        self.text.setObjectName("segment")
        self.text.setPlaceholderText("Describe one action, e.g. " + EXAMPLE.lower())
        self.text.returnPressed.connect(self.submitted)
        self.seconds = QtWidgets.QDoubleSpinBox()
        self.seconds.setRange(motion.MIN_SECONDS, motion.MAX_SECONDS)
        self.seconds.setSingleStep(0.5)
        self.seconds.setDecimals(1)
        self.seconds.setSuffix(" s")
        self.seconds.setValue(seconds)
        self.seconds.setToolTip("Length of this action")
        self.remove = QtWidgets.QToolButton(text="✕")
        self.remove.setObjectName("plain")
        self.remove.setToolTip("Remove this segment")
        self.remove.clicked.connect(lambda: self.removed.emit(self))
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.text, 1)
        row.addWidget(self.seconds)
        row.addWidget(self.remove)

    def value(self) -> tuple[str, float]:
        return self.text.text(), float(self.seconds.value())


class AnimatePage(QtWidgets.QWidget):
    """Text-to-motion form. Emits changed() whenever its busy state flips."""

    changed = QtCore.Signal()

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self._colors = colors
        self.proc = None
        self._output = ""
        self._stem = None
        self._stopped = False
        self.rows: list[SegmentRow] = []
        self.log_items: list[str] = []  # markdown blocks, newest last
        self.last_import = ""

        heading = QtWidgets.QLabel("Text to motion")
        heading.setObjectName("heading")
        blurb = QtWidgets.QLabel(
            "Each segment is one action. They are generated in order as a "
            "single clip and imported as a KineFX skeleton.")
        blurb.setObjectName("dim")
        blurb.setWordWrap(True)

        self.rows_layout = QtWidgets.QVBoxLayout()
        self.rows_layout.setSpacing(6)
        self.add_button = QtWidgets.QToolButton(text="Add segment")
        self.add_button.setObjectName("plain")
        self.add_button.clicked.connect(lambda: self.add_segment())

        self.seed = QtWidgets.QSpinBox()
        self.seed.setRange(0, 2**31 - 1)
        self.seed.setValue(random.randint(0, 99999))
        self.seed.setToolTip("Same seed and same segments give the same motion")
        self.reseed = QtWidgets.QToolButton(text="New seed")
        self.reseed.setObjectName("plain")
        self.reseed.clicked.connect(
            lambda: self.seed.setValue(random.randint(0, 99999)))
        self.steps = QtWidgets.QSpinBox()
        self.steps.setRange(10, 200)
        self.steps.setSingleStep(10)
        self.steps.setValue(motion.DEFAULT_STEPS)
        self.steps.setToolTip("Denoising steps: fewer is faster, more is cleaner")
        self.model = QtWidgets.QComboBox()
        for label, value in motion.MODELS:
            self.model.addItem(label, value)
        self.gpu = QtWidgets.QComboBox()
        for index, label in list_gpus():
            self.gpu.addItem(label, index)
        if self.gpu.count() == 0:
            self.gpu.addItem("Default GPU", "")
        self.gpu.setToolTip("Graphics card that runs the motion model")

        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        seed_row = QtWidgets.QHBoxLayout()
        seed_row.setSpacing(6)
        seed_row.addWidget(self.seed, 1)
        seed_row.addWidget(self.reseed)
        form.addRow("Seed", seed_row)
        form.addRow("Steps", self.steps)
        form.addRow("Model", self.model)
        form.addRow("GPU", self.gpu)

        self.log = QtWidgets.QTextBrowser()
        self.log.setObjectName("transcript")
        self.log.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.log.setOpenExternalLinks(True)

        self.total_label = QtWidgets.QLabel()
        self.total_label.setObjectName("dim")
        self.go_button = QtWidgets.QPushButton("Generate")
        self.go_button.setObjectName("go")
        self.go_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.go_button.clicked.connect(self._on_go)
        action_row = QtWidgets.QHBoxLayout()
        action_row.addWidget(self.total_label, 1)
        action_row.addWidget(self.go_button)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(heading)
        layout.addWidget(blurb)
        layout.addLayout(self.rows_layout)
        layout.addWidget(self.add_button, 0, QtCore.Qt.AlignLeft)
        layout.addSpacing(4)
        layout.addLayout(form)
        layout.addWidget(self.log, 1)
        layout.addLayout(action_row)

        self.add_segment()
        self.refresh()

    # ------------------------------------------------------------ segments

    def add_segment(self, text: str = "", seconds: float = 4.0) -> SegmentRow:
        row = SegmentRow(text, seconds)
        row.removed.connect(self.remove_segment)
        row.submitted.connect(self.generate)
        row.seconds.valueChanged.connect(lambda _v: self._update_total())
        self.rows.append(row)
        self.rows_layout.addWidget(row)
        self._update_total()
        return row

    def remove_segment(self, row: SegmentRow):
        if len(self.rows) == 1:
            row.text.clear()
            return
        self.rows.remove(row)
        self.rows_layout.removeWidget(row)
        row.deleteLater()
        self._update_total()

    def segments(self) -> list[tuple[str, float]]:
        return [row.value() for row in self.rows]

    def _update_total(self):
        total = sum(seconds for _text, seconds in self.segments())
        count = len(self.rows)
        self.total_label.setText(
            f"{count} segment{'s' if count != 1 else ''}  ·  {total:g} s")
        for row in self.rows:
            row.remove.setEnabled(not self.busy)

    # ---------------------------------------------------------------- state

    @property
    def busy(self) -> bool:
        return self.proc is not None

    def status_text(self) -> str:
        if self.busy:
            last = [l for l in self._output.replace("\r", "\n").splitlines() if l.strip()]
            return "Generating motion…  " + (last[-1].strip()[:70] if last else "")
        if motion.find_generator() is None:
            return "Text-to-motion runtime not installed (see README, Animate)."
        return "Ready"

    def refresh(self):
        """Re-apply texts and colours (called when the theme or state changes)."""
        c = self._colors()
        self.go_button.setText("Stop" if self.busy else "Generate")
        for widget in (self.add_button, self.seed, self.reseed, self.steps,
                       self.model, self.gpu):
            widget.setEnabled(not self.busy)
        for row in self.rows:
            row.text.setEnabled(not self.busy)
            row.seconds.setEnabled(not self.busy)
        self._update_total()
        self.log.document().setDefaultStyleSheet(
            f"a {{ color: {c['accent']}; text-decoration: none; }}")
        body = "".join(markdown.to_html(block, c) for block in self.log_items)
        self.log.setHtml(f'<body style="color:{c["text"]};">{body}</body>')
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _say(self, block: str):
        self.log_items.append(block)
        self.refresh()

    # ------------------------------------------------------------- generate

    def _on_go(self):
        if self.busy:
            self.stop()
        else:
            self.generate()

    def generate(self):
        if self.busy:
            return
        segments = self.segments()
        problem = motion.validate(segments)
        if problem:
            self._say(problem)
            return
        command = motion.find_generator()
        if command is None:
            self._say(motion.NOT_INSTALLED)
            return
        self._stem = motion.new_output_stem(motion.clean_prompt(segments[0][0]))
        args = command[1:] + motion.build_args(
            segments, self._stem, self.seed.value(), self.steps.value(),
            self.model.currentData())
        total = sum(seconds for _text, seconds in segments)
        self._say(
            f"**Generating** {total:g} s, seed {self.seed.value()}, "
            f"{self.steps.value()} steps\n"
            + "\n".join(f"- {motion.clean_prompt(t)} ({s:g} s)" for t, s in segments))
        self._output = ""
        self._stopped = False

        proc = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        for key in runner.STRIP_ENV:
            env.remove(key)
        for key, value in motion.generator_env(self.gpu.currentData() or "").items():
            env.insert(key, value)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(self._stem.parent))
        proc.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(self._on_output)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self.proc = proc
        self.refresh()
        self.changed.emit()
        proc.start(command[0], args)

    def stop(self):
        if self.proc is not None:
            self._stopped = True
            self.proc.kill()

    def _on_output(self):
        if self.proc is not None:
            data = bytes(self.proc.readAllStandardOutput())
            self._output = (self._output + data.decode("utf-8", "replace"))[-20000:]

    def _on_error(self, error):
        if error == QtCore.QProcess.FailedToStart and self.proc is not None:
            self._say("Could not start the motion generator: "
                      + self.proc.errorString())
            self._finish()

    def _on_finished(self, exit_code=0, _status=None):
        if self.proc is None:
            return
        self._on_output()
        bvh = motion.find_bvh(self._stem.parent)
        if self._stopped:
            self._say("Stopped.")
        elif exit_code != 0 or bvh is None:
            self._say(motion.explain_failure(self._output, exit_code)
                      if exit_code != 0 else
                      "The generator finished but wrote no BVH file.\n\n"
                      f"```\n{self._output.strip()[-600:]}\n```")
        else:
            self._deliver(bvh)
        self._finish()

    def _deliver(self, bvh):
        info = motion.bvh_info(bvh)
        summary = (f"{info['joints']} joints, {info['frames']} frames at "
                   f"{info['fps']:g} fps ({info['seconds']:g} s)")
        if hou is None:
            self._say(f"**Done.** {summary}\n\n`{bvh}`")
            return
        try:
            self.last_import = import_bvh(bvh, motion.node_name(self._stem), info)
        except Exception as exc:
            self._say(f"Motion was generated, but the import failed: {exc}\n\n`{bvh}`")
            return
        self._say(f"**Imported** `{self.last_import}`. {summary}. Press play "
                  "to preview; the playback range now covers the clip.")

    def _finish(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.deleteLater()
        self.refresh()
        self.changed.emit()
