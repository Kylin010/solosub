"""Per-clip manuscript and editor handoff dialogs. Neither action submits a cloud job."""

import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import interchange
from . import manuscript
from .studio_widgets import Combo, GapControl


class Sheet(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle("solosub · " + title)
        self.setMinimumWidth(510)
        self.setStyleSheet("""
        QDialog { background:#f8fafc; color:#17283c }
        QLabel { color:#44586d; background:transparent; font-size:14px }
        QLabel#heading { font-size:20px; font-weight:700; color:#162637 }
        QPlainTextEdit,QComboBox { background:white; color:#17283c; border:1px solid #cdd9e3; border-radius:8px; padding:9px; font-size:14px; selection-background-color:#286aff;selection-color:white }
        QComboBox QAbstractItemView {background:white; color:#17283c;selection-background-color:#dfeaff;selection-color:#142d50}
        QComboBox {padding-right:32px}
        QComboBox::drop-down {border:none; width:28px}
        QComboBox::down-arrow {image:none}
        QPushButton { background:white; color:#1a4ea0; font-size:14px; padding:8px 14px; border:1px solid #d4e0ee; border-radius:8px }
        QPushButton:hover { background:#ebf3ff }
        QPushButton#primary { background:#235fea; color:white; font-weight:600; border-color:#235fea }
        QPushButton#primary:hover { background:#154ecb }
        QPushButton:disabled,QPushButton#primary:disabled {color:#8c9aab; background:#e5ebf3; border-color:#dae5ea}
        """)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(23, 20, 23, 19)
        self.box.setSpacing(12)
        heading = self.line(title)
        heading.setObjectName("heading")

    def line(self, text):
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setWordWrap(True)
        self.box.addWidget(label)
        return label

    def row(self):
        layout = QHBoxLayout()
        layout.setSpacing(9)
        self.box.addLayout(layout)
        return layout

    def action(self, layout, text, fn, primary=False):
        btn = QPushButton(text)
        btn.setAutoDefault(False)
        if primary:
            btn.setObjectName("primary")
        btn.clicked.connect(fn)
        layout.addWidget(btn)
        return btn


class ManuscriptDialog(Sheet):
    def __init__(self, parent, clip):
        super().__init__(parent, "参考全文稿")
        self.resize(690, 525)
        self.line("用于当前素材  ·  " + clip.path.name)
        self.line(
            "可直接粘贴录制前的稿件。只将匹配到的片段交给文字主审，改口和临场发挥按录音处理。"
        )
        self.entry = QPlainTextEdit()
        self.entry.setAccessibleName("参考全文稿")
        self.entry.setPlaceholderText(
            "从第一段开始粘贴。无需写时间码，稿件可与实际口播有出入。"
        )
        self.entry.setPlainText(clip.manuscript)
        self.box.addWidget(self.entry, 1)
        self.count = self.line("")
        self.entry.textChanged.connect(self.update_count)
        self.update_count()
        row = self.row()
        self.action(row, "导入文件", self.pick)
        self.action(row, "清空", self.entry.clear)
        row.addStretch()
        self.action(row, "取消", self.reject)
        self.action(row, "应用到本片", self.apply, True)

    def update_count(self):
        self.count.setText(
            f"{len(self.entry.toPlainText().strip()):,} 字   ·   TXT / MD / DOCX   ·   点击生成后才会提交"
        )

    def pick(self):
        f, _ = QFileDialog.getOpenFileName(
            self, "选择全文稿", "", "文字稿 (*.txt *.md *.docx)"
        )
        if f:
            try:
                self.entry.setPlainText(manuscript.read_document(f))
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法导入", str(exc))

    def apply(self):
        try:
            self.value = manuscript.clean(self.entry.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "请检查全文稿", str(exc))
            return
        self.accept()


def review_tracks(source, page, *, formatting=None):
    """Only expose local SRTs from this job, including its two initial readings."""
    folder = source.parent
    if not page or not page.is_file() or page.resolve().parent != folder:
        return []
    try:
        if page.stat().st_size > 64 * 1024 * 1024:
            return []
        data = json.loads(
            page.read_text("utf-8-sig").split("id=data>", 1)[1].split("</script>", 1)[0]
        )
        tracks = data["tracks"]
        single = data.get("singleTrack") or next(
            (key for key, item in tracks.items() if item.get("name") == "同稿 · 单行"),
            None,
        )
        result, styles = [], {}
        lines = (data.get("captionLengths") or {}).get("solo") or [2]
        for key, item in tracks.items():
            relative = Path(unquote(item["srt"]))
            if (
                relative.is_absolute()
                or relative.drive
                or relative.root
                or ".." in relative.parts
                or relative.suffix.lower() != ".srt"
                or ":" in str(relative)
            ):
                continue
            if len(relative.parts) != 1 and not (
                len(relative.parts) == 3
                and relative.parts[0].startswith("进度-")
                and relative.parts[1] == "听稿"
            ):
                continue
            path = folder / relative
            if path.resolve() != path or not path.is_file():
                continue
            label = str(item["name"])
            if single and key in ("a", single):
                label = tracks["a"]["name"] + (
                    " · 单行" if key == single else " · 双行"
                )
            rows = item.get("cues")
            if not isinstance(rows, list) or not all(
                isinstance(row, list)
                and len(row) == 3
                and type(row[0]) in (int, float)
                and type(row[1]) in (int, float)
                and isinstance(row[2], str)
                for row in rows
            ):
                rows = None
            result.append((path, label, rows, key == single))
            styles[str(path)] = {"original_gap_ms": interchange.checked_gap(data.get("bridgeMs", 200))}
            if key != single and lines[0] == 2 and isinstance(item.get("sentenceBreaks"), dict):
                styles[str(path)]["sentence_breaks"] = item["sentenceBreaks"]
                styles[str(path)]["double_stops"] = data.get("doubleStops") is True
        if not any(path == source for path, *_ in result):
            # A locally regenerated layout may keep the first exported SRT
            # untouched while the review page points to its revised copies.
            base = data.get("originalSubtitle", {})
            if (base.get("name") != source.name or source.suffix.lower() != ".srt"
                    or source.stat().st_size > 32 * 1024 * 1024
                    or hashlib.sha256(source.read_bytes()).hexdigest() != base.get("sha256")):
                return []
        if formatting is not None:
            formatting.update(styles)
        return sorted(result, key=lambda entry: not entry[3])
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
        return []


class ExportDialog(Sheet):
    def __init__(
        self,
        parent,
        source=None,
        title="",
        position=(50, 4),
        *,
        page=None,
        selected=None,
        gap_ms=None,
    ):
        super().__init__(parent, "导出字幕")
        self.resize(610, 415)
        self.originals = {}
        self.formatting = {}
        self.title = title
        self.position = position
        self.line("选择要导出的一轨。只延长前一句，下一句按原时间出现。")
        self.line("导出轨道")
        row = self.row()
        self.tracks = Combo()
        self.tracks.setAccessibleName("来源字幕")
        self.tracks.setMinimumWidth(200)
        self.tracks.setMinimumContentsLength(12)
        self.tracks.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        row.addWidget(self.tracks, 1)
        self.action(row, "选择 SRT", self.pick)
        self.action(row, "字体与换行", self.lettering)
        self.format = Combo()
        self.format.setAccessibleName("剪辑软件与格式")
        for key, (name, _, _) in interchange.PROFILES.items():
            self.format.addItem(name, key)
        self.box.addWidget(self.format)
        options = self.row()
        self.gap = GapControl(interchange.DEFAULT_GAP_MS if gap_ms is None else gap_ms)
        options.addWidget(self.gap)
        options.addStretch()
        self.stops = QCheckBox("双行保留句间句号")
        self.stops.setToolTip("仅双行稿生效。默认用全角空格，行尾不加句号。")
        options.addWidget(self.stops)
        self.note = self.line("")
        self.info = self.line("")
        self.box.addStretch()
        row = self.row()
        self.open = self.action(row, "打开导出目录", self.open_folder)
        self.open.setEnabled(False)
        row.addStretch()
        self.action(row, "关闭", self.accept)
        self.save = self.action(row, "导出副本", self.save_as, True)
        self.tracks.currentIndexChanged.connect(self.refresh)
        self.format.currentIndexChanged.connect(self.refresh)
        self.gap.changed.connect(self.refresh)
        if source:
            source = Path(source).resolve()
            items = review_tracks(source, Path(page) if page else None, formatting=self.formatting)
            self.stops.setChecked(any(s.get("double_stops") for s in self.formatting.values()))
            if gap_ms is None and self.formatting:
                self.gap.setValue(next(iter(self.formatting.values()))["original_gap_ms"])
            if items:
                for path, label, original, _ in items:
                    self.originals[str(path)] = original
                    self.add_track(path, label)
            else:
                base = source.with_name(source.stem.removesuffix(" · 单行") + ".srt")
                single = base.with_name(base.stem + " · 单行.srt")
                if single.is_file():
                    self.add_track(single)
                if base.is_file():
                    self.add_track(base)
                self.add_track(source)
            preferred = (
                self.tracks.findData(str(Path(selected).resolve())) if selected else -1
            )
            self.tracks.setCurrentIndex(max(0, preferred))
        self.refresh()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last.parent)))

    def lettering(self):
        from .lettering_dialog import LetteringDialog

        src = self.tracks.currentData()
        try:
            editor = LetteringDialog(
                self,
                source=src,
                dest=Path(src).parent if src else Path.home(),
                xy=self.position,
            )
        except (OSError, ValueError) as exc:
            self.info.setText(str(exc))
            return
        if editor.exec() and editor.reply.get("saved"):
            self.last = Path(editor.reply["saved"])
            self.open.setEnabled(True)
            self.info.setText("已另存 " + self.last.name)

    def add_track(self, p, label=None):
        if self.tracks.findData(str(p)) < 0:
            self.tracks.addItem(label or p.name, str(p))

    def pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "打开已有字幕", "", "SRT 字幕 (*.srt)")
        if f:
            self.title = ""
            self.position = (50, 4)
            self.tracks.clear()
            self.originals.clear()
            self.formatting.clear()
            self.add_track(Path(f))

    def refresh(self):
        kind = self.format.currentData()
        self.note.setText(
            {
                "srt": "UTF-8 带 BOM · 放到素材起点，样式和位置在剪辑软件里设置。",
                "utf8": "UTF-8 无 BOM · 用于首行乱码或无法识别序号的导入器。",
                "ass": "保留 solosub 的位置和样式。剪辑软件不接受 ASS 时可改用 SRT。",
                "vtt": "保留分行与毫秒时间码，可用于支持 WebVTT 的网页播放器。",
                "txt": "去掉时间码，按字幕顺序输出文字，适合修改稿件。",
            }[kind]
        )
        src = self.tracks.currentData()
        self.stops.setVisible(any("sentence_breaks" in s for s in self.formatting.values()))
        self.stops.setEnabled("sentence_breaks" in self.formatting.get(src, {}))
        self.save.setEnabled(False)
        if not src:
            self.info.setText("请先选择一份 SRT。")
            return
        try:
            seq = interchange.export_rows(
                src, gap_ms=self.gap.value(), original=self.originals.get(src),
                **self.formatting.get(src, {})
            )
            self.info.setText(
                f"{len(seq)} 条字幕   ·   从 {seq[0][0]:.3f} 秒到 {seq[-1][1]:.3f} 秒"
            )
            self.tracks.setToolTip(src)
            self.save.setEnabled(True)
        except (ValueError, OSError) as exc:
            self.info.setText(str(exc))

    def save_as(self):
        src = Path(self.tracks.currentData())
        key = self.format.currentData()
        ext = interchange.PROFILES[key][1]
        code = (
            self.tracks.currentText()
            if str(src) in self.originals
            else ("单行" if "单行" in src.stem else "双行")
        )
        tag = (self.title + " · " + code if self.title else src.stem) + " · 导出"
        f, _ = QFileDialog.getSaveFileName(
            self,
            "另存字幕",
            str(src.with_name(tag + "." + ext)),
            f"{ext.upper()} (*.{ext})",
        )
        if not f:
            return
        target = Path(f)
        if not target.suffix:
            target = target.with_suffix("." + ext)
        if any(
            target.resolve() in (p.resolve(), p.with_suffix(".ass").resolve())
            for p in (Path(self.tracks.itemData(i)) for i in range(self.tracks.count()))
        ):
            self.info.setText("请选择新文件名，避免覆盖成稿。")
            return
        try:
            count = interchange.export(
                src,
                target,
                key,
                position=self.position,
                gap_ms=self.gap.value(),
                original=self.originals.get(str(src)),
                **{**self.formatting.get(str(src), {}), "double_stops": self.stops.isChecked()},
            )
        except (OSError, ValueError) as exc:
            self.info.setText("导出失败  ·  " + str(exc))
            return
        self.last = target
        self.open.setEnabled(True)
        self.info.setText(f"已导出 {count} 条   ·   {target.name}")
        self.info.setToolTip(str(target))
