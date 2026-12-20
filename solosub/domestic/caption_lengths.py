"""Live local preview of subtitle length preferences. Does not run a model."""

from __future__ import annotations

import json
from bisect import bisect_right
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import sidecar, typeset
from ..captions import dump, validate
from .intake import atomic_text

PANEL = """
QWidget#layoutEditor {background:#f6f8fb; border:1px solid #dde5ec; border-radius:12px}
#layoutEditor * {font-family:"Microsoft YaHei UI";font-size:13px;color:#213447;background:transparent}
#layoutEditor QLabel {border:0;padding:0}
#layoutEditor QPushButton, #layoutEditor QSpinBox, #layoutEditor QComboBox {
 background:white; border:1px solid #cad6e2; border-radius:7px; padding:5px 9px; min-height:19px}
#layoutEditor QPushButton:hover {background:#eaf2ff;border-color:#8caffc}
#layoutEditor QPushButton:checked {background:#214ac0;border-color:#214ac0;color:white;font-weight:600}
#layoutEditor QSlider::groove:horizontal {height:5px;border-radius:2px;background:#d5dfed}
#layoutEditor QSlider::handle:horizontal {width:14px;margin:-5px 0;border-radius:7px;background:#3465ec}
#layoutEditor QSlider::sub-page:horizontal {border-radius:2px;background:#3465ec}
#layoutEditor QLabel#sample {font-size:12px;color:#566677}
#layoutEditor QFrame#plate {background:#122438;border:0;border-radius:10px}
#layoutEditor QFrame#plate QLabel {color:white;font-size:18px;font-weight:700}
#layoutEditor QFrame#plate QLabel#compareSample {color:#82e3fc;font-size:17px}
#layoutEditor QComboBox QAbstractItemView {color:#132d41;background:white;selection-background-color:#d2e5ff}
"""


def text_label(s, name=""):
    label = QLabel(s)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        label.setObjectName(name)
    return label


def row_widget(spacing=10):
    frame = QWidget()
    row = QHBoxLayout(frame)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    return frame, row


