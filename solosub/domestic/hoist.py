"""Native, resolution-independent progress display for SoloSub."""

from __future__ import annotations

import math
import time
from collections import Counter

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

C = QColor
R = QRectF
P = QPointF
A = Qt.AlignmentFlag
NO = Qt.PenStyle.NoPen
PHASES = (
    ("prepare", "智能备词", 0, 20),
    ("hear", "听写", 20, 60),
    ("align", "对齐", 60, 73),
    ("check", "复核", 73, 96),
    ("export", "导出", 96, 100),
)

PATHS = {
    "audio_on": '<path d="M3 9h4l5-4v14l-5-4H3zM16 9q3 3 0 6M19 6q6 6 0 12"/>',
    "audio_off": '<path d="M3 9h4l5-4v14l-5-4H3zM16 9l6 6m0-6-6 6"/>',
    "expand": '<path d="M3 9V4h5m8 0h5v5m0 6v5h-5M8 20H3v-5"/>',
    "bell": '<path d="M5 10a7 7 0 0 1 14 0c0 4 1 5 2 7H3c1-2 2-3 2-7M10 20q2 3 4 0M12 3V1"/>',
    "silent": '<path d="M3 3l18 18M5.4 6.7C5 7.8 5 9 5 10c0 4-1 5-2 7h14M10 20q2 3 4 0M9 3.7C13 1.5 19 4 19 10c0 1.4.1 2.3.4 3.5"/>',
    "mic": '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
    "pause": '<path d="M8 5v14M16 5v14" stroke-width="4"/>',
    "folder": '<path d="M3 7V5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v2M3 7v12c0 .6.4 1 1 1h15c.6 0 1-.4 1-1l2-9H6l-2 9"/>',
    "plus": '<path d="M5 12h14M12 5v14"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "chevron": '<path d="m6 9 6 6 6-6"/>',
    "file": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M10 9v6l5-3z"/>',
    "open": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 13h2M12 13h5M7 16h10M10 7l3 2-3 2z"/>',
    "settings": '<path d="M3 6h4m4 0h10M3 12h10m4 0h4M3 18h2m4 0h12"/><circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="7" cy="18" r="2"/>',
    "play": '<path d="M6 5.5C6 4.3 7 4 8 4.6l11 6.5c.8.5.8 1.3 0 1.8L8 19.4c-1 .6-2 .3-2-.9z" fill="currentColor" stroke="none"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="3"/>',
    "check": '<path d="m5 12 4 4L19 6"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    "chip": '<rect x="5" y="5" width="14" height="14" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
    "arrow": '<path d="M6 18 18 6M7 6h11v11"/>',
    "music": '<path d="M9 18V5l11-2v13M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="2.5"/><ellipse cx="17" cy="16" rx="3" ry="2.5"/>',
    "spark": '<path d="M11 4c0 5-3 8-8 8 5 0 8 3 8 8 0-5 3-8 8-8-5 0-8-3-8-8zM19 2v5m-2.5-2.5h5"/>',
    "copy": '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    "eye": '<path d="M2 12q10-16 20 0-10 16-20 0z"/><circle cx="12" cy="12" r="3"/>',
    "up": '<path d="M12 16V3m-5 5 5-5 5 5M4 15v4c0 1 .5 1.5 1.5 1.5h13C19.5 20.5 20 20 20 19v-4"/>',
}


def graphic(name, color="#476461", size=18):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="'
        + color
        + '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        + PATHS[name].replace("currentColor", color)
        + "</svg>"
    )
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    pix.setDevicePixelRatio(2)
    return pix


def icon(name, color="#476461", size=18):
    return QIcon(graphic(name, color, size))


def pen(color, width=1):
    return QPen(
        C(color),
        width,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )


