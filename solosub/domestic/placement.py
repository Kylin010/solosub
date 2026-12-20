"""Preview and save placement without restarting a transcription."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from .. import sidecar
from ..captions import parse_srt
from .intake import atomic_text


class Placement(QWidget):
    changed = Signal(int, int)

    def __init__(self, xy=sidecar.DEFAULT_POSITION):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        presets = QHBoxLayout()
        for title, vertical in (("上方", 4), ("居中", 50), ("下方", 96)):
            btn = QPushButton(title)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _, y=vertical: self.move_to(50, y))
            presets.addWidget(btn)
        grid.addLayout(presets, 0, 0, 1, 3)
        self.sliders = []
        for i, title in enumerate(("横向", "纵向"), 1):
            control = QSlider(Qt.Orientation.Horizontal)
            control.setAccessibleName("字幕" + title + "位置")
            control.setRange(0, 100)
            control.setMinimumWidth(140)
            value = QLabel()
            value.setMinimumWidth(44)
            value.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.sliders.append(control)
            grid.addWidget(QLabel(title), i, 0)
            grid.addWidget(control, i, 1)
            grid.addWidget(value, i, 2)
            control.valueChanged.connect(lambda v, out=value: out.setText(f"{v}%"))
            control.setValue(xy[i - 1])
            value.setText(f"{control.value()}%")
        for slider in self.sliders:
            slider.valueChanged.connect(lambda _: self.changed.emit(*self.value()))

    def value(self):
        return tuple(s.value() for s in self.sliders)

    def move_to(self, x, y):
        for slider, value in zip(self.sliders, (x, y)):
            slider.setValue(value)


def current_position(path):
    try:
        with path.with_suffix(".ass").open(encoding="utf-8-sig") as f:
            return sidecar.read_position(f.read(512))
    except (OSError, ValueError):
        return sidecar.DEFAULT_POSITION


def save_position(clip, path, xy):
    """Only update SoloSub's own output. Never touch a hand-edited ASS."""
    path = Path(path)
    root = path.parent.resolve()
    seq = parse_srt(path.read_text(encoding="utf-8-sig"))
    if not seq or path.resolve().parent != root:
        raise ValueError("成稿位置无效。")
    ass = path.with_suffix(".ass")
    if ass.is_symlink() or ass.resolve().parent != root:
        raise ValueError("ASS 位置无效。")
    if ass.exists():
        original = ass.read_text(encoding="utf-8-sig")
        if original != sidecar.render(seq, *sidecar.read_position(original)):
            raise ValueError("ASS 已在外部修改，保留原文件。可在复听页导出新副本。")
    page = root / "打开字幕复听.html"
    page_text = None
    if page.is_file() and not page.is_symlink():
        text = page.read_text(encoding="utf-8-sig")
        before, marker, tail = text.partition("id=data>")
        encoded, end, after = tail.partition("</script>")
        if marker and end and "captionPosition" in encoded:
            record = json.loads(encoded)
            if unquote(record["tracks"]["a"]["srt"]) == path.name:
                record["captionPosition"] = list(xy)
                record["positionRevision"] = int(record.get("positionRevision", 0)) + 1
                packed = json.dumps(
                    record, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                )
                page_text = (
                    before + marker + packed.replace("<", "\\u003c") + end + after
                )
    atomic_text(ass, sidecar.render(seq, *xy), "utf-8-sig")
    clip.stats["caption_position"] = list(xy)
    if page_text:
        atomic_text(page, page_text)
    return "已保存到 ASS 和复听页" if page_text else "已保存到 ASS"