class Lengths(QFrame):
    changed = Signal()

    def __init__(self, values=None, *, solo=True, allow_dual=True, demo=True):
        super().__init__()
        self.setObjectName("layoutEditor")
        self.setStyleSheet(PANEL)
        self.settings = typeset.profile(values)
        self.fields = {}
        self.demo = demo
        self.setMinimumWidth(408)
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(10)
        self.solo = QPushButton("单轨")
        self.dual = QPushButton("双轨")
        self.reset = QPushButton("恢复建议")
        self.group = QButtonGroup(self)
        head, buttons = row_widget(5)
        for control in (self.solo, self.dual):
            control.setCheckable(True)
            self.group.addButton(control)
            buttons.addWidget(control)
            control.setAutoDefault(False)
        self.dual.setEnabled(allow_dual)
        (self.solo if solo or not allow_dual else self.dual).setChecked(True)
        self.reset.setAutoDefault(False)
        buttons.addStretch()
        buttons.addWidget(self.reset)
        self.reset.clicked.connect(self.restore)
        self.group.buttonClicked.connect(self.sync)
        box.addWidget(head)
        for key, title in (("solo", "单轨"), ("a", "A 轨"), ("b", "B 轨")):
            wrap, line = row_widget()
            line.addWidget(text_label(title))
            form = QComboBox()
            form.addItems(["单行", "双行"])
            form.setMinimumWidth(78)
            form.setAccessibleName(title + "排版")
            line.addWidget(form)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(title + "每行字数")
            slider.setMinimumWidth(75)
            line.addWidget(slider, 1)
            num = QSpinBox()
            num.setAccessibleName(title + "每行字数")
            num.setSuffix(" 字")
            num.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            num.setKeyboardTracking(False)
            num.setMinimumWidth(78)
            line.addWidget(num)
            advice = text_label("", "sample")
            line.addWidget(advice)
            self.fields[key] = (wrap, form, slider, num, advice)
            form.currentIndexChanged.connect(lambda i, k=key: self.choose(k, i + 1))
            for widget in (num, slider):
                widget.valueChanged.connect(lambda n, k=key: self.adjust(k, n))
            box.addWidget(wrap)
        self.plate = QFrame()
        self.plate.setObjectName("plate")
        plate = QVBoxLayout(self.plate)
        plate.setContentsMargins(9, 12, 9, 12)
        plate.setSpacing(4)
        self.primary = text_label("")
        self.secondary = text_label("", "compareSample")
        for line in (self.primary, self.secondary):
            line.setWordWrap(True)
            line.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            plate.addWidget(line)
        self.plate.setMinimumHeight(79)
        box.addWidget(self.plate)
        self.help = text_label(
            "按中文显示宽度折算，保留完整词组，短句不强行拆开。", "sample"
        )
        self.help.setWordWrap(True)
        box.addWidget(self.help)
        self.sample_rows = [[0, 6, typeset.SAMPLE]]
        self.sample_plan = None
        self.sync()

    def choose(self, key, lines):
        self.settings[key][0] = lines
        self.sync()

    def adjust(self, key, number):
        values = self.settings[key]
        values[values[0]] = number
        self.sync()

    def restore(self):
        for key in self.active():
            i = self.settings[key][0]
            self.settings[key][i] = typeset.DEFAULTS[key][i]
        self.sync()

    def active(self):
        return ("a", "b") if self.dual.isChecked() else ("solo",)

    def sync(self):
        for key, (widget, form, slider, num, advice) in self.fields.items():
            widget.setVisible(key in self.active())
            lines = self.settings[key][0]
            form.blockSignals(True)
            form.setCurrentIndex(lines - 1)
            form.blockSignals(False)
            for control in (slider, num):
                control.blockSignals(True)
                control.setRange(*typeset.limits(key, lines))
                control.setValue(self.settings[key][lines])
                control.blockSignals(False)
            advice.setText(f"建议 {typeset.DEFAULTS[key][lines]} 字")
        self.secondary.setVisible(self.dual.isChecked())
        if self.demo:
            if self.sample_plan is None:
                self.sample_plan = typeset.compile_rows(self.sample_rows)
            for k, line in zip(self.active(), (self.primary, self.secondary)):
                value = typeset.typeset(
                    self.sample_rows, self.sample_plan, self.settings[k]
                )
                line.setText(value[0][2])
        self.changed.emit()

    def value(self):
        return typeset.profile(self.settings)


def preview_data(path, rows):
    """Load inline plans only, never follow links or execute the HTML."""
    path = Path(path)
    page = path.parent / "打开字幕复听.html"
    try:
        if page.is_file() and not page.is_symlink():
            payload = json.loads(
                page.read_text("utf-8-sig")
                .split("id=data>", 1)[1]
                .split("</script>", 1)[0]
            )
            index = payload["tracks"]
            match = next(k for k, item in index.items() if item["cues"] == rows)
            return payload, match
    except (KeyError, TypeError, StopIteration, ValueError, IndexError, OSError):
        pass
    return {"tracks": {"a": {"name": path.stem, "cues": rows}}}, "a"