def font(size, bold=False, latin=False):
    f = QFont("Segoe UI" if latin else "Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def text(p, box, txt, color, size=13, bold=False, align=A.AlignCenter, latin=False):
    f = font(size, bold, latin)
    p.setPen(C(color))
    p.setFont(f)
    txt = QFontMetrics(f).elidedText(
        txt, Qt.TextElideMode.ElideRight, max(1, int(box.width()))
    )
    p.drawText(box, align | A.AlignVCenter, txt)


def logo(size=40):
    # One shared mark for the window icon, installer, wizard and workspace.
    from .opus_layout import brand

    return brand(size)


def tooth_profile():
    points = []
    for i in range(14):
        for angle, r in [(0, 26), (0.15, 26), (0.24, 31), (0.60, 31), (0.70, 26)]:
            a = (i + angle) * math.tau / 14
            points.append(P(math.cos(a) * r, math.sin(a) * r))
    outer = QPainterPath()
    outer.addPolygon(QPolygonF(points))
    outer.closeSubpath()
    inner = QPainterPath()
    inner.addEllipse(P(0, 0), 19.5, 19.5)
    return outer.subtracted(inner)


class Hoist(QWidget):
    """Only an event can move the target. The timer interpolates and turns the active gear."""

    arrived = Signal()
    model_clicked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("hoist")
        self.hits = []
        self.feed = None
        self.setMouseTracking(True)
        self.setMinimumHeight(222)
        self.setMinimumWidth(420)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.gear = tooth_profile()
        self.symbols = [graphic("globe", "#8ff7e1", 24), graphic("chip", "#c8f3ff", 24)]
        self.ok = graphic("check", "#04224a", 13)
        self.shine = QTimer(self)
        self.shine.setInterval(45)
        self.shine.timeout.connect(self.sweep)
        self.custom_paint = None
        self.sweep_phase = 0.0
        self.angle = [0.0, 0.0]
        self.clock = QTimer(self)
        self.clock.setInterval(32)
        self.clock.timeout.connect(self.frame)
        self.last = time.monotonic()
        self.reset()

    def sizeHint(self):
        return QSize(610, 254)

    def reset(self, message="等待导入素材"):
        self.shine.stop()
        self.tracking = False
        self.active = Counter()
        self.setToolTip("")
        self.notified = False
        self.live = False
        self.target = 0.0
        self.value = 0.0
        self.index = -1
        self.message = message
        self.detail = ""
        self.lit = -1
        self.problem = False
        self.totals = {}
        self.done = {}
        self.clock.stop()
        self.update()

    def track_activity(self):
        self.tracking = True
        self.active.clear()
        self.lit = -1

    def model_activity(self, role, model, delta):
        # Qt delivers deltas on the GUI thread. A finishing window must not
        # clear another window that is still using the same model.
        self.tracking = True
        key = (role, model)
        self.active[key] += delta
        if self.active[key] <= 0:
            del self.active[key]
        lanes = {0 if k == "web" else 1 for k, _ in self.active}
        self.lit = 2 if len(lanes) > 1 else next(iter(lanes), -1)
        tip = "\n".join(self.activity_names())
        self.setToolTip(tip)
        self.setAccessibleDescription(tip)
        self.update()

    def activity_names(self):
        names = {
            "web": "联网核词",
            "seed": "主听",
            "omni": "对照",
            "clock": "字级时间",
            "analysis": "全文分析",
            "text": "文字裁决",
            "align": "本地对齐",
            "local": "本地听写",
        }
        groups = {}
        for role, label in names.items():
            for r, model in self.active:
                if r == role:
                    groups.setdefault(model, []).append(label)
        return [
            " / ".join(labels) + "  ·  " + model for model, labels in groups.items()
        ]

    def lit_for(self, side):
        return self.lit in (side, 2)

    def mouseMoveEvent(self,event):
        hot = any(rect.contains(event.position()) for rect,_ in self.hits)
        self.setCursor(Qt.PointingHandCursor if hot else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button() == Qt.LeftButton:
            for rect,model in self.hits:
                if rect.contains(event.position()):
                    self.model_clicked.emit(model)
                    return
        super().mouseReleaseEvent(event)

    def paint_models(self, p, area, *, compact=False):
        """Display exact IDs at usable sizes, with the full list in the tooltip."""
        lines = self.activity_names()
        if not lines or not self.live or area.height() < 12:
            return
        if self.feed:
            actual = {}
            for t in self.feed.snapshot():
                if t.active and not t.chat:
                    actual.setdefault(t.route_key, []).append(t)
            if actual:
                from ..live import clean
                tones = {"DeepSeek":"#ccbaff", "Doubao":"#8bd2ff", "Qwen":"#75ecd2"}
                height = min(25, area.height()/len(actual))
                y = area.center().y()-height*len(actual)/2
                p.save()
                for key,batch in actual.items():
                    t=batch[-1]
                    model=t.model_label+(f" ×{len(batch)}" if len(batch)>1 else "")
                    line = R(area.x(), y, area.width(), height)
                    self.hits.append((line, key))
                    hue=tones.get(t.vendor,"#cae1ff")
                    p.setFont(font(max(10,min(13,int(height)-3))))
                    fm=p.fontMetrics()
                    p.setPen(C(hue))
                    available=int(area.width()*.55)
                    name=fm.elidedText(model,Qt.ElideMiddle,available)
                    p.drawText(line.adjusted(4,0,0,0),A.AlignLeft|A.AlignVCenter,name)
                    body=clean(t.answer[-300:]).replace("\n"," ").strip() or t.state
                    left=fm.horizontalAdvance(name)+18
                    p.setPen(C("#dceafa"))
                    p.drawText(line.adjusted(left,0,-4,0),A.AlignLeft|A.AlignVCenter,
                               fm.elidedText(body[-90:],Qt.ElideLeft,max(4,int(line.width()-left-10))))
                    y+=height
                p.restore()
                return
        if compact:
            lines = ["  ·  ".join(dict.fromkeys(k[1] for k in self.active))]
        count = len(lines)
        px = min(14, max(11, int(area.height() / count) - 3))
        line_h = min(px + 5, area.height() / count)
        y = area.center().y() - 0.5 * count * line_h
        p.save()
        for line in lines:
            f = font(px)
            fm = QFontMetrics(f)
            while fm.horizontalAdvance(line) > area.width() - 6 and f.pixelSize() > 11:
                f.setPixelSize(f.pixelSize() - 1)
                fm = QFontMetrics(f)
            p.setFont(f)
            p.setPen(C("#c2deff"))
            p.drawText(
                R(area.x(), y, area.width(), line_h),
                A.AlignCenter,
                fm.elidedText(
                    line, Qt.TextElideMode.ElideMiddle, max(1, int(area.width()) - 4)
                ),
            )
            y += line_h
        p.restore()

    def sweep(self):
        self.sweep_phase = (time.monotonic() / 5.5) % 1
        if self.custom_paint:
            self.update()
        else:
            self.update(16, 90, self.width() - 32, 56)

    def showEvent(self, event):
        super().showEvent(event)
        if self.index == 5 and self.value == 100:
            self.shine.start()

    def hideEvent(self, event):
        self.shine.stop()
        super().hideEvent(event)

    def set_progress(
        self, phase, fraction, message, *, lane=None, totals=None, done=None, **extra
    ):
        self.index = next(i for i, d in enumerate(PHASES) if d[0] == phase)
        _, _, a, b = PHASES[self.index]
        if totals is not None:
            self.totals = totals.copy()
            self.done = {}
        if lane and lane in self.totals:
            self.done[lane] = max(self.done.get(lane, 0), done)
            fraction = sum(self.done.values()) / max(1, sum(self.totals.values()))
            message = "多路听写   %d / %d 段" % (
                sum(self.done.values()),
                sum(self.totals.values()),
            )
        self.target = max(
            self.target, min(99.0, a + (b - a) * max(0, min(fraction, 1.0)))
        )
        if not self.tracking:
            self.lit = (
                0
                if (
                    phase in ("prepare", "check")
                    and any(
                        token in message
                        for token in (
                            "联网",
                            "限定来源",
                            "检索项目资料",
                            "核验疑难专名",
                            "匹配项目资料",
                        )
                    )
                )
                else 1
            )
        self.live = True
        self.problem = False
        self.message = message
        self.setAccessibleName(f"{message}，进度 {int(self.target)}%")
        self.animate()

    def hold(self, message, *, ready=False, failed=False):
        self.live = False
        self.lit = -1
        self.active.clear()
        self.setToolTip("")
        self.setAccessibleDescription("")
        self.message = message
        self.problem = failed
        if ready:
            self.index = 5
            self.target = 100
        self.setAccessibleName("100% 顺利完成，" + message if ready else message)
        self.animate()

    def animate(self):
        if not self.clock.isActive():
            self.last = time.monotonic()
            self.clock.start()
        self.update()

    def frame(self):
        t = time.monotonic()
        dt = min(0.12, t - self.last)
        self.last = t
        before = self.value
        self.value += (self.target - self.value) * (1 - math.exp(-dt * 6.2))
        if abs(self.target - self.value) < 0.06:
            self.value = self.target
        for i in range(2):
            delta = (60 * dt if self.live and self.lit_for(i) else 0) + (
                self.value - before
            ) * 1.85
            self.angle[i] = (self.angle[i] + delta * (1 if i == 0 else -1)) % 360
        if not self.live and self.value == self.target:
            self.clock.stop()
            if self.index == 5 and self.value == 100:
                if self.isVisible():
                    self.shine.start()
                if not self.notified:
                    self.notified = True
                    self.arrived.emit()
        self.update()

    def cog(self, p, x, y, i):
        active = self.lit_for(i) and self.live
        ready = self.index == 5
        edge = ["#69efc9", "#93dcff"][i]
        soft = ["#3b8b82", "#557f9d"][i]
        p.save()
        p.translate(x, y)
        if active:
            glow = QRadialGradient(P(0, 0), 56)
            gc = C(edge)
            gc.setAlpha(74)
            glow.setColorAt(0, gc)
            gc.setAlpha(0)
            glow.setColorAt(1, gc)
            p.setPen(NO)
            p.setBrush(glow)
            p.drawEllipse(P(0, 0), 56, 56)
        p.save()
        p.rotate(self.angle[i])
        g = QLinearGradient(-18, -25, 19, 25)
        g.setColorAt(
            0, C(edge if active or ready else ("#8acebc" if i == 0 else "#a7cfe3"))
        )
        g.setColorAt(1, C(soft))
        p.setBrush(g)
        p.setPen(pen(edge if active else soft, 1.25))
        p.drawPath(self.gear)
        p.setBrush(C("#0d3236"))
        p.setPen(NO)
        for j in range(7):
            p.drawEllipse(P(22.5, 0), 1.6, 1.6)
            p.rotate(360 / 7)
        p.restore()
        p.setPen(pen(edge if active else "#508184", 1))
        p.setBrush(C("#123b3f"))
        p.drawEllipse(P(0, 0), 16.75, 16.75)
        p.drawPixmap(-12, -12, self.symbols[i])
        p.restore()
        txt = ["联网搜索", "模型调用"][i]
        size = 19 if self.width() >= 565 else 16
        room = size * 4 + 9
        x0 = x + 38 if i == 0 else x - 38 - room
        text(p, R(x0, y - 17, room, 34), txt, edge if active else "#e0f2f1", size, True)

    def paintEvent(self, event):
        self.hits = []
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.custom_paint:
            try:
                self.custom_paint(self, p, QRectF(self.rect()))
            finally:
                p.end()
            return
        w, h = self.width(), self.height()
        dark = QLinearGradient(0, 0, w, h)
        dark.setColorAt(0, C("#103d3b"))
        dark.setColorAt(0.53, C("#102f34"))
        dark.setColorAt(1, C("#102735"))
        p.setPen(NO)
        p.setBrush(dark)
        p.drawRoundedRect(R(0, 0, w, h), 18, 18)
        p.setPen(pen("#255051", 1.2))
        for x in range(14, w - 8, 16):
            for y in range(14, h - 48, 16):
                p.drawPoint(x, y)
        pos = self.value / 100
        reserve = self.live and self.tracking
        beam = (
            ((h - 110) * (1 - pos) + 84 * pos)
            if reserve
            else ((h - 92) * (1 - pos) + 94 * pos)
        )
        # The wave is a decorative activity indicator, not a measured audio trace.
        if h > 240:
            center = (94 + h - 50) / 2
            for j in range(75):
                u = j / 74
                t = self.last * 4 if self.live else 0
                level = abs(
                    math.sin(u * 45 + t)
                    + 0.54 * math.sin(u * 73 - t * 1.3)
                    + 0.38 * math.cos(121 * u + t * 2)
                )
                length = (0.8 + level * (15 if self.live else 6)) * math.sin(
                    math.pi * u
                ) ** 2
                x = 64 + (w - 128) * u
                p.setPen(pen("#285a57" if self.live else "#214c4a", 2.1))
                p.drawLine(P(x, center - length), P(x, center + length))
        gx = 51
        gy = 46
        for i, x in enumerate((gx, w - gx)):
            rope = x + (-24 if i == 0 else 24)
            p.setPen(pen("#061f24", 4))
            p.drawLine(P(rope, gy), P(rope, beam + 9))
            p.setPen(pen("#7ac3b7" if i == 0 else "#78b3c7", 2))
            p.drawLine(P(rope, gy), P(rope, beam + 5))
            p.setPen(pen("#183536", 1.4))
            for y in range(int(beam - 7), gy, -8):
                p.drawLine(P(rope - 1, y - 1), P(rope + 1, y + 1))
            self.cog(p, x, gy, i)
            p.setBrush(C("#aecfcd"))
            p.setPen(NO)
            p.drawRoundedRect(R(rope - 4, beam - 6, 8, 12), 3, 3)
        percent = str(int(self.value)) + "%"
        complete = self.index == 5 and self.value >= 99.5
        if complete:
            space = w - (356 if w >= 565 else 326)
            if space < 150:
                text(
                    p,
                    R(w / 2 - 58, 3, 116, 33),
                    "100%",
                    "#f3fffb",
                    25,
                    True,
                    latin=True,
                )
                text(p, R(w / 2 - 58, 34, 116, 23), "顺利完成", "#9de9ff", 16, True)
            else:
                text(
                    p,
                    R((w - space) / 2, 12, space, 48),
                    "100% 顺利完成",
                    "#f3fffb",
                    min(30, int(space / 7.7)),
                    True,
                )
        else:
            text(
                p, R(w / 2 - 78, 12, 156, 48), percent, "#f3fffb", 36, True, latin=True
            )
        text(
            p,
            R(w / 2 - 87, 58, 174, 23),
            self.detail or "00:00  ·  ¥ 0.000",
            "#accdcc",
            12,
            False,
            latin=True,
        )
        left = 18
        bw = w - 36
        bh = 42
        p.setBrush(C("#091f24"))
        p.setPen(NO)
        p.drawRoundedRect(R(left, beam + 4, bw, bh), 10, 10)
        path = QPainterPath()
        path.addRoundedRect(R(left, beam, bw, bh), 10, 10)
        p.fillPath(path, C("#173f45" if not self.problem else "#573d3d"))
        p.setPen(pen("#53807e" if not self.problem else "#d28277", 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        base = R(left + 48, beam + 2, bw - 63, bh - 4)

        def label(ink):
            p.setPen(pen(ink, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(R(left + 15, beam + 13, 22, 16), 3, 3)
            for x1, x2, y in [(19, 24, 19), (27, 33, 19), (19, 33, 23)]:
                p.drawLine(P(left + x1, beam + y), P(left + x2, beam + y))
            text(p, base, self.message, ink, 14, True, A.AlignLeft)

        label("#f0fffb" if not self.problem else "#ffdfd4")
        if pos > 0:
            p.save()
            p.setClipPath(path)
            p.setClipRect(R(left, beam, bw * pos, bh), Qt.ClipOperation.IntersectClip)
            fill = QLinearGradient(left, beam, w - left, beam)
            if complete:
                palette = [
                    "#78ebf3",
                    "#85bfff",
                    "#c0a4ff",
                    "#ff9aca",
                    "#ffc18c",
                    "#ffec84",
                    "#a2f493",
                    "#66e9bc",
                ]
                for n in range(33):
                    x = (n / 32 - self.sweep_phase) % 1 * len(palette)
                    c1, c2 = C(palette[int(x) % 8]), C(palette[(int(x) + 1) % 8])
                    fraction = x - int(x)
                    fill.setColorAt(
                        n / 32,
                        C(
                            *(
                                round((1 - fraction) * u + fraction * v)
                                for u, v in zip(c1.getRgb()[:3], c2.getRgb()[:3])
                            )
                        ),
                    )
            else:
                fill.setColorAt(0, C("#54e2c1"))
                fill.setColorAt(1, C("#c4f69d"))
            p.fillPath(path, fill)
            if self.live:
                rx = left + (self.last * 0.42 % 1) * (bw + 95) - 55
                light = QLinearGradient(rx - 48, 0, rx + 48, 0)
                for u, c in ((0, "#00ffffff"), (0.5, "#48ffffff"), (1, "#00ffffff")):
                    light.setColorAt(u, C(c))
                p.fillPath(path, light)
            label("#0e3834")
            p.restore()
        if reserve:
            self.paint_models(
                p, R(8, beam + bh + 1, w - 16, h - 40 - beam - bh - 1), compact=True
            )
        total = w - 52
        gap = total / 5
        for i, (_, title, _, __) in enumerate(PHASES):
            x = 26 + i * gap + 2
            y = h - 25
            passed = i < self.index
            active = i == self.index
            color = "#66b8ff" if passed else "#82eacb" if active else "#89a9aa"
            if passed:
                p.setPen(NO)
                p.setBrush(C("#173f65"))
                p.drawRoundedRect(
                    R(x - 6, y - 13, min(gap - 6, 34 + 13 * len(title)), 26), 9, 9
                )
            p.setPen(pen(color, 1.3))
            p.setBrush(C(color) if passed else C("#123439"))
            p.drawEllipse(P(x + 7, y), 7, 7)
            if passed:
                p.drawPixmap(round(x + 1), y - 6, self.ok)
            if active:
                p.setPen(NO)
                p.setBrush(C(color))
                p.drawEllipse(P(x + 7, y), 3.5, 3.5)
            text(
                p,
                R(x + 20, y - 12, gap - 18, 24),
                title,
                "#edfffa" if active else color,
                12,
                active or passed,
                A.AlignLeft,
            )
            if i < 4:
                tail = x + 23 + len(title) * 12
                if gap + x - tail > 14:
                    p.setPen(pen("#4798ef" if passed else "#345358", 1.5))
                    p.drawLine(P(tail + 4, y), P(x + gap - 8, y))
        p.end()
