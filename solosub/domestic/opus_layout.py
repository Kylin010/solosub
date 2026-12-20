# -*- coding: utf-8 -*-
"""solosub 工作台：浅色工作区，配一块深色进度面板。"""
import math

from PySide6.QtCore import Qt, QPointF, QRectF, QSize
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QGradient, QGuiApplication, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                           QRadialGradient)
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QFrame, QHBoxLayout, QLabel, QScrollArea,
                               QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

DEFAULT_SIZE = (1120, 720)

_STAGES = ("智能备词", "听写", "对齐", "复核", "导出")
_RAINBOW = ("#3D7BFF", "#7C5CFF", "#E0529C", "#F59E0B", "#22C55E", "#06B6D4", "#3D7BFF")


# ───────────────────────── 通用绘图工具 ─────────────────────────
def _f(px, weight=None, digits=False):
    f = QFont()
    fams = (["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"] if digits
            else ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"])
    try:
        f.setFamilies(fams)
    except Exception:
        f.setFamily(fams[0])
    f.setPixelSize(max(1, int(round(px))))
    if weight is not None:
        f.setWeight(weight)
    return f


def _dpr():
    try:
        s = QGuiApplication.primaryScreen()
        return max(2.0, float(s.devicePixelRatio())) if s else 2.0
    except Exception:
        return 2.0


def _pix(size, fn):
    d = _dpr()
    pm = QPixmap(int(math.ceil(size * d)), int(math.ceil(size * d)))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(d)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    fn(p)
    p.end()
    return pm


def _gear_path(R, teeth=10, root=0.78, hole=0.32):
    step = 2.0 * math.pi / teeth
    pts = []
    for k in range(teeth):
        a = k * step
        for rad, off in ((R * root, -0.31), (R, -0.17), (R, 0.17), (R * root, 0.31)):
            t = a + off * step
            pts.append(QPointF(math.cos(t) * rad, math.sin(t) * rad))
    path = QPainterPath()
    path.addPolygon(QPolygonF(pts))
    path.closeSubpath()
    if hole > 0:
        path.addEllipse(QPointF(0, 0), R * hole, R * hole)
    path.setFillRule(Qt.OddEvenFill)
    return path


def _icon(kind, color):
    c = QColor(color)

    def draw(p):
        pen = QPen(c, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if kind == "plus":
            p.drawLine(QPointF(8, 3.2), QPointF(8, 12.8))
            p.drawLine(QPointF(3.2, 8), QPointF(12.8, 8))
        elif kind == "mic":
            p.drawRoundedRect(QRectF(5.8, 1.8, 4.4, 8.2), 2.2, 2.2)
            path = QPainterPath()
            path.moveTo(3.4, 7.6)
            path.cubicTo(3.4, 13.0, 12.6, 13.0, 12.6, 7.6)
            p.drawPath(path)
            p.drawLine(QPointF(8, 11.7), QPointF(8, 14.3))
        elif kind == "trash":
            p.drawLine(QPointF(2.8, 4.4), QPointF(13.2, 4.4))
            p.drawLine(QPointF(6.4, 2.3), QPointF(9.6, 2.3))
            path = QPainterPath()
            path.moveTo(4.3, 4.4)
            path.lineTo(5.0, 13.6)
            path.lineTo(11.0, 13.6)
            path.lineTo(11.7, 4.4)
            p.drawPath(path)
            p.drawLine(QPointF(6.9, 7.0), QPointF(7.1, 11.2))
            p.drawLine(QPointF(9.1, 7.0), QPointF(8.9, 11.2))
        elif kind == "folder":
            path = QPainterPath()
            path.moveTo(2, 12.8)
            path.lineTo(2, 3.6)
            path.lineTo(6.2, 3.6)
            path.lineTo(7.8, 5.5)
            path.lineTo(14, 5.5)
            path.lineTo(14, 12.8)
            path.closeSubpath()
            p.drawPath(path)
        elif kind == "eye":
            path = QPainterPath()
            path.moveTo(1.5, 8)
            path.cubicTo(4.2, 3.0, 11.8, 3.0, 14.5, 8)
            path.cubicTo(11.8, 13.0, 4.2, 13.0, 1.5, 8)
            p.drawPath(path)
            p.setBrush(c)
            p.drawEllipse(QPointF(8, 8), 1.9, 1.9)
        elif kind == "stop":
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(4, 4, 8, 8), 1.8, 1.8)
        elif kind == "open":
            path = QPainterPath()
            path.moveTo(7, 3)
            path.lineTo(3.6, 3)
            path.quadTo(2.5, 3, 2.5, 4.1)
            path.lineTo(2.5, 12.4)
            path.quadTo(2.5, 13.5, 3.6, 13.5)
            path.lineTo(11.9, 13.5)
            path.quadTo(13, 13.5, 13, 12.4)
            path.lineTo(13, 9)
            p.drawPath(path)
            p.drawLine(QPointF(7.6, 8.4), QPointF(13.5, 2.5))
            p.drawLine(QPointF(9.4, 2.5), QPointF(13.5, 2.5))
            p.drawLine(QPointF(13.5, 2.5), QPointF(13.5, 6.6))
        elif kind == "timeline":
            p.setPen(QPen(c, 1.4))
            p.drawRoundedRect(QRectF(2.0, 2.6, 7.0, 2.8), 1.2, 1.2)
            p.drawRoundedRect(QRectF(5.6, 6.6, 8.4, 2.8), 1.2, 1.2)
            p.drawRoundedRect(QRectF(3.0, 10.6, 6.2, 2.8), 1.2, 1.2)
        elif kind == "list":
            for y in (4.3, 8.0, 11.7):
                p.drawLine(QPointF(6.0, y), QPointF(13.6, y))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            for y in (4.3, 8.0, 11.7):
                p.drawEllipse(QPointF(3.0, y), 1.05, 1.05)
        elif kind == "book":
            path = QPainterPath()
            path.moveTo(8, 4.2)
            path.cubicTo(6.2, 3.0, 4.0, 2.9, 2.0, 3.5)
            path.lineTo(2.0, 12.6)
            path.cubicTo(4.0, 12.0, 6.2, 12.1, 8, 13.3)
            path.cubicTo(9.8, 12.1, 12.0, 12.0, 14.0, 12.6)
            path.lineTo(14.0, 3.5)
            path.cubicTo(12.0, 2.9, 9.8, 3.0, 8, 4.2)
            p.drawPath(path)
            p.drawLine(QPointF(8, 4.2), QPointF(8, 13.3))
        elif kind == "gear":
            p.setPen(QPen(c, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.translate(8, 8)
            p.drawPath(_gear_path(6.8, 8, 0.74, 0.32))
        elif kind == "bell":
            path = QPainterPath()
            path.moveTo(4, 11)
            path.lineTo(4, 7.2)
            path.cubicTo(4, 4.6, 5.8, 2.8, 8, 2.8)
            path.cubicTo(10.2, 2.8, 12, 4.6, 12, 7.2)
            path.lineTo(12, 11)
            p.drawPath(path)
            p.drawLine(QPointF(2.8, 11.2), QPointF(13.2, 11.2))
            p.drawLine(QPointF(6.8, 13.5), QPointF(9.2, 13.5))
        elif kind == "spark":
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            s = QPainterPath()
            s.moveTo(7, 1.4)
            s.quadTo(7.6, 6.4, 12.6, 7)
            s.quadTo(7.6, 7.6, 7, 12.6)
            s.quadTo(6.4, 7.6, 1.4, 7)
            s.quadTo(6.4, 6.4, 7, 1.4)
            s.moveTo(12.6, 9.6)
            s.quadTo(12.9, 11.9, 15.2, 12.2)
            s.quadTo(12.9, 12.5, 12.6, 14.8)
            s.quadTo(12.3, 12.5, 10.0, 12.2)
            s.quadTo(12.3, 11.9, 12.6, 9.6)
            p.drawPath(s)

    return QIcon(_pix(16, draw))


def _brand_pixmap(s=32):
    def draw(p):
        rr = QRectF(0.5, 0.5, s - 1, s - 1)
        g = QLinearGradient(rr.topLeft(), rr.bottomRight())
        g.setColorAt(0.0, QColor("#4A86FF"))
        g.setColorAt(1.0, QColor("#7B5CFF"))
        path = QPainterPath()
        path.addRoundedRect(rr, s * 0.28, s * 0.28)
        p.fillPath(path, QBrush(g))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255))
        hs = (0.16, 0.30, 0.40, 0.24, 0.34, 0.18)
        bw, gap, cy = s * 0.07, s * 0.115, s * 0.39
        x0 = s / 2 - (len(hs) - 1) * gap / 2
        for i, h in enumerate(hs):
            hh = s * h
            p.drawRoundedRect(QRectF(x0 + i * gap - bw / 2, cy - hh / 2, bw, hh), bw / 2, bw / 2)
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawRoundedRect(QRectF(s * 0.22, s * 0.67, s * 0.56, s * 0.09), s * 0.045, s * 0.045)
        p.setBrush(QColor(255, 255, 255, 150))
        p.drawRoundedRect(QRectF(s * 0.33, s * 0.80, s * 0.34, s * 0.08), s * 0.04, s * 0.04)

    return _pix(s, draw)


# ───────────────────────── 进度面板 ─────────────────────────
def _stext(p, rect, flags, text, color):
    p.setPen(QColor(0, 0, 0, 120))
    p.drawText(rect.translated(0, 1), flags, text)
    p.setPen(color)
    p.drawText(rect, flags, text)


def _draw_gear(p, cx, cy, R, angle, mode, problem):
    path = _gear_path(R, 10, 0.80, 0.30)
    p.save()
    p.translate(cx, cy)
    p.rotate(angle)
    g = QLinearGradient(-R, -R, R, R)
    if mode == "active" and problem:
        g.setColorAt(0, QColor("#FF8C90"))
        g.setColorAt(1, QColor("#D23A41"))
        edge = QColor(255, 205, 205, 170)
    elif mode == "active":
        g.setColorAt(0, QColor("#8EBAFF"))
        g.setColorAt(1, QColor("#2D63F0"))
        edge = QColor(205, 222, 255, 180)
    elif mode == "done":
        g.setColorAt(0, QColor("#6F9DFF"))
        g.setColorAt(1, QColor("#3A6CF0"))
        edge = QColor(205, 222, 255, 110)
    else:
        g.setColorAt(0, QColor("#303B52"))
        g.setColorAt(1, QColor("#1D2535"))
        edge = QColor("#3E4B66")
    p.setPen(QPen(edge, 1.0))
    p.setBrush(QBrush(g))
    p.drawPath(path)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 22 if mode == "idle" else 64), 1.0))
    p.drawEllipse(QPointF(0, 0), R * 0.58, R * 0.58)
    p.restore()


