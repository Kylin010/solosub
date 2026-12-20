"""Local font editor for the Premiere panel and the desktop export window."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import interchange
from ..lettering import Frame, Layout, Lettering, ass_text, fit_size, render_movie

SKIN = """
QDialog#typography {background:#202226;}
QWidget{color:#edf1f5;font:13px "Microsoft YaHei UI";background:transparent}
QLabel#title {font-size:19px;font-weight:bold}
QLabel#detail {color:#aab2bf;font-size:12px}
QPushButton,QComboBox,QSpinBox{border-radius:7px;border:1px solid #454a53; background:#30333a; min-height:30px;padding:0 10px;}
QComboBox,QSpinBox {background:#16191d;padding-right:18px}
QComboBox QAbstractItemView{color:#eceff4;background:#25282e;selection-background-color:#344e71}
QPushButton:hover{background:#3d4351;border-color:#747d90}
QPushButton#primary{background:#9acdff;border-color:#9acdff;color:#102944;font-weight:bold}
QPushButton#primary:hover{background:#c3e1ff}
QPushButton:disabled,QComboBox:disabled,QSpinBox:disabled{color:#737b87;background:#272b30;border-color:#333942}
QLabel#safe {color:#87dfc7}
QLabel#wrap {color:#ffd28d;font-weight:bold}
QFrame#review{background:#292d34;border:1px solid #373e47;border-radius:10px;}
QFrame#controls{background:#292c32;border:1px solid #393f49;border-radius:12px;}
QCheckBox{spacing:6px}
QSlider::groove:horizontal {height:4px;background:#535968;border-radius:2px}
QSlider::sub-page:horizontal {background:#91caff;border-radius:2px}
QSlider::handle:horizontal{background:#b7daff;width:14px;border-radius:7px;margin:-5px 0;}
QProgressBar {border:0;background:#373c45;border-radius:6px;height:14px}
QProgressBar::chunk {background:#80caff;border-radius:6px}
"""


def button(text, on_click):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoDefault(False)
    b.clicked.connect(on_click)
    return b


def label(text="", style=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(style)
    return w


def row(layout, gap=8):
    line = QHBoxLayout()
    line.setSpacing(gap)
    layout.addLayout(line)
    return line


def number(minimum, maximum, suffix):
    field = QSpinBox()
    field.setRange(minimum, maximum)
    field.setSuffix(suffix)
    field.setKeyboardTracking(False)
    return field


def timestamp(seconds):
    t = int(seconds)
    return f"{t // 60:02d}:{t % 60:02d}"


class FrameView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(140)
        self.model = self.cue = None

    def paintEvent(self, event):
        if self.model is None:
            return
        frame = self.model.frame
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#121417"))
        painter.drawRoundedRect(self.rect(), 12, 12)
        scale = min(self.width() / frame.width, self.height() / frame.height)
        painter.translate(
            (self.width() - frame.width * scale) / 2,
            (self.height() - frame.height * scale) / 2,
        )
        painter.scale(scale, scale)
        viewport = QRectF(0, 0, frame.width, frame.height)
        painter.setClipRect(viewport)
        shade = QLinearGradient(viewport.topLeft(), viewport.bottomRight())
        shade.setColorAt(0, QColor("#37546a"))
        shade.setColorAt(0.54, QColor("#53658e"))
        shade.setColorAt(1, QColor("#262943"))
        painter.fillRect(viewport, shade)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 83), 1 / scale, Qt.DashLine))
        pad = frame.width * (100 - self.model.style.width) / 200
        painter.drawRect(
            viewport.adjusted(pad, frame.height * 0.02, -pad, -frame.height * 0.02)
        )
        self.model.paint(painter, self.cue)
        painter.end()


class LetteringDialog(QDialog):
    rendered = Signal(object)
    progress = Signal(int)

    def __init__(
        self, parent=None, *, source=None, dest, frame=None, xy=(50, 4), store=None
    ):
        super().__init__(parent)
        self.setObjectName("typography")
        self.setWindowTitle("solosub · 字体与换行")
        self.setStyleSheet(SKIN)
        self.setMinimumSize(660, 548)
        self.resize(776, min(730, self.screen().availableGeometry().height() - 50))
        self.in_pr = frame is not None
        self.frame = frame or Frame()
        self.xy, self.dest = xy, Path(dest)
        self.store = store if store is not None else QSettings("SoloSub", "Typography")
        self.source = None
        self.reply = {}
        self.cancel = Event()
        self.running = False
        self.rows = [
            (0, 3, "这个字号，适合你的画面吗？"),
            (3, 6, "周末一起去海边\n等一场日落"),
        ]
        self.index, self.issues = 0, []
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reflow)
        self.progress.connect(self.progress_update)
        self.rendered.connect(self.done_render)
        outer = QVBoxLayout(self)
        outer.setSpacing(10)
        outer.setContentsMargins(18, 16, 18, 16)
        title = row(outer)
        title.addWidget(label("字体与换行", "title"))
        self.name = label("示例字幕", "detail")
        title.addWidget(self.name, 1)
        self.select_file = button("选择 SRT", self.pick)
        title.addWidget(self.select_file)
        self.reset = button("恢复默认", self.defaults)
        title.addWidget(self.reset)
        self.view = FrameView()
        outer.addWidget(self.view, 1)
        nav = row(outer)
        self.dims = label(
            f"{self.frame.width} × {self.frame.height}  ·  {float(self.frame.fps):.3f} fps",
            "detail",
        )
        nav.addWidget(self.dims)
        nav.addStretch()
        nav.addWidget(button("上一条", lambda: self.move(-1)))
        self.counter = label()
        self.counter.setMinimumWidth(128)
        self.counter.setAlignment(Qt.AlignCenter)
        nav.addWidget(self.counter)
        nav.addWidget(button("下一条", lambda: self.move(1)))

        band = QFrame()
        band.setObjectName("review")
        status = QHBoxLayout(band)
        status.setContentsMargins(13, 7, 10, 7)
        self.warning = label()
        self.warning.setWordWrap(True)
        self.warning.setAccessibleName("行数检查")
        status.addWidget(self.warning, 1)
        self.jump = button("下一处", self.next_issue)
        status.addWidget(self.jump)
        self.fit = button("一键缩小", self.fit_text)
        status.addWidget(self.fit)
        outer.addWidget(band)

        self.controls = QFrame()
        self.controls.setObjectName("controls")
        box = QVBoxLayout(self.controls)
        box.setContentsMargins(13, 12, 13, 12)
        box.setSpacing(9)
        top = row(box)
        top.addWidget(label("字体"))
        self.family = QFontComboBox()
        self.family.setEditable(True)
        self.family.setMinimumWidth(158)
        self.family.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.family.setAccessibleName("字幕字体")
        top.addWidget(self.family, 4)
        self.bold = QCheckBox("加粗")
        top.addWidget(self.bold)
        top.addSpacing(12)
        top.addWidget(label("字号"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(6, max(128, min(720, self.frame.height // 4)))
        self.slider.setMinimumWidth(110)
        self.slider.setAccessibleName("字号滑块")
        top.addWidget(self.slider, 3)
        self.size_box = number(6, self.slider.maximum(), " px")
        self.size_box.setAccessibleName("字号")
        top.addWidget(self.size_box)
        self.slider.valueChanged.connect(self.size_box.setValue)
        self.size_box.valueChanged.connect(self.slider.setValue)
        second = row(box)
        self.ink_btn = button("文字颜色", lambda: self.color("ink"))
        self.edge_btn = button("描边色", lambda: self.color("edge"))
        second.addWidget(self.ink_btn)
        second.addWidget(self.edge_btn)
        self.outline = number(0, 24, " px")
        self.outline.setAccessibleName("描边宽度")
        second.addWidget(self.outline)
        second.addStretch()
        second.addWidget(label("字幕区宽度"))
        self.width_box = number(40, 100, " %")
        self.width_box.setAccessibleName("字幕区宽度")
        second.addWidget(self.width_box)
        self.place = QComboBox()
        self.place.addItems(["原位置", "顶部", "居中", "底部"])
        self.place.setAccessibleName("字幕位置")
        second.addWidget(self.place)
        outer.addWidget(self.controls)
        self.note = label("", "detail")
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        self.bar = QProgressBar()
        self.bar.hide()
        self.bar.setTextVisible(False)
        outer.addWidget(self.bar)

        actions = row(outer)
        self.exit = button("取消", self.reject)
        actions.addWidget(self.exit)
        self.save_button = button("记住样式", self.remember)
        actions.addWidget(self.save_button)
        actions.addStretch()
        self.output = QComboBox()
        self.output.setAccessibleName("字幕样式输出格式")
        self.output.addItem("透明字幕层 · 轻量 MOV", "mov")
        self.output.addItem("透明字幕层 · ProRes 4444", "prores")
        self.output.addItem("带样式字幕 · ASS", "ass")
        self.output.addItem("仅换行 · SRT", "srt")
        actions.addWidget(self.output)
        self.apply = button("导入 PR", self.export)
        self.apply.setObjectName("primary")
        self.apply.setMinimumWidth(95)
        actions.addWidget(self.apply)
        self.defaults(saved=True)
        for signal in (
            self.family.currentFontChanged,
            self.bold.toggled,
            self.size_box.valueChanged,
            self.outline.valueChanged,
            self.width_box.valueChanged,
            self.place.currentIndexChanged,
        ):
            signal.connect(self.changed)
        self.output.currentIndexChanged.connect(self.show_hint)
        if source is not None:
            self.load(source)
        else:
            self.reflow()
            self.show_hint()

    def defaults(self, checked=False, *, saved=False):
        data = {}
        if saved:
            try:
                data = json.loads(self.store.value("style", "{}"))
                if not isinstance(data, dict):
                    data = {}
            except (ValueError, TypeError):
                data = {}
        self.family.setCurrentFont(QFont(str(data.get("family", "Microsoft YaHei UI"))))
        self.bold.setChecked(bool(data.get("bold", True)))
        self.size_box.setValue(
            int(data.get("size", round(self.frame.height * 42 / 720)))
        )
        self.outline.setValue(
            int(data.get("outline", max(1, round(self.frame.height / 320))))
        )
        self.width_box.setValue(int(data.get("width", 88)))
        self.place.setCurrentIndex(
            data.get("placement", 0) if data.get("placement", 0) in range(4) else 0
        )
        self.ink = data.get("ink", "#ffffff")
        self.edge = data.get("edge", "#10151e")
        self.swatches()
        if hasattr(self, "model"):
            self.reflow()

    def load(self, source):
        from ..premiere_picker import read_cues

        path = Path(source).resolve(strict=True)
        if path.suffix.lower() != ".srt":
            raise ValueError("请选择 SRT 字幕。")
        rows = read_cues(path)
        self.rows, self.source, self.index = rows, path, 0
        self.name.setText(
            self.name.fontMetrics().elidedText(path.name, Qt.ElideMiddle, 260)
        )
        self.name.setToolTip(str(path))
        self.reflow()
        self.show_hint()

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择字幕", "", "SRT 字幕 (*.srt)")
        if path:
            try:
                self.load(path)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法打开字幕", str(exc))

    def color(self, key):
        color = QColorDialog.getColor(QColor(getattr(self, key)), self, "选择颜色")
        if color.isValid():
            setattr(self, key, color.name())
            self.swatches()
            self.reflow()

    def swatches(self):
        for btn, tint in ((self.ink_btn, self.ink), (self.edge_btn, self.edge)):
            dot = QPixmap(32, 32)
            dot.fill(Qt.transparent)
            p = QPainter(dot)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#9da7b8"), 1.5))
            p.setBrush(QColor(tint))
            p.drawEllipse(4, 4, 24, 24)
            p.end()
            btn.setIcon(QIcon(dot))

    def current_style(self):
        x, y = self.xy
        if self.place.currentIndex():
            y = (y, 4, 50, 96)[self.place.currentIndex()]
        return Lettering(
            self.family.currentFont().family(),
            self.size_box.value(),
            self.bold.isChecked(),
            self.outline.value(),
            self.width_box.value(),
            self.ink,
            self.edge,
            x,
            y,
        )

    def remember(self):
        data = asdict(self.current_style())
        data["placement"] = self.place.currentIndex()
        self.store.setValue("style", json.dumps(data, ensure_ascii=False))
        self.store.sync()
        self.note.setText("已记住字体和字号。下次打开字体编辑器时自动沿用。")

    def changed(self, *_):
        self.timer.start(70)

    def reflow(self):
        self.timer.stop()
        self.model = Layout(self.frame, self.current_style())
        self.cues = self.model.measure_all(self.rows)
        self.issues = [i for i, c in enumerate(self.cues) if c.more or c.clipped]
        self.increased = sum(c.more for c in self.cues)
        if self.issues and self.index not in self.issues:
            self.index = self.issues[0]
        self.view.model = self.model
        self.jump.setVisible(len(self.issues) > 1)
        self.fit.setVisible(bool(self.issues))
        self.refresh()

    def refresh(self):
        cue = self.cues[self.index]
        self.counter.setText(
            f"{self.index + 1} / {len(self.cues)}   ·   {timestamp(cue.start)}"
        )
        self.view.cue = cue
        self.view.update()
        self.warning.setObjectName("wrap" if self.issues else "safe")
        self.warning.style().unpolish(self.warning)
        self.warning.style().polish(self.warning)
        if not self.issues:
            which = f"共检查 {len(self.cues)} 条" if self.source else "示例字幕"
            self.warning.setText(f"行数未增加   ·   {which}")
            return
        idx = self.index if self.index in self.issues else self.issues[0]
        issue = self.cues[idx]
        what = (
            f"行数变多了   ·   {issue.original} 行 → {len(issue.lines)} 行"
            if issue.more
            else "字幕超出画面，请缩小字号"
        )
        count = self.increased if issue.more else sum(c.clipped for c in self.cues)
        self.warning.setText(
            f"{what}   ·   {timestamp(issue.start)}   ·   共 {count} 处"
        )

    def move(self, n):
        self.index = (self.index + n) % len(self.rows)
        self.refresh()

    def next_issue(self):
        if self.issues:
            self.index = next(
                (i for i in self.issues if i > self.index), self.issues[0]
            )
            self.refresh()

    def fit_text(self):
        self.reflow()
        size = fit_size(self.frame, self.current_style(), self.rows)
        if size is None:
            self.note.setText("最小字号仍放不下，请加宽字幕区或重新断句。")
        else:
            self.size_box.setValue(size)
            self.reflow()

    def show_hint(self, *_):
        target = self.output.currentData()
        movie = target in ("mov", "prores")
        self.apply.setText("导入 PR" if self.in_pr and movie else "另存副本")
        self.apply.setEnabled(self.source is not None)
        if not self.source:
            hint = "当前为示例。选择 SRT 可检查整份字幕。"
        elif movie:
            hint = (
                "保留原字幕轨，优先放到最上方的空视频轨。如有重影，请隐藏原字幕轨。"
                if self.in_pr
                else "只渲染透明字幕，不处理原视频。"
            )
            if target == "prores":
                hint += " ProRes 文件较大。"
        elif target == "ass":
            hint = "ASS 保留字体、字号、颜色和位置。播放设备需要安装所选字体。"
        else:
            hint = "SRT 保留换行和时间码。字体、字号由 PR 的字幕轨样式控制。"
        self.note.setText(hint)

    def export(self):
        if self.running or not self.source:
            return
        self.reflow()
        if any(cue.clipped for cue in self.cues):
            self.note.setText("字幕超出画面。请先缩小字号或加宽字幕区。")
            return
        if (
            self.increased
            and QMessageBox.question(
                self,
                "行数变多了",
                f"有 {self.increased} 条字幕比原稿多出行数。保留新换行并继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        kind = self.output.currentData()
        movie = kind in ("mov", "prores")
        suffix = "mov" if movie else kind
        stem = self.source.stem[:55] + " · 样式"
        if self.in_pr and movie:
            name = stem + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".mov"
            target = self.dest / "透明字幕" / name
        else:
            file, _ = QFileDialog.getSaveFileName(
                self,
                "另存字幕副本",
                str(self.source.with_name(stem + "." + suffix)),
                f"{suffix.upper()} (*.{suffix})",
            )
            if not file:
                return
            target = Path(file)
            if target.suffix.lower() != "." + suffix:
                target = target.with_name(target.name + "." + suffix)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                raise ValueError("请使用新文件名，原稿和已关联的字幕层均会保留。")
            if movie:
                self.render(target, kind == "prores")
                return
            if kind == "ass":
                data = ass_text(self.model, self.cues).encode("utf-8-sig")
            else:
                data = interchange.render([(c.start, c.end, c.text) for c in self.cues])
            with target.open("xb") as output:
                output.write(data)
        except (ValueError, OSError) as exc:
            self.note.setText(str(exc)[:154])
            return
        self.remember()
        self.reply = {"saved": str(target)}
        self.accept()

    def render(self, target, prores):
        self.running = True
        self.cancel.clear()
        self.bar.setValue(0)
        self.bar.show()
        self.exit.setText("取消渲染")
        for w in (
            self.controls,
            self.output,
            self.reset,
            self.apply,
            self.save_button,
            self.select_file,
        ):
            w.setEnabled(False)
        self.note.setText("正在生成透明字幕层…")
        frame, style, cues = self.frame, self.model.style, self.cues

        def worker():
            try:
                count = render_movie(
                    target,
                    frame,
                    style,
                    cues,
                    prores=prores,
                    progress=self.progress.emit,
                    stopped=self.cancel.is_set,
                )
                value = (str(target), count, "")
            except InterruptedError:
                value = ("", 0, "已取消渲染，未更改原稿。")
            except Exception as exc:  # noqa: BLE001 - keep the dialog open if a codec fails
                msg = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "检查输出目录和磁盘空间，或切换 MOV 格式。"
                )
                value = ("", 0, "透明字幕生成失败 · " + msg[:110])
            self.rendered.emit(value)

        Thread(target=worker, daemon=True).start()

    def progress_update(self, value):
        self.bar.setValue(value)
        self.note.setText(f"正在生成透明字幕层   {value}%")

    def done_render(self, result):
        self.running = False
        self.bar.hide()
        self.exit.setText("取消")
        for w in (
            self.controls,
            self.output,
            self.reset,
            self.apply,
            self.save_button,
            self.select_file,
        ):
            w.setEnabled(True)
        path, count, error = result
        if error:
            self.note.setText(error)
            return
        if self.cancel.is_set():
            self.note.setText("已取消导入。生成的文件保留在输出目录。")
            return
        self.remember()
        self.reply = {"saved": path}
        if self.in_pr:
            self.reply["overlay"] = {
                "path": path,
                "frames": count,
                "changed": self.increased,
                "source": str(self.source),
            }
        self.accept()

    def reject(self):
        if self.running:
            self.cancel.set()
            self.note.setText("正在取消…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.running:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)
