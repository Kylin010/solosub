"""Local alignment of SRT/TXT files, independent of the transcription queue."""

from __future__ import annotations

from concurrent.futures import CancelledError
from pathlib import Path

import av
from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
)

from .. import retime
from . import launch, studio
from .handoff import ExportDialog, Sheet
from .preview import PreviewWindow
from .studio_widgets import Combo, trim

DRAFT_TYPES = (".srt", ".txt")


class Worker(QThread):
    stage = Signal(int, str)

    def __init__(self, owner):
        super().__init__(owner)
        self.media, self.script = owner.media, owner.script
        self.track = owner.tracks.currentIndex() + 1
        self.folder = owner.folder
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = retime.run(
                self.media,
                self.script,
                track=self.track,
                destination=self.folder,
                report=self.stage.emit,
                stopped=self.isInterruptionRequested,
            )
        except CancelledError:
            self.error = "已取消对轴，原稿不变。"
        except Exception as exc:  # noqa: BLE001 - do not escape the worker thread
            self.error = launch.error_message(exc)


class RetimeDialog(Sheet):
    aligned = Signal(object, object)

    def __init__(self, parent, *, media=None, track=0, script=None):
        super().__init__(parent, "仅对轴")
        self.setAcceptDrops(True)
        self.resize(584, 390)
        self.setMinimumWidth(530)
        self.media = self.script = self.folder = self.output = self.job = None
        self.closing = False
        self.line(
            "拖入原声和稿件，在本机重新匹配时间。保留原文和分行，不调用云端 API。"
        )
        self.media_name, self.pick_media = self._card(
            1, "视频或音频", "可使用当前素材", self.choose_media
        )
        self.tracks = Combo()
        self.tracks.setAccessibleName("用于对轴的音轨")
        self.tracks.hide()
        self.box.addWidget(self.tracks)
        self.script_name, self.pick_script = self._card(
            2,
            "字幕或文稿",
            "SRT 忽略旧时间，TXT 每个非空行生成一条",
            self.choose_script,
        )
        row = self.row()
        self.where = trim(QLabel("保存到稿件所在目录"))
        self.where.setTextFormat(Qt.PlainText)
        row.addWidget(self.where, 1)
        self.change_folder = self.action(row, "更改目录", self.choose_folder)
        self.bar = QProgressBar()
        self.bar.setStyleSheet("""
            QProgressBar {border:none;border-radius:3px;background:#e0e8f6}
            QProgressBar::chunk {background:#2262df;border-radius:3px}
        """)
        self.bar.setFixedHeight(6)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.box.addWidget(self.bar)
        self.note = self.line("对轴后另存一份 SRT，原文件不变。")
        self.note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.review = Combo()
        self.review.setAccessibleName("选择要预览的疑点")
        self.box.addWidget(self.review)
        self.box.addStretch()
        row = self.row()
        self.preview = self.action(row, "预览", self.show_preview)
        self.export = self.action(row, "导出副本", self.export_copy)
        self.open = self.action(row, "打开目录", self.open_folder)
        row.addStretch()
        self.stop = self.action(row, "取消对轴", self.stop_work)
        self.go = self.action(row, "开始对轴", self.start, True)
        self.tracks.currentIndexChanged.connect(self.reset)
        self.refresh()
        if media:
            self.use_media(Path(media), track)
        if script:
            self.use_script(Path(script))

    def _card(self, n, title, hint, pick):
        card = QFrame()
        card.setObjectName("file")
        card.setStyleSheet("""
            QFrame#file {background:white;border:1px solid #d9e1ef;border-radius:12px}
            QLabel#step {background:#eaf1ff;color:#204fb2;font-weight:700;border-radius:13px}
            QLabel#kind {font-weight:600;color:#14233c}
            QLabel#fileName {font-size:13px;color:#3c577c}
        """)
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)
        num = QLabel(str(n))
        num.setObjectName("step")
        num.setFixedSize(26, 26)
        num.setAlignment(Qt.AlignCenter)
        row.addWidget(num)
        col = QVBoxLayout()
        col.setSpacing(3)
        kind = QLabel(title)
        kind.setObjectName("kind")
        col.addWidget(kind)
        name = trim(QLabel(hint))
        name.setObjectName("fileName")
        name.setTextFormat(Qt.PlainText)
        col.addWidget(name)
        row.addLayout(col, 1)
        btn = self.action(row, "选择文件", pick)
        self.box.addWidget(card)
        return name, btn

    def set_note(self, text):
        self.note.setText(text)
        self.note.setToolTip(text)

    def refresh(self):
        busy = bool(self.job)
        for w in (self.pick_media, self.pick_script, self.tracks, self.change_folder):
            w.setEnabled(not busy)
        self.stop.setVisible(busy)
        self.stop.setEnabled(busy)
        self.go.setVisible(not busy)
        self.go.setEnabled(
            bool(
                self.media
                and self.script
                and self.tracks.currentIndex() >= 0
                and not busy
            )
        )
        self.go.setText("再次对轴" if self.output else "开始对轴")
        for btn in (self.preview, self.export, self.open):
            btn.setVisible(bool(self.output and not busy))
        self.bar.setVisible(bool(busy or self.output))
        self.review.setVisible(bool(self.output and not busy and self.review.count()))
        folder = self.folder or (self.script.parent if self.script else None)
        label = str(folder) if folder else "稿件所在目录"
        self.where.setText(
            "保存到 "
            + self.where.fontMetrics().elidedText(
                label, Qt.ElideMiddle, max(195, self.width() - 235)
            )
        )
        self.where.setToolTip(label)

    def reset(self):
        self.output = None
        self.review.clear()
        self.set_note("对轴后另存一份 SRT，原文件不变。")
        self.refresh()

    def choose_media(self):
        f, _ = QFileDialog.getOpenFileName(
            self,
            "选择视频或音频",
            "",
            "视频和音频 ("
            + studio.FORMATS
            + " *.mka *.mts *.m2ts *.wmv *.flv *.aiff *.wma *.caf);;所有文件 (*)",
        )
        if f:
            self.use_media(Path(f))

    def use_media(self, path, track=0):
        try:
            tracks, _, _ = studio.media_info(path)
        except (ValueError, OSError, RuntimeError, av.error.FFmpegError):
            self.media = None
            self.media_name.setText("未选择有效素材")
            self.tracks.hide()
            self.reset()
            self.set_note("无法读取音轨，请检查所选文件。")
            return
        self.media = path
        self.media_name.setText(path.name)
        self.media_name.setToolTip(str(path))
        self.pick_media.setText("更换文件")
        self.tracks.blockSignals(True)
        self.tracks.clear()
        self.tracks.addItems(tracks)
        self.tracks.setCurrentIndex(track if 0 <= track < len(tracks) else 0)
        self.tracks.setVisible(len(tracks) > 1)
        self.tracks.blockSignals(False)
        self.reset()

    def choose_script(self):
        f, _ = QFileDialog.getOpenFileName(
            self, "选择已完成的字幕或文稿", "", "字幕或文稿 (*.srt *.txt)"
        )
        if f:
            self.use_script(Path(f))

    def use_script(self, path):
        self.script = path
        self.script_name.setText(path.name)
        self.script_name.setToolTip(str(path))
        self.pick_script.setText("更换文件")
        self.reset()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "保存对轴结果",
            self.where.toolTip() if self.script or self.folder else "",
        )
        if folder:
            self.folder = Path(folder)
            self.reset()

    def dragEnterEvent(self, event):
        if not self.job and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.job:
            return
        files = [
            Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()
        ]
        scripts = [p for p in files if p.suffix.lower() in DRAFT_TYPES]
        sounds = [p for p in files if p not in scripts]
        if max(len(scripts), len(sounds)) > 1:
            self.set_note("每次请选择一个素材和一份稿件。")
            return
        if scripts:
            self.use_script(scripts[0])
        if sounds:
            self.use_media(sounds[0])
        event.acceptProposedAction()

    def progress(self, value, text):
        self.bar.setValue(value)
        self.set_note(text + "…")

    def start(self):
        if self.job or not self.media or not self.script:
            return
        self.review.clear()
        self.output = None
        self.job = Worker(self)
        self.job.stage.connect(self.progress)
        self.job.finished.connect(self.finish)
        self.progress(1, "正在检查本地模型和稿件")
        self.refresh()
        self.job.start()

    def stop_work(self):
        if self.job:
            self.job.requestInterruption()
            self.stop.setEnabled(False)
            self.set_note("正在停止对轴…")

    def reject(self):
        if self.job:
            self.closing = True
            self.stop_work()
        else:
            super().reject()

    def finish(self):
        job, self.job = self.job, None
        job.deleteLater()
        if job.result:
            self.output = Path(job.result["path"])
            self.bar.setValue(100)
            issues = job.result.get("issues", [])
            for item in issues:
                self.review.addItem(
                    f"{studio.duration(item['start'])}  ·  第 {item['cue']} 条  ·  {item['reason']}",
                    item["start"],
                )
            label = f"完成 {job.result['count']} 条"
            if issues:
                label += f"  ·  建议复听 {len(issues)} 处"
            elif job.result.get("sampled") == 0:
                label += "  ·  仅校验时间和格式"
            self.set_note(f"{label}  ·  {self.output.name}")
            self.aligned.emit(self.media, job.result)
        else:
            self.set_note(job.error)
        self.refresh()
        if self.closing:
            super().reject()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output.parent)))

    def export_copy(self):
        dialog = ExportDialog(self, self.output, gap_ms=0)
        dialog.exec()
        dialog.deleteLater()

    def show_preview(self):
        clip = studio.Clip(
            self.media,
            [],
            "",
            "",
            "",
            "",
            self.tracks.currentIndex(),
            result=self.output,
        )
        try:
            dialog = PreviewWindow(self, clip, self.output)
            if self.review.count():
                dialog.player.seek(max(0, self.review.currentData() - 1.2))
            dialog.exec()
        except (ValueError, OSError) as exc:
            self.set_note(launch.error_message(exc))