def paint_meter(m, p, rect):
    r = QRectF(rect)
    W, H = r.width(), r.height()
    if W < 80 or H < 80:
        return

    def num(name, default):
        try:
            v = getattr(m, name, default)
            return default if v is None else float(v)
        except Exception:
            return default

    value = max(0.0, min(100.0, num("value", 0.0)))
    idx = int(num("index", -1))
    lit = int(num("lit", -1))
    try:
        ang = list(getattr(m, "angle", None) or [0.0, 0.0])
        a_l = float(ang[0]) if ang else 0.0
        a_r = float(ang[1]) if len(ang) > 1 else 0.0
    except Exception:
        a_l = a_r = 0.0
    live = bool(getattr(m, "live", False))
    problem = bool(getattr(m, "problem", False))
    phase = num("sweep_phase", 0.0) % 1.0
    msg = str(getattr(m, "message", "") or "").strip()
    detail = str(getattr(m, "detail", "") or "").strip()
    finished = idx >= 5
    success = finished and not problem
    if finished:
        value = 100.0

    accent = QColor("#3D7BFF")
    accent_hi = QColor("#86AEFF")
    red = QColor("#F0565C")
    white = QColor("#FFFFFF")

    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    # 面板底色
    panel = QPainterPath()
    panel.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
    bg = QLinearGradient(r.topLeft(), r.bottomLeft())
    bg.setColorAt(0.0, QColor("#18223A"))
    bg.setColorAt(1.0, QColor("#0C111B"))
    p.fillPath(panel, QBrush(bg))
    p.setClipPath(panel)
    halo = QRadialGradient(QPointF(r.center().x(), r.top()), max(W, H) * 0.7)
    halo.setColorAt(0.0, QColor(80, 130, 255, 34))
    halo.setColorAt(1.0, QColor(80, 130, 255, 0))
    p.fillRect(r, QBrush(halo))

    # 尺寸
    pad = max(14.0, min(26.0, W * 0.035))
    R = max(15.0, min(34.0, H * 0.085, W * 0.05))
    fs = max(14.0, min(22.0, H * 0.062, W * 0.04))
    sh = max(40.0, min(64.0, H * 0.17))
    nr = max(8.5, min(12.0, H * 0.03))
    lab_fs = max(11.5, min(13.5, H * 0.04))
    travel = max(6.0, min(40.0, H * 0.08))
    cable_min, gap_s = 12.0, 16.0
    show_models = live and getattr(m, "tracking", False)
    if show_models:
        # Reserve the same space for all parallel requests so the bar doesn't
        # jump as an individual chunk finishes, times out, or hits the cache.
        pad = min(pad, H * .062)
        gap_s = 56.0
    stage_h = nr * 2 + 6 + lab_fs * 1.5
    need = 2 * R + cable_min + travel + sh + gap_s + stage_h
    extra = max(0.0, (H - 2 * pad) - need)
    top = r.top() + pad + extra * 0.28
    cable_min += extra * 0.30
    gap_s += extra * 0.22

    cy_g = top + R
    cx_l = r.left() + pad + R
    cx_r = r.right() - pad - R
    sx0, sx1 = r.left() + pad, r.right() - pad
    strip_low = cy_g + R + cable_min + travel
    strip_top = cy_g + R + cable_min + travel * (1.0 - value / 100.0)  # 齿轮把字幕条往上吊
    strip = QRectF(sx0, strip_top, sx1 - sx0, sh)
    node_cy = strip_low + sh + gap_s + nr

    sides = ((0, cx_l, a_l), (1, cx_r, a_r))
    modes = {}
    for side, cx, _a in sides:
        if lit in (side,2) and not finished:
            modes[side] = "active"
        elif success:
            modes[side] = "done"
        else:
            modes[side] = "idle"

    # 光晕和吊索
    spread = max(5.0, R * 0.32)
    for side, cx, a in sides:
        mode = modes[side]
        if mode == "active":
            gc = red if problem else accent
            gl = QRadialGradient(QPointF(cx, cy_g), R * 2.5)
            gl.setColorAt(0.0, QColor(gc.red(), gc.green(), gc.blue(), 95))
            gl.setColorAt(1.0, QColor(gc.red(), gc.green(), gc.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(gl))
            p.drawEllipse(QPointF(cx, cy_g), R * 2.5, R * 2.5)
            pen = QPen(red if problem else accent_hi, 2.0, Qt.SolidLine, Qt.FlatCap)
            pen.setDashPattern([2.2, 1.8])
            pen.setDashOffset((a / 9.0) % 4.0)
        elif mode == "done":
            pen = QPen(QColor("#6F93E0"), 1.8)
        else:
            pen = QPen(QColor("#3A465E"), 1.6)
        p.setPen(pen)
        p.drawLine(QPointF(cx, cy_g), QPointF(cx - spread, strip_top + 1))
        p.drawLine(QPointF(cx, cy_g), QPointF(cx + spread, strip_top + 1))

    # 齿轮和轴心
    for side, cx, a in sides:
        mode = modes[side]
        _draw_gear(p, cx, cy_g, R, a, mode, problem)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#DDE7FF") if mode != "idle" else QColor("#4A5672"))
        p.drawEllipse(QPointF(cx, cy_g), R * 0.13, R * 0.13)

    # 大字
    lf = _f(fs, QFont.Bold)
    p.setFont(lf)
    fm = QFontMetricsF(lf)
    names = ("联网搜索", "模型调用")
    tw = [fm.horizontalAdvance(t) + 2 for t in names]
    lx_end, rx_start = cx_l, cx_r
    for side, cx, _a in sides:
        mode = modes[side]
        col = (QColor("#FFD2D4") if (mode == "active" and problem) else
               white if mode == "active" else
               QColor("#DCE6FA") if mode == "done" else QColor("#8592AB"))
        p.setPen(col)
        if side == 0:
            tr = QRectF(cx + R + 12, cy_g - fs, tw[0], fs * 2)
            p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter, names[0])
            lx_end = tr.right() + 12
        else:
            tr = QRectF(cx - R - 12 - tw[1], cy_g - fs, tw[1], fs * 2)
            p.drawText(tr, Qt.AlignRight | Qt.AlignVCenter, names[1])
            rx_start = tr.left() - 12

    # 用时和费用
    room = rx_start - lx_end
    if detail and room > 70:
        df = _f(max(11.5, min(13.0, fs * 0.62)), QFont.Medium)
        p.setFont(df)
        dfm = QFontMetricsF(df)
        txt = dfm.elidedText(detail, Qt.ElideRight, room - 24)
        pw = min(room, dfm.horizontalAdvance(txt) + 24)
        ph = df.pixelSize() + 12
        pr = QRectF(lx_end + (room - pw) / 2, cy_g - ph / 2, pw, ph)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        p.setBrush(QColor(255, 255, 255, 12))
        p.drawRoundedRect(pr, ph / 2, ph / 2)
        p.setPen(QColor("#AAB7CE"))
        p.drawText(pr, Qt.AlignCenter, txt)

    # 字幕条
    rad = min(10.0, sh * 0.24)
    sp = QPainterPath()
    sp.addRoundedRect(strip, rad, rad)
    p.fillPath(sp, QColor("#0A0F1A"))
    p.save()
    p.setClipPath(sp)
    fill_w = strip.width() * value / 100.0
    if success:
        x0 = strip.left() - phase * strip.width()
        rg = QLinearGradient(x0, 0, x0 + strip.width(), 0)
        rg.setSpread(QGradient.RepeatSpread)
        for i, c in enumerate(_RAINBOW):
            rg.setColorAt(i / (len(_RAINBOW) - 1.0), QColor(c))
        p.fillRect(strip, QBrush(rg))
    elif fill_w > 0.5:
        fr = QRectF(strip.left(), strip.top(), fill_w, sh)
        g2 = QLinearGradient(fr.topLeft(), fr.topRight())
        if problem:
            g2.setColorAt(0, QColor("#A9333A"))
            g2.setColorAt(1, QColor("#F0565C"))
        else:
            g2.setColorAt(0, QColor("#2456E6"))
            g2.setColorAt(1, QColor("#4F95FF"))
        p.fillRect(fr, QBrush(g2))
        if live and not problem:
            bw = max(60.0, strip.width() * 0.18)
            x = fr.left() - bw + (fill_w + bw) * phase
            sg = QLinearGradient(x, 0, x + bw, 0)
            sg.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, 80))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(x, strip.top(), bw, sh).intersected(fr), QBrush(sg))
        if fill_w < strip.width() - 1:
            p.fillRect(QRectF(fr.right() - 1.5, fr.top(), 1.5, sh), QColor(255, 255, 255, 130))
    gloss = QLinearGradient(0, strip.top(), 0, strip.top() + sh * 0.5)
    gloss.setColorAt(0, QColor(255, 255, 255, 28))
    gloss.setColorAt(1, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(strip.left(), strip.top(), strip.width(), sh * 0.5), QBrush(gloss))
    b = max(5.0, sh * 0.13)
    p.fillRect(QRectF(strip.left(), strip.top(), strip.width(), b), QColor(0, 0, 0, 64))
    p.fillRect(QRectF(strip.left(), strip.bottom() - b, strip.width(), b), QColor(0, 0, 0, 64))
    hw, hh, stepx = b * 1.15, b * 0.5, b * 2.4
    off = (phase * 2.0 * stepx) % stepx if (live or success) else 0.0
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 40))
    for y in (strip.top() + (b - hh) / 2, strip.bottom() - b + (b - hh) / 2):
        xx = strip.left() + stepx * 0.3 - off
        while xx < strip.right():
            p.drawRoundedRect(QRectF(xx, y, hw, hh), hh / 2, hh / 2)
            xx += stepx
    p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 24), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(sp)

    # 字幕条文字
    inner = strip.adjusted(18, b, -18, -b)
    if success:
        f1, f2 = _f(sh * 0.44, QFont.Bold, True), _f(sh * 0.36, QFont.Bold)
        t1, t2 = "100%", "顺利完成"
        w1 = QFontMetricsF(f1).horizontalAdvance(t1) + 2
        w2 = QFontMetricsF(f2).horizontalAdvance(t2) + 2
        g = sh * 0.26
        x = inner.center().x() - (w1 + g + w2) / 2
        p.setFont(f1)
        _stext(p, QRectF(x, inner.top(), w1, inner.height()), Qt.AlignLeft | Qt.AlignVCenter, t1, white)
        p.setFont(f2)
        _stext(p, QRectF(x + w1 + g, inner.top(), w2, inner.height()), Qt.AlignLeft | Qt.AlignVCenter, t2, white)
    elif idx < 0 and value <= 0.0:
        f = _f(sh * 0.32, QFont.Medium)
        p.setFont(f)
        t = QFontMetricsF(f).elidedText(msg or "准备就绪", Qt.ElideRight, inner.width())
        _stext(p, inner, Qt.AlignCenter, t, QColor("#FFB4B7") if problem else QColor("#9AA9C4"))
    else:
        f1 = _f(sh * 0.44, QFont.Bold, True)
        p.setFont(f1)
        w1 = QFontMetricsF(f1).horizontalAdvance("100%") + 4
        pct = "%d%%" % int(math.floor(value + 1e-6))
        _stext(p, QRectF(inner.left(), inner.top(), w1, inner.height()),
               Qt.AlignLeft | Qt.AlignVCenter, pct, white)
        t2 = msg or (_STAGES[idx] if 0 <= idx < 5 else "")
        if t2:
            f2 = _f(sh * 0.31, QFont.Medium)
            p.setFont(f2)
            x2 = inner.left() + w1 + sh * 0.22
            avail = inner.right() - x2
            if avail > 20:
                t2 = QFontMetricsF(f2).elidedText(t2, Qt.ElideRight, avail)
                _stext(p, QRectF(x2, inner.top(), avail, inner.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, t2, QColor("#FFE3E4") if problem else QColor("#EEF3FF"))

    # 吊扣
    for side, cx, _a in sides:
        cr = QRectF(cx - spread - 4, strip_top - 2.5, 2 * spread + 8, 5)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(QColor("#2C3953") if modes[side] == "idle" else QColor("#4C78E0"))
        p.drawRoundedRect(cr, 2.5, 2.5)

    # 阶段
    if show_models:
        m.paint_models(p, QRectF(sx0,strip.bottom()+3,strip.width(),max(0,node_cy-nr-strip.bottom()-6)))
    seg = strip.width() / 5.0
    xs = [strip.left() + seg * (i + 0.5) for i in range(5)]
    for k in range(4):
        on = finished or k < idx
        p.setPen(QPen(accent if on else QColor("#26304A"), 2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(xs[k] + nr + 4, node_cy), QPointF(xs[k + 1] - nr - 4, node_cy))
    nf = _f(nr * 1.0, QFont.Bold, True)
    lf2 = _f(lab_fs, QFont.Medium)
    lf2b = _f(lab_fs, QFont.Bold)
    for i in range(5):
        c = QPointF(xs[i], node_cy)
        if finished or (0 <= idx and i < idx):
            state = "done"
        elif i == idx:
            state = "cur"
        else:
            state = "todo"
        if state == "done":
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawEllipse(c, nr, nr)
            ck = QPainterPath()
            ck.moveTo(c.x() - nr * 0.42, c.y() + nr * 0.02)
            ck.lineTo(c.x() - nr * 0.10, c.y() + nr * 0.34)
            ck.lineTo(c.x() + nr * 0.45, c.y() - nr * 0.30)
            p.setPen(QPen(white, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(ck)
            lcol, lfont = QColor("#8DB4FF"), lf2
        elif state == "cur":
            if problem:
                p.setPen(Qt.NoPen)
                p.setBrush(red)
                p.drawEllipse(c, nr, nr)
                p.setFont(nf)
                p.setPen(white)
                p.drawText(QRectF(c.x() - nr, c.y() - nr, 2 * nr, 2 * nr), Qt.AlignCenter, "!")
                lcol = QColor("#FF9EA2")
            else:
                if live:
                    hr = nr + 7 * phase
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(61, 123, 255, int(120 * (1 - phase))))
                    p.drawEllipse(c, hr, hr)
                p.setPen(QPen(accent, 2))
                p.setBrush(QColor("#0E1729"))
                p.drawEllipse(c, nr - 1, nr - 1)
                p.setPen(Qt.NoPen)
                p.setBrush(accent_hi)
                p.drawEllipse(c, nr * 0.38, nr * 0.38)
                lcol = white
            lfont = lf2b
        else:
            p.setPen(QPen(QColor("#2E3A55"), 1.2))
            p.setBrush(QColor("#111A2B"))
            p.drawEllipse(c, nr, nr)
            p.setFont(nf)
            p.setPen(QColor("#6D7A93"))
            p.drawText(QRectF(c.x() - nr, c.y() - nr, 2 * nr, 2 * nr), Qt.AlignCenter, str(i + 1))
            lcol, lfont = QColor("#6D7A93"), lf2
        p.setFont(lfont)
        p.setPen(lcol)
        p.drawText(QRectF(xs[i] - seg / 2, node_cy + nr + 6, seg, lab_fs * 1.5),
                   Qt.AlignHCenter | Qt.AlignTop, _STAGES[i])

    p.setClipping(False)
    p.setPen(QPen(QColor(255, 255, 255, 20), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(panel)
    p.restore()


# ───────────────────────── 样式表 ─────────────────────────
_QSS = """
#ssRoot { background: #F2F4F7; }
#ssRoot QLabel { color: #1E2430; }
#ssRoot QWidget#ssBody, #ssRoot QWidget#ssViewport, #ssRoot QFrame#ssTop { background: transparent; }
#ssRoot QScrollArea#ssScroll { background: transparent; border: none; }
#ssRoot QFrame#ssCard { background: #FFFFFF; border: 1px solid #E2E6EC; border-radius: 14px; }
#ssRoot QFrame#ssBar { background: #FFFFFF; border: none; border-top: 1px solid #E2E6EC; }
#ssRoot QLabel#ssWord { color: #121722; font-size: 18px; font-weight: 700; }
#ssRoot QLabel#ssLead { color: #121722; font-size: 14px; font-weight: 700; }
#ssRoot QLabel#ssCap { color: #5E6778; font-size: 12px; font-weight: 600; }
#ssRoot QLabel[ssRole="pill"] { background: #E9F0FF; color: #2459EA; border-radius: 11px;
    padding: 3px 10px; font-size: 12px; font-weight: 600; }
#ssRoot QLabel[ssRole="price"] { color: #5E6778; font-size: 12px; font-weight: 600; padding: 0 6px; }
#ssRoot QLabel[ssRole="status"] { font-size: 13px; }

#ssRoot QLineEdit, #ssRoot QPlainTextEdit, #ssRoot QComboBox {
    background: #FFFFFF; border: 1px solid #D9DEE6; border-radius: 9px; font-size: 13px;
    selection-background-color: #2F6BFF; selection-color: #FFFFFF; }
#ssRoot QLineEdit, #ssRoot QPlainTextEdit { color: #1E2430; }
#ssRoot QLineEdit { padding: 0 10px; min-height: 34px; }
#ssRoot QPlainTextEdit { padding: 5px 6px; }
#ssRoot QComboBox { padding: 0 10px; min-height: 34px; }
#ssRoot QComboBox[ssField="true"] { color: #1E2430; }
#ssRoot QComboBox[ssQueue="true"] { background: #F7F9FC; min-height: 40px; font-size: 14px;
    font-weight: 600; padding: 0 12px; border-radius: 10px; }
#ssRoot QLineEdit:hover, #ssRoot QPlainTextEdit:hover, #ssRoot QComboBox:hover { border-color: #BFC7D4; }
#ssRoot QLineEdit:focus, #ssRoot QPlainTextEdit:focus, #ssRoot QComboBox:focus,
#ssRoot QComboBox:on { border: 1px solid #2F6BFF; }
#ssRoot QLineEdit:disabled, #ssRoot QPlainTextEdit:disabled, #ssRoot QComboBox:disabled { background: #F5F6F8; }
#ssRoot QComboBox::drop-down { border: none; width: 26px; subcontrol-origin: padding;
    subcontrol-position: center right; }
#ssRoot QComboBox QAbstractItemView { background: #FFFFFF; border: 1px solid #DCE1E8; border-radius: 6px;
    padding: 4px; outline: 0; selection-background-color: #EAF0FF; selection-color: #1E2430; }
#ssRoot QComboBox QAbstractItemView::item { min-height: 30px; padding: 0 8px; border-radius: 6px; }
#ssRoot QComboBox[ssRole="ghost"] { background: transparent; border: 1px solid transparent; color: #6B7385;
    min-height: 28px; font-size: 12px; padding: 0 8px; }
#ssRoot QComboBox[ssRole="ghost"]:hover, #ssRoot QComboBox[ssRole="ghost"]:on { background: #FFFFFF; border-color: #D9DEE6; }

#ssRoot QPushButton { background: #FFFFFF; color: #1E2430; border: 1px solid #D9DEE6; border-radius: 9px;
    padding: 0 14px; min-height: 34px; font-size: 13px; font-weight: 600; }
#ssRoot QPushButton:hover { background: #F4F6FA; border-color: #C3CBD8; }
#ssRoot QPushButton:pressed { background: #E9EDF3; }
#ssRoot QPushButton:disabled { color: #A7AEBA; background: #F6F7F9; border-color: #E5E8ED; }
#ssRoot QPushButton[ssRole="primary"] { color: #FFFFFF; border: 1px solid #2459EA; border-radius: 11px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3C7DFF, stop:1 #2459EA);
    min-height: 42px; padding: 0 24px; font-size: 15px; font-weight: 700; }
#ssRoot QPushButton[ssRole="primary"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #5590FF, stop:1 #2F66F2); }
#ssRoot QPushButton[ssRole="primary"]:pressed { background: #1F4FD6; }
#ssRoot QPushButton[ssRole="primary"]:disabled { background: #B9C9F3; border-color: #B9C9F3; color: #F3F6FD; }
#ssRoot QPushButton[ssRole="accent"] { background: #EEF3FF; color: #2459EA; border-color: #C9D7FF; }
#ssRoot QPushButton[ssRole="accent"]:hover { background: #E2EBFF; border-color: #AFC5FF; }
#ssRoot QPushButton[ssRole="success"] { background: #ECF9F2; color: #13884F; border-color: #BFE7D1; }
#ssRoot QPushButton[ssRole="success"]:hover { background: #DFF4E8; border-color: #9ED9B9; }
#ssRoot QPushButton[ssRole="danger"] { background: #FFFFFF; color: #D6373D; border-color: #F2C9CB; }
#ssRoot QPushButton[ssRole="danger"]:hover { background: #FFF2F2; border-color: #E9A9AC; }
#ssRoot QPushButton[ssRole="quiet"] { background: transparent; border-color: transparent; color: #4B5465; }
#ssRoot QPushButton[ssRole="quiet"]:hover { background: #EEF1F5; }
#ssRoot QPushButton[ssRole="chip"] { background: #EEF3FF; color: #2459EA; border: 1px solid #C9D7FF;
    border-radius: 8px; min-height: 28px; padding: 0 10px; font-size: 12px; }
#ssRoot QPushButton[ssRole="chip"]:hover { background: #E2EBFF; }
#ssRoot QPushButton[ssRole="icon"] { background: transparent; border: 1px solid transparent; border-radius: 9px;
    padding: 0; min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; }
#ssRoot QPushButton[ssRole="icon"]:hover { background: #E6EAF0; }
#ssRoot QPushButton[ssRole="icon"]:checked { background: #E3ECFF; }

#ssRoot QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
#ssRoot QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
#ssRoot QScrollBar::handle:vertical { background: #C9CFD9; border-radius: 3px; min-height: 30px; }
#ssRoot QScrollBar::handle:horizontal { background: #C9CFD9; border-radius: 3px; min-width: 30px; }
#ssRoot QScrollBar::handle:hover { background: #AEB6C3; }
#ssRoot QScrollBar::add-line, #ssRoot QScrollBar::sub-line { width: 0; height: 0; }
#ssRoot QScrollBar::add-page, #ssRoot QScrollBar::sub-page { background: none; }
"""


# ───────────────────────── 容器 ─────────────────────────
def settings_base():
    """Let the detached settings dialog use the same controls as the main window."""
    return _QSS.replace("#ssRoot", "#ssSettings")


def brand(size=32):
    return _brand_pixmap(size)


class _Root(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)


class _SourceCard(QFrame):
    """窗口宽时排成一行，窄时分成两行。"""

    def __init__(self, parent, first, second, on_mode):
        super().__init__(parent)
        self.setObjectName("ssCard")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._box = QBoxLayout(QBoxLayout.TopToBottom, self)
        self._box.setContentsMargins(14, 12, 14, 12)
        self._box.setSpacing(10)
        self._box.addWidget(first, 1)
        self._box.addWidget(second, 0)
        self._on_mode = on_mode
        self._wide = None

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        w = ev.size().width()
        wide = w >= (1190 if self._wide else 1230)
        if wide != self._wide:
            self._wide = wide
            self._box.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
            self._box.setSpacing(16 if wide else 10)
            self._on_mode(wide)


# ───────────────────────── 入口 ─────────────────────────
def build(ui, variant=0) -> QWidget:
    root = _Root()
    root.setObjectName("ssRoot")
    root.setFont(_f(13))
    keep = []

    def role(w, value, name="ssRole"):
        w.setProperty(name, value)

    def icon(btn, kind, color):
        btn.setIcon(_icon(kind, color))
        btn.setIconSize(QSize(16, 16))

    # 按钮角色与图标
    for b in (ui.add_btn, ui.record_btn, ui.remove_btn, ui.folder_btn, ui.preview_btn, ui.terms_btn,
              ui.start_btn, ui.stop_btn, ui.open_btn, ui.time_btn, ui.report_btn,
              ui.sound_btn, ui.settings_btn):
        b.setCursor(Qt.PointingHandCursor)
    ui.online.setCursor(Qt.PointingHandCursor)

    role(ui.add_btn, "accent"); icon(ui.add_btn, "plus", "#2459EA")
    role(ui.record_btn, "normal"); icon(ui.record_btn, "mic", "#E5484D")
    role(ui.remove_btn, "quiet"); icon(ui.remove_btn, "trash", "#5B6476")
    role(ui.folder_btn, "quiet"); icon(ui.folder_btn, "folder", "#5B6476")
    role(ui.preview_btn, "success"); icon(ui.preview_btn, "eye", "#13884F")
    role(ui.terms_btn, "chip"); icon(ui.terms_btn, "book", "#2459EA")
    role(ui.start_btn, "primary"); icon(ui.start_btn, "spark", "#FFFFFF")
    role(ui.stop_btn, "danger"); icon(ui.stop_btn, "stop", "#D6373D")
    role(ui.open_btn, "accent"); icon(ui.open_btn, "open", "#2459EA")
    role(ui.time_btn, "normal"); icon(ui.time_btn, "timeline", "#1E2430")
    role(ui.report_btn, "quiet"); icon(ui.report_btn, "list", "#4B5465")

    for b, tip in ((ui.sound_btn, "提示音"), (ui.settings_btn, "设置")):
        role(b, "icon" if not b.text().strip() else "quiet")
        if not b.toolTip():
            b.setToolTip(tip)
    icon(ui.settings_btn, "gear", "#4B5465")
    if ui.sound_btn.icon().isNull() and not ui.sound_btn.text().strip():
        icon(ui.sound_btn, "bell", "#4B5465")

    role(ui.health, "pill")
    if not ui.health.toolTip():
        ui.health.setToolTip("当前方案")
    role(ui.price, "price")
    role(ui.status, "status")
    role(ui.layout_choice, "ghost")
    if not ui.layout_choice.toolTip():
        ui.layout_choice.setToolTip("切换界面布局")
    role(ui.queue_choice, "true", "ssQueue")
    role(ui.kind, "true", "ssField")
    role(ui.audio, "true", "ssField")
    if not ui.audio.toolTip():
        ui.audio.setToolTip("音轨")

    # 尺寸
    adj = QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    for cb, n in ((ui.queue_choice, 18), (ui.audio, 10), (ui.kind, 6), (ui.layout_choice, 6)):
        cb.setSizeAdjustPolicy(adj)
        cb.setMinimumContentsLength(n)
    ui.queue_choice.setMinimumWidth(300)
    ui.queue_choice.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    ui.audio.setMinimumWidth(186)
    ui.audio.setMaximumWidth(240)
    ui.kind.setMinimumWidth(110)
    ui.layout_choice.setMinimumWidth(112)
    ui.layout_choice.setMaximumWidth(170)
    ui.online.setFixedWidth(114)
    ui.prompt.setMinimumHeight(56)
    ui.meter.setMinimumSize(380, 236)
    ui.meter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    ui.meter.setAutoFillBackground(False)
    ui.start_btn.setMinimumWidth(148)
    ui.status.setWordWrap(True)
    ui.status.setMinimumWidth(140)
    ui.status.setMaximumHeight(46)
    ui.status.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    if not ui.project.placeholderText():
        ui.project.setPlaceholderText("例如：黑神话：悟空")
    if not ui.title_input.placeholderText():
        ui.title_input.setPlaceholderText("选填，帮助判断语境")
    if not ui.prompt.placeholderText():
        ui.prompt.setPlaceholderText("人名、术语、口头禅或特别要求，让识别更准")

    # 顶栏
    top = QFrame(root)
    top.setObjectName("ssTop")
    tl = QHBoxLayout(top)
    tl.setContentsMargins(20, 12, 14, 8)
    tl.setSpacing(10)
    ui.brand.setStyleSheet("background: transparent;")
    ui.brand.setPixmap(_brand_pixmap(32))
    ui.brand.setFixedSize(34, 34)
    ui.brand.setAlignment(Qt.AlignCenter)
    word = QLabel("solosub", top)
    word.setObjectName("ssWord")
    tl.addWidget(ui.brand)
    tl.addWidget(word)
    tl.addSpacing(4)
    tl.addWidget(ui.health, 0, Qt.AlignVCenter)
    tl.addStretch(1)
    for action in (ui.model_btn, ui.align_btn, ui.export_btn):
        role(action, "normal")
        action.setFixedHeight(34)
        tl.addWidget(action)
    tl.addWidget(ui.layout_choice)
    tl.addSpacing(6)
    role(ui.guide_btn, "quiet")
    ui.guide_btn.setCursor(Qt.PointingHandCursor)
    tl.addWidget(ui.guide_btn)
    tl.addWidget(ui.sound_btn)
    tl.addWidget(ui.settings_btn)

    # 可滚动的主体
    scroll = QScrollArea(root)
    scroll.setObjectName("ssScroll")
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.viewport().setObjectName("ssViewport")
    body = QWidget()
    body.setObjectName("ssBody")
    body.setMinimumWidth(840)
    bl = QVBoxLayout(body)
    bl.setContentsMargins(20, 4, 20, 16)
    bl.setSpacing(12)

    # 素材
    qrow = QWidget()
    ql = QHBoxLayout(qrow)
    ql.setContentsMargins(0, 0, 0, 0)
    ql.setSpacing(8)
    lead = QLabel("素材")
    lead.setObjectName("ssLead")
    ql.addWidget(lead)
    ql.addSpacing(2)
    ql.addWidget(ui.queue_choice, 1)
    ql.addWidget(ui.audio)
    role(ui.listen_btn, "normal")
    ui.listen_btn.setFixedHeight(34)
    ql.addWidget(ui.listen_btn)
    ql.addWidget(ui.preview_btn)

    brow = QWidget()
    brl = QHBoxLayout(brow)
    brl.setContentsMargins(0, 0, 0, 0)
    brl.setSpacing(8)
    brl.addWidget(ui.add_btn)
    brl.addWidget(ui.record_btn)
    brl.addWidget(ui.remove_btn)
    spacer = QSpacerItem(12, 0, QSizePolicy.Expanding, QSizePolicy.Minimum)
    brl.addSpacerItem(spacer)
    brl.addWidget(ui.folder_btn)

    def on_mode(wide):
        if wide:
            spacer.changeSize(4, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
        else:
            spacer.changeSize(12, 0, QSizePolicy.Expanding, QSizePolicy.Minimum)
        brl.invalidate()

    src = _SourceCard(body, qrow, brow, on_mode)
    bl.addWidget(src)

    # 字幕信息
    form = QFrame(body)
    form.setObjectName("ssCard")
    form.setMinimumWidth(320)
    form.setMaximumWidth(600)
    fl = QVBoxLayout(form)
    fl.setContentsMargins(16, 14, 16, 16)
    fl.setSpacing(12)

    def block(text, w, stretch=0):
        box = QVBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        cap = QLabel(text)
        cap.setObjectName("ssCap")
        if w is ui.prompt:
            heading = QHBoxLayout()
            heading.addWidget(cap)
            heading.addWidget(ui.prompt_count)
            heading.addStretch()
            role(ui.manuscript_btn,"normal")
            ui.manuscript_btn.setFixedHeight(29)
            heading.addWidget(ui.manuscript_btn)
            box.addLayout(heading)
        else:
            box.addWidget(cap)
        box.addWidget(w, stretch)
        keep.append(cap)
        return box

    row1 = QHBoxLayout()
    row1.setSpacing(10)
    row1.addLayout(block("视频类型", ui.kind), 2)
    row1.addLayout(block("具体项目", ui.project), 3)
    fl.addLayout(row1)
    fl.addLayout(block("视频标题", ui.title_input))
    fl.addLayout(block("提示词", ui.prompt, 1), 1)
    row4 = QHBoxLayout()
    row4.setSpacing(10)
    row4.addWidget(ui.online)
    row4.addWidget(ui.terms_btn)
    row4.addStretch(1)
    fl.addLayout(row4)

    mid = QHBoxLayout()
    mid.setSpacing(12)
    mid.addWidget(form, 5)
    mid.addWidget(ui.meter, 6)
    bl.addLayout(mid, 1)
    scroll.setWidget(body)

    # 底部操作栏
    bar = QFrame(root)
    bar.setObjectName("ssBar")
    hb = QHBoxLayout(bar)
    hb.setContentsMargins(20, 11, 20, 12)
    hb.setSpacing(8)
    hb.addWidget(ui.status, 1)
    hb.addWidget(ui.price)
    hb.addSpacing(4)
    hb.addWidget(ui.stop_btn)
    hb.addWidget(ui.report_btn)
    hb.addWidget(ui.time_btn)
    hb.addWidget(ui.open_btn)
    hb.addSpacing(4)
    hb.addWidget(ui.start_btn)

    outer = QVBoxLayout(root)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    outer.addWidget(top)
    outer.addWidget(ui.project_bar)
    outer.addWidget(scroll, 1)
    outer.addWidget(bar)

    root.setStyleSheet(_QSS)
    keep.extend([top, word, scroll, body, src, qrow, brow, lead, form, bar])
    root._ss_keep = keep
    return root