class LiveLayout(QDialog):
    """A nonmodal, local view. Source SRTs and saved review notes stay immutable."""

    def __init__(self, window, path, values):
        super().__init__(window, Qt.WindowType.Tool)
        self.setWindowTitle("字幕排版 · solosub")
        self.player = window.player
        self.path = Path(path)
        self.data, self.a = preview_data(path, self.player.rows)
        self.index = self.data["tracks"]
        self.plans = self.data.get("layoutPlans", {})
        self.setStyleSheet(
            "QDialog{background:#fff} QDialog>QPushButton{padding:6px 12px}"
        )
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 12, 12, 12)
        self.second = QComboBox()
        for key, meta in self.index.items():
            if key != self.a:
                self.second.addItem("B 轨   " + meta["name"], key)
        preferred = self.second.findData(self.data.get("preferredTrack"))
        if preferred >= 0:
            self.second.setCurrentIndex(preferred)
        self.second.setAccessibleName("选择 B 轨字幕")
        self.second.setMinimumHeight(32)
        box.addWidget(self.second)
        self.editor = Lengths(
            self.data.get("captionLengths") or values,
            demo=False,
            solo=preferred < 0,
            allow_dual=self.second.count() > 0,
        )
        box.addWidget(self.editor)
        bar, layout = row_widget(6)
        self.lane = QComboBox()
        self.lane.addItems(["A 轨", "B 轨"])
        self.save = QPushButton("另存字幕")
        self.save.setAutoDefault(False)
        self.save.setToolTip("另存 SRT 或 ASS，不覆盖本项目的原字幕")
        self.close_btn = QPushButton("完成")
        self.close_btn.setAutoDefault(False)
        self.restore = QPushButton("原排版")
        self.restore.setCheckable(True)
        self.restore.setAutoDefault(False)
        layout.addWidget(self.restore)
        layout.addStretch()
        layout.addWidget(self.lane)
        layout.addWidget(self.save)
        layout.addWidget(self.close_btn)
        box.addWidget(bar)
        self.save.clicked.connect(self.save_as)
        self.close_btn.clicked.connect(self.accept)
        self.second.currentIndexChanged.connect(self.refresh)
        self.editor.changed.connect(self.reset_view)
        self.restore.toggled.connect(self.refresh)
        self.preview = {}
        self.refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.sample)
        self.resize(530, self.sizeHint().height())

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.sample()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def reset_view(self):
        if self.restore.isChecked():
            self.restore.setChecked(False)
        else:
            self.refresh()

    def refresh(self):
        dual = self.editor.dual.isChecked()
        self.second.setVisible(dual)
        self.lane.setVisible(dual)
        if not dual:
            self.lane.setCurrentIndex(0)
        self.preview = {}
        exact = True
        for k in self.editor.active():
            lane = self.second.currentData() if k == "b" else self.a
            rows = self.index[lane]["cues"]
            if lane not in self.plans:
                self.plans[lane] = typeset.compile_rows(rows)
            plan = self.plans[lane]
            exact = exact and plan.get("aligned", False)
            rendered = (
                rows
                if self.restore.isChecked()
                else typeset.typeset(rows, plan, self.editor.settings[k])
            )
            self.preview[k] = ([r[0] for r in rendered], rendered)
        self.player.layout_tracks = list(self.preview.values())
        self.player.cc.setChecked(True)
        self.player.canvas.update()
        self.status = "按原字时间分屏" if exact else "缺少字时间时按原句内估时"
        if self.restore.isChecked():
            self.status = "正在显示原排版"
        self.sample()

    def sample(self):
        t = self.player.position
        nearest = False
        for (starts, rows), label in zip(
            self.preview.values(), (self.editor.primary, self.editor.secondary)
        ):
            i = bisect_right(starts, t) - 1
            if i < 0 or rows[i][1] <= t:
                nearest = True
                if i < 0 or (i + 1 < len(rows) and starts[i + 1] - t < t - rows[i][1]):
                    i += 1
            label.setText(rows[i][2])
        self.editor.help.setText(
            ("参考最近一句" if nearest else "当前字幕") + " · " + self.status
        )

    def save_as(self):
        lane = self.lane.currentIndex()
        rows = list(self.preview.values())[lane][1]
        target = self.path.with_name(
            self.path.stem + (" · B轨" if lane else "") + " · 排版副本.srt"
        )
        name, kind = QFileDialog.getSaveFileName(
            self, "另存字幕", str(target), "剪辑 SRT (*.srt);;样式 ASS (*.ass)"
        )
        if not name:
            return
        p = Path(name)
        if p.suffix.lower() not in (".ass", ".srt"):
            p = p.with_suffix(".ass" if "ASS" in kind else ".srt")
            if p.exists():
                QMessageBox.warning(self, "另存字幕", "文件已存在，请选择其他文件名。")
                return
        try:
            if p.resolve() in (
                self.path.resolve(),
                self.path.with_suffix(".ass").resolve(),
            ):
                raise ValueError("保留原始成稿，请另选一个文件名。")
            validate(rows, max(self.player.length, rows[-1][1]))
            body = (
                sidecar.render(rows, *self.player.caption_position)
                if p.suffix.lower() == ".ass"
                else dump(rows)
            )
            atomic_text(p, body, "utf-8-sig")
            self.editor.help.setText("已另存  " + p.name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "另存字幕", str(exc))
