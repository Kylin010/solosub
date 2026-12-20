"""Measure and render local type for Premiere without touching the original captions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QTextLayout,
    QTextOption,
)

from . import sidecar

TICKS = 254016000000


@dataclass(frozen=True)
class Frame:
    width: int = 1920
    height: int = 1080
    fps: Fraction = Fraction(30)

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            return cls()
        w, h, ticks = (int(data.get(k, 0)) for k in ("width", "height", "ticks"))
        if not (
            64 <= w <= 8192 and 64 <= h <= 8192 and w * h <= 36_000_000 and ticks > 0
        ):
            raise ValueError("无法确认序列尺寸，请重新激活序列。")
        fps = Fraction(TICKS, ticks).limit_denominator(10000)
        if not 1 <= fps <= 240:
            raise ValueError("无法确认序列帧率。")
        return cls(w, h, fps)


@dataclass(frozen=True)
class Lettering:
    family: str = "Microsoft YaHei UI"
    size: int = 63
    bold: bool = True
    outline: int = 3
    width: int = 88
    ink: str = "#ffffff"
    edge: str = "#111827"
    x: int = 50
    y: int = 4

    def font(self):
        face = QFont(self.family)
        face.setPixelSize(self.size)
        face.setBold(self.bold)
        face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return face


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    lines: tuple[str, ...]
    original: int
    clipped: bool

    @property
    def more(self):
        return len(self.lines) > self.original

    @property
    def text(self):
        return "\n".join(self.lines)


def _wrap(text, font, limit):
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout = QTextLayout(text, font)
    layout.setTextOption(options)
    # QTextLine offsets count UTF-16 code units, not Python code points.
    encoded = text.encode("utf-16-le")
    result = []
    layout.beginLayout()
    try:
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(limit)
            a = line.textStart()
            b = a + line.textLength()
            piece = encoded[2 * a : 2 * b].decode("utf-16-le")
            if piece.strip():
                result.append(piece.strip())
    finally:
        layout.endLayout()
    return result or [text]


class Layout:
    def __init__(self, frame, style):
        self.frame = frame
        self.style = style
        self.font = style.font()
        self.metrics = QFontMetricsF(self.font)
        self.leading = self.metrics.height() + max(2, round(style.size * 0.055))
        self.border = style.outline + 2
        self.limit = max(1, frame.width * style.width / 100 - 2 * self.border)

    def measure(self, start, end, text):
        lines = text.split("\n")
        wrapped = []
        for line in lines:
            width = self.metrics.horizontalAdvance(line)
            if width <= self.limit:
                wrapped.append(line)
            else:
                pieces = _wrap(line, self.font, self.limit)
                if len(pieces) > 1:
                    # Keep each hand-written line independent. Avoid leaving a lone
                    # particle on the last line if the same row count can balance.
                    desired = width / len(pieces)
                    for delta in (0.75, 1.5, 2.5):
                        size = desired + self.style.size * delta
                        if size >= self.limit:
                            break
                        balanced = _wrap(line, self.font, size)
                        if len(balanced) == len(pieces):
                            pieces = balanced
                            break
                wrapped.extend(pieces)
        clipped = len(
            wrapped
        ) * self.leading + 2 * self.border > self.frame.height or any(
            self.metrics.horizontalAdvance(s) > self.limit + 0.5 for s in wrapped
        )
        return Cue(start, end, tuple(wrapped), len(lines), clipped)

    def measure_all(self, rows):
        return [self.measure(*item) for item in rows]

    def position(self, cue):
        w = max(self.metrics.horizontalAdvance(line) for line in cue.lines)
        h = self.leading * len(cue.lines)
        span_x = max(0, self.frame.width - w - self.border * 2)
        span_y = max(0, self.frame.height - h - self.border * 2)
        return (
            self.border + span_x * self.style.x / 100 + w / 2,
            self.border + span_y * self.style.y / 100,
        )

    def paint(self, painter, cue):
        if not cue:
            return
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        center, top = self.position(cue)
        glyphs = QPainterPath()
        glyphs.setFillRule(Qt.FillRule.WindingFill)
        for i, text in enumerate(cue.lines):
            x = center - self.metrics.horizontalAdvance(text) / 2
            y = top + self.metrics.ascent() + self.leading * i
            glyphs.addText(QPointF(x, y), self.font, text)
        if self.style.outline:
            pen = QPen(
                QColor(self.style.edge),
                self.style.outline * 2,
                Qt.SolidLine,
                Qt.RoundCap,
                Qt.RoundJoin,
            )
            painter.strokePath(glyphs, pen)
        painter.fillPath(glyphs, QColor(self.style.ink))
        painter.restore()

    def render(self, cue):
        image = QImage(self.frame.width, self.frame.height, QImage.Format_RGBA8888)
        if image.isNull():
            raise ValueError("无法为当前序列分配绘制空间。")
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            self.paint(painter, cue)
        finally:
            painter.end()
        return image


def fit_size(frame, style, rows):
    """Find the largest smaller size that preserves every source line, including manual breaks."""
    low, high = 6, style.size
    best = None
    while low <= high:
        size = (low + high) // 2
        layout = Layout(frame, replace(style, size=size))
        if all(
            layout.leading * (text.count("\n") + 1) + 2 * layout.border <= frame.height
            and all(
                layout.metrics.horizontalAdvance(part) <= layout.limit
                for part in text.split("\n")
            )
            for _, _, text in rows
        ):
            best, low = size, size + 1
        else:
            high = size - 1
    return best


def ass_text(layout, cues):
    style, frame = layout.style, layout.frame
    if any(c in style.family for c in ",\r\n"):
        raise ValueError("此字体名称不能写入 ASS，请更换字体。")

    def color(value):
        c = QColor(value)
        return f"&H00{c.blue():02X}{c.green():02X}{c.red():02X}"

    lines = []
    for line in sidecar.HEADER.splitlines():
        if line.startswith("PlayResX:"):
            line = f"PlayResX: {frame.width}"
        elif line.startswith("PlayResY:"):
            line = f"PlayResY: {frame.height}"
        elif line.startswith("Style: "):
            line = (
                f"Style: Commentary,{style.family},{style.size},{color(style.ink)},{color(style.ink)},"
                f"{color(style.edge)},&H00000000,{-int(style.bold)},0,0,0,100,100,0,0,1,"
                f"{style.outline},0,8,0,0,0,1"
            )
        lines.append(line)
    last = 0
    for cue in cues:
        x, y = layout.position(cue)
        a = max(last, (round(cue.start * 1000) + 5) // 10)
        last = max(a + 1, (round(cue.end * 1000) + 5) // 10)
        text = cue.text.replace("{", "｛").replace("}", "｝")
        for token in ("n", "N", "h"):
            text = text.replace("\\" + token, "＼" + token)
        text = text.replace("\n", r"\N")
        pos = rf"{{\an8\pos({round(x)},{round(y)})}}"
        lines.append(
            f"Dialogue: 0,{sidecar.stamp(a)},{sidecar.stamp(last)},Commentary,,0,0,0,,{pos}{text}"
        )
    return "\n".join(lines) + "\n"


def runs(cues, rate):
    """Frame spans with clear gaps and no duplicated boundary frames."""
    edge = 0
    for cue in cues:
        start = max(edge, round(cue.start * rate))
        end = max(start + 1, round(cue.end * rate))
        if start > edge:
            yield edge, start, None
        yield start, end, cue
        edge = end


def render_movie(
    target, frame, style, cues, *, prores=False, progress=None, stopped=None
):
    """Encode only the subtitle plane. Never decode or re-encode source media."""
    import av
    import numpy as np

    if not cues or any(c.clipped for c in cues):
        raise ValueError("字幕超出画面，请先缩小字号。")
    if prores and (frame.width % 2 or frame.height % 2):
        raise ValueError("此序列尺寸请使用轻量 MOV。")
    layout = Layout(frame, style)
    clock = 1 / frame.fps
    layers = list(runs(cues, frame.fps))
    total = layers[-1][1]
    previous = -1

    def check(now):
        nonlocal previous
        if stopped and stopped():
            raise InterruptedError("已取消，原字幕没有改动。")
        pct = int(100 * now / total)
        if pct != previous and progress:
            progress(pct)
            previous = pct

    # Exclusive creation prevents an older linked clip from being overwritten.
    with Path(target).open("xb") as dest:
        try:
            with av.open(dest, mode="w", format="mov") as out:
                stream = out.add_stream(
                    "prores_ks" if prores else "qtrle", rate=frame.fps
                )
                stream.width, stream.height = frame.width, frame.height
                stream.pix_fmt = "yuva444p10le" if prores else "argb"
                stream.thread_count = 1
                stream.codec_context.time_base = clock
                if prores:
                    stream.options = {"profile": "4", "alpha_bits": "16"}
                else:
                    stream.codec_context.gop_size = 2
                depth = 1 if prores else 2
                for index, (start, stop, cue) in enumerate(layers):
                    check(start)
                    image = layout.render(cue)
                    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                        frame.height, frame.width, 4
                    )
                    view = av.VideoFrame.from_ndarray(pixels, format="rgba").reformat(
                        format=stream.pix_fmt
                    )
                    # Each run begins with an independent keyframe. Qt Animation's
                    # no-change sample can repeat without redrawing every frame.
                    samples = []
                    for j in range(depth):
                        view.pts = index * depth + j
                        packets = stream.encode(view)
                        if len(packets) != 1 or (j == 0 and not packets[0].is_keyframe):
                            raise ValueError("编码器未能生成独立的透明帧。")
                        samples.append((bytes(packets[0]), packets[0].is_keyframe))
                    for number in range(start, stop):
                        if number % 32 == 0:
                            check(number)
                        b, key = samples[0 if number == start else -1]
                        p = av.Packet(b)
                        p.stream = stream
                        p.dts = p.pts = number
                        p.duration = 1
                        p.time_base = clock
                        p.is_keyframe = key
                        out.mux(p)
                if stream.encode():
                    raise ValueError("透明视频时间轴校验失败。")
            check(total)
        except BaseException:
            dest.close()
            Path(target).unlink(missing_ok=True)
            raise
    return total
