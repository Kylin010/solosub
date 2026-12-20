import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)


def _draw_caption(p, vis, caption, placement=(50,4)):
    tracks = caption if isinstance(caption,tuple) else (caption or "",)
    text = "\n".join(t.strip() for t in tracks if t.strip())
    if not text or vis.width() < 24.0 or vis.height() < 24.0:
        return
    px = max(12, min(24, int(min(vis.height() * 0.068, vis.width() * 0.052))))
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(px)
    font.setBold(True)
    fm = QFontMetricsF(font)
    max_w = max(40.0, vis.width() - max(20.0, vis.width() * 0.09))
    lines = text.splitlines()
    first_count = len(tracks[0].strip().splitlines())
    # Shrink only when necessary. Never elide the end of a spoken sentence.
    while px > 7 and (max(fm.horizontalAdvance(s) for s in lines) > max_w
                      or len(lines) * fm.height() * 1.15 > vis.height() * 0.75):
        px -= 1
        font.setPixelSize(px)
        fm = QFontMetricsF(font)
    if not lines:
        return
    stroke_w = max(2.6, px * 0.22)
    pad_s = stroke_w * 0.5 + 1.5
    step = fm.height() * 1.15
    total_h = fm.height() + (len(lines) - 1) * step
    pad_s = max(pad_s, vis.height() / 90)
    top_y = vis.top() + pad_s + max(0, vis.height() - total_h - 2*pad_s) * placement[1] / 100
    widest = max(fm.horizontalAdvance(line) for line in lines)
    center = vis.left() + pad_s + widest / 2 + max(0, vis.width() - widest - 2*pad_s) * placement[0] / 100
    outline = QPen(QColor(0, 0, 0, 230), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    shadow = QPen(QColor(0, 0, 0, 110), stroke_w + 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    for idx, line in enumerate(lines):
        w = fm.horizontalAdvance(line)
        x = max(vis.left() + pad_s, min(vis.right() - w - pad_s, center - w * 0.5))
        path = QPainterPath()
        path.addText(QPointF(x, top_y + idx * step + fm.ascent()), font, line)
        p.save()
        p.translate(0.0, 1.2)
        p.strokePath(path, shadow)
        p.restore()
        p.strokePath(path, outline)
        p.fillPath(path, QColor("#FFFFFF" if idx < first_count else "#85E6FF"))


def setup_player(ui):
    ui.setProperty("soloPlayer", True)
    ui.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    ui.setMinimumSize(310, 168)
    ui.setStyleSheet('QWidget[soloPlayer="true"]{background:#0B0F15;}')

    ui.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    ui.canvas.setMinimumSize(1, 1)
    ui.canvas.setCursor(Qt.CursorShape.PointingHandCursor)

    ui.controls.setProperty("soloControls", True)
    ui.controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    ui.controls.setFixedHeight(38)

    ui.play.setFixedSize(28, 28)
    ui.play.setIconSize(QSize(15, 15))
    for btn in (ui.mute, ui.full):
        btn.setFixedSize(26, 26)
        btn.setIconSize(QSize(14, 14))
    ui.cc.setProperty("kind", "text")
    ui.cc.setFixedHeight(26)
    ui.cc.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    for btn in (ui.play, ui.mute, ui.cc, ui.full):
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

    ui.slider.setOrientation(Qt.Orientation.Horizontal)
    ui.slider.setFixedHeight(24)
    ui.slider.setMinimumWidth(44)
    ui.slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    ui.slider.setCursor(Qt.CursorShape.PointingHandCursor)

    ui.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ui.time.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)

    ui.controls.setStyleSheet("""
        QWidget[soloControls="true"] {
            background:#10161F; border-top:1px solid rgba(148,163,184,0.16);
        }
        QPushButton {
            min-height:0px; max-height:28px; min-width:0px; padding:0px; margin:0px;
            border:1px solid transparent; border-radius:6px; background:transparent;
            color:#DCE6F2; font-size:11px; font-weight:500; outline:none;
        }
        QPushButton[kind="text"] { padding:0px 7px; }
        QPushButton:hover { background:rgba(56,189,248,0.16); color:#F8FAFC; }
        QPushButton:pressed { background:rgba(56,189,248,0.26); }
        QPushButton:checked {
            background:rgba(56,189,248,0.22); border-color:rgba(56,189,248,0.55); color:#7DD3FC;
        }
        QPushButton:checked:hover { background:rgba(56,189,248,0.32); }
        QPushButton:disabled { color:rgba(148,163,184,0.40); }
        QLabel {
            color:#CBD5E1; background:transparent; border:none; padding:0px 2px; font-size:11px;
        }
        QSlider::groove:horizontal {
            height:4px; border-radius:2px; background:rgba(226,232,240,0.20);
        }
        QSlider::sub-page:horizontal { height:4px; border-radius:2px; background:#38BDF8; }
        QSlider::add-page:horizontal { height:4px; border-radius:2px; background:rgba(226,232,240,0.18); }
        QSlider::handle:horizontal {
            width:10px; height:10px; margin:-4px 0px; border-radius:6px;
            background:#F8FAFC; border:2px solid #38BDF8;
        }
        QSlider::handle:horizontal:hover { background:#FFFFFF; border-color:#7DD3FC; }
    """)

    root = QVBoxLayout(ui)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)
    root.addWidget(ui.canvas, 1)
    root.addWidget(ui.controls, 0)

    bar = QHBoxLayout(ui.controls)
    bar.setContentsMargins(8, 0, 8, 0)
    bar.setSpacing(5)
    bar.addWidget(ui.play)
    bar.addWidget(ui.slider, 1)
    bar.addWidget(ui.time)
    bar.addWidget(ui.mute)
    bar.addWidget(ui.cc)
    bar.addWidget(ui.full)


def paint_player(p, box, frame, caption, mode, title, position, playing, placement=(50,4)):
    r = QRectF(box)
    if r.width() <= 1.0 or r.height() <= 1.0:
        return
    p.save()
    try:
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform,
            True,
        )
        p.setClipRect(r)
        pos = float(position) if position is not None and math.isfinite(float(position)) else 0.0
        vis = r

        if mode == "video":
            p.fillRect(r, QColor("#070A0F"))
            if frame is not None and not frame.isNull() and frame.width() > 0 and frame.height() > 0:
                scale = min(r.width() / frame.width(), r.height() / frame.height())
                dw, dh = frame.width() * scale, frame.height() * scale
                vis = QRectF(r.left() + (r.width() - dw) * 0.5, r.top() + (r.height() - dh) * 0.5, dw, dh)
                p.drawImage(vis, frame)
            else:
                rad = max(11.0, min(18.0, min(r.width(), r.height()) * 0.09))
                arc_r = QRectF(r.center().x() - rad, r.center().y() - rad - 10.0, rad * 2.0, rad * 2.0)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(148, 163, 184, 52), 2.4))
                p.drawEllipse(arc_r)
                p.setPen(QPen(QColor("#38BDF8"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(arc_r, int(((-pos * 260.0) % 360.0) * 16), 105 * 16)
                lf = QFont("Microsoft YaHei UI")
                lf.setPixelSize(12)
                p.setFont(lf)
                p.setPen(QColor("#94A3B8"))
                p.drawText(QRectF(r.left() + 12.0, arc_r.bottom() + 8.0, r.width() - 24.0, 20.0), Qt.AlignmentFlag.AlignCenter, "正在加载画面…")
        elif mode == "audio":
            bg = QLinearGradient(r.topLeft(), r.bottomLeft())
            bg.setColorAt(0.0, QColor("#111926"))
            bg.setColorAt(1.0, QColor("#090D14"))
            p.fillRect(r, bg)
            has_cap = any(caption) if isinstance(caption,tuple) else bool((caption or "").strip())
            cy = r.top() + r.height() * (0.54 if has_cap else 0.46)
            glow = QRadialGradient(QPointF(r.center().x(), cy), max(r.width(), r.height()) * 0.42)
            glow.setColorAt(0.0, QColor(56, 189, 248, 34 if playing else 18))
            glow.setColorAt(1.0, QColor(56, 189, 248, 0))
            p.fillRect(r, glow)

            wave_w = min(r.width() * 0.78, 420.0)
            wave_h = max(24.0, min(r.height() * (0.34 if has_cap else 0.42), 106.0))
            n = max(21, min(43, int(wave_w // 8))) | 1
            step = wave_w / n
            bw = max(2.2, min(4.0, step * 0.52))
            p.setPen(QPen(QColor(56, 189, 248, 40), 1.0))
            p.drawLine(QPointF(r.center().x() - wave_w * 0.5, cy), QPointF(r.center().x() + wave_w * 0.5, cy))

            bar_grad = QLinearGradient(0.0, cy - wave_h * 0.5, 0.0, cy + wave_h * 0.5)
            alpha = 235 if playing else 138
            bar_grad.setColorAt(0.0, QColor(125, 211, 252, alpha))
            bar_grad.setColorAt(0.5, QColor(56, 189, 248, alpha))
            bar_grad.setColorAt(1.0, QColor(14, 165, 233, alpha))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_grad)
            phase = pos * 4.4
            x0 = r.center().x() - wave_w * 0.5
            for i in range(n):
                u = (i + 0.5) / n
                env = 0.24 + 0.76 * (math.sin(math.pi * u) ** 1.35)
                sig = 0.50 + 0.26 * math.sin(i * 0.65 - phase) + 0.16 * math.sin(i * 1.35 + phase * 1.4) + 0.08 * math.cos(i * 2.1 - phase * 0.7)
                sig = max(0.05, min(1.0, sig))
                amp = (0.18 + 0.82 * sig) if playing else (0.14 + 0.32 * sig)
                bh = max(4.0, wave_h * env * amp)
                bx = x0 + i * step + (step - bw) * 0.5
                p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bw, bh), bw * 0.5, bw * 0.5)

            if (title or "").strip():
                tf = QFont("Microsoft YaHei UI")
                tf.setPixelSize(max(11, min(14, int(r.height() * 0.08))))
                tf.setWeight(QFont.Weight.Medium)
                tfm = QFontMetricsF(tf)
                shown = tfm.elidedText(str(title).strip(), Qt.TextElideMode.ElideMiddle, max(40.0, r.width() - 28.0))
                ty = min(r.bottom() - tfm.height() - 8.0, cy + wave_h * 0.5 + max(8.0, r.height() * 0.06))
                p.setFont(tf)
                p.setPen(QColor("#D8E4F2"))
                p.drawText(QRectF(r.left() + 14.0, ty, r.width() - 28.0, tfm.height() + 2.0), Qt.AlignmentFlag.AlignCenter, shown)
        else:
            bg = QLinearGradient(r.topLeft(), r.bottomLeft())
            bg.setColorAt(0.0, QColor("#111824"))
            bg.setColorAt(1.0, QColor("#0A0E15"))
            p.fillRect(r, bg)
            inset = max(10.0, min(20.0, min(r.width(), r.height()) * 0.08))
            p.setBrush(QColor(255, 255, 255, 5))
            p.setPen(QPen(QColor(148, 163, 184, 52), 1.2, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r.adjusted(inset, inset, -inset, -inset), 12.0, 12.0)

            s = max(32.0, min(52.0, min(r.width(), r.height()) * 0.27))
            f1 = QFont("Microsoft YaHei UI")
            f1.setPixelSize(max(12, min(15, int(r.height() * 0.082))))
            f1.setWeight(QFont.Weight.DemiBold)
            f2 = QFont("Microsoft YaHei UI")
            f2.setPixelSize(max(10, min(12, int(r.height() * 0.068))))
            fm1, fm2 = QFontMetricsF(f1), QFontMetricsF(f2)
            gap1, gap2 = max(7.0, s * 0.22), max(3.0, r.height() * 0.02)
            top = r.center().y() - (s + gap1 + fm1.height() + gap2 + fm2.height()) * 0.5
            ir = QRectF(r.center().x() - s * 0.5, top, s, s)

            halo = QRadialGradient(ir.center(), s * 1.15)
            halo.setColorAt(0.0, QColor(56, 189, 248, 36))
            halo.setColorAt(1.0, QColor(56, 189, 248, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(ir.adjusted(-s * 0.6, -s * 0.6, s * 0.6, s * 0.6))

            badge = QLinearGradient(ir.topLeft(), ir.bottomRight())
            badge.setColorAt(0.0, QColor(56, 189, 248, 34))
            badge.setColorAt(1.0, QColor(14, 165, 233, 12))
            p.setBrush(badge)
            p.setPen(QPen(QColor(56, 189, 248, 118), 1.2))
            p.drawRoundedRect(ir, s * 0.28, s * 0.28)

            cx, cy = ir.center().x(), ir.center().y()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#7DD3FC"), max(1.6, s * 0.046), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(cx, cy + s * 0.09), QPointF(cx, cy - s * 0.18))
            chev = QPainterPath()
            chev.moveTo(cx - s * 0.13, cy - s * 0.06)
            chev.lineTo(cx, cy - s * 0.18)
            chev.lineTo(cx + s * 0.13, cy - s * 0.06)
            p.drawPath(chev)
            tray = QPainterPath()
            tray.moveTo(cx - s * 0.22, cy + s * 0.07)
            tray.lineTo(cx - s * 0.22, cy + s * 0.19)
            tray.lineTo(cx + s * 0.22, cy + s * 0.19)
            tray.lineTo(cx + s * 0.22, cy + s * 0.07)
            p.drawPath(tray)

            y1 = ir.bottom() + gap1
            p.setFont(f1)
            p.setPen(QColor("#E8F0F8"))
            p.drawText(QRectF(r.left() + 14.0, y1, r.width() - 28.0, fm1.height() + 2.0), Qt.AlignmentFlag.AlignCenter, "拖入视频或音频")
            p.setFont(f2)
            p.setPen(QColor("#8798B0"))
            p.drawText(QRectF(r.left() + 14.0, y1 + fm1.height() + gap2, r.width() - 28.0, fm2.height() + 2.0), Qt.AlignmentFlag.AlignCenter, "点击选择本地文件")

        _draw_caption(p, vis, caption, placement)
    finally:
        p.restore()


def setup_recorder(ui):
    ui.resize(620, 445)
    ui.setMinimumSize(500, 415)
    if not ui.windowTitle():
        ui.setWindowTitle("口播录稿")
    ui.setProperty("soloRecorder", True)
    ui.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    title = QLabel("口播录稿", ui)
    title.setProperty("role", "title")
    tip = QLabel("建议从头到尾录完，停顿和口误可以留着。", ui)
    tip.setProperty("role", "tip")
    tip.setWordWrap(True)
    mic_lbl = QLabel("麦克风", ui)
    mic_lbl.setProperty("role", "muted")

    ui.device.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    ui.device.setMinimumContentsLength(12)
    ui.device.setFixedHeight(30)
    ui.device.setMinimumWidth(148)
    ui.device.setMaximumWidth(230)
    ui.device.setCursor(Qt.CursorShape.PointingHandCursor)

    card = QFrame(ui)
    card.setProperty("role", "card")
    ui.clock.setProperty("role", "clock")
    ui.clock.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    ui.clock.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    ui.state.setProperty("role", "state")
    ui.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    ui.state.setWordWrap(True)
    ui.state.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    ui.meter.setMinimumHeight(92)
    ui.meter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    for btn, role, min_w in (
        (ui.start, "record", 104),
        (ui.finish, "secondary", 94),
        (ui.listen, "secondary", 72),
        (ui.keep, "subtle", 74),
        (ui.use, "primary", 92),
    ):
        btn.setProperty("role", role)
        btn.setFixedHeight(34)
        btn.setMinimumWidth(min_w)
        btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)

    privacy = QLabel("录音先存本机，点转成文字才会调用模型。", ui)
    privacy.setProperty("role", "privacy")
    privacy.setWordWrap(True)
    privacy.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    ui.setStyleSheet("""
        QWidget[soloRecorder="true"] { background:#FAF8F3; color:#1C2430; }
        QLabel { background:transparent; border:none; padding:0px; color:#1C2430; }
        QLabel[role="title"] { font-size:18px; font-weight:700; color:#141C27; }
        QLabel[role="tip"] { font-size:12px; color:#647082; }
        QLabel[role="muted"] { font-size:12px; color:#6E7887; }
        QLabel[role="clock"] { font-size:28px; font-weight:700; color:#111827; }
        QLabel[role="state"] { font-size:12px; font-weight:500; color:#475569; }
        QLabel[role="privacy"] { font-size:11.5px; color:#737E8F; }
        QFrame[role="card"] { background:#FFFFFF; border:1px solid #E7E1D5; border-radius:14px; }
        QComboBox {
            min-height:0px; max-height:30px; padding:0px 10px; border:1px solid #DDD6C8;
            border-radius:8px; background:#FFFFFF; color:#1E293B; font-size:12px;
        }
        QComboBox:hover, QComboBox:focus { border-color:#38BDF8; }
        QComboBox::drop-down { border:none; width:22px; background:transparent; }
        QComboBox QAbstractItemView {
            background:#FFFFFF; color:#1E293B; border:1px solid #DDD6C8;
            selection-background-color:#E0F2FE; selection-color:#0C4A6E;
        }
        QPushButton {
            min-height:0px; max-height:34px; padding:0px 14px; margin:0px;
            font-size:12.5px; font-weight:500; border-radius:8px; outline:none;
        }
        QPushButton[role="record"] {
            background:#DC2626; color:#FFFFFF; border:none; border-radius:17px;
            padding:0px 18px; font-weight:600;
        }
        QPushButton[role="record"]:hover { background:#B91C1C; }
        QPushButton[role="record"]:pressed { background:#991B1B; }
        QPushButton[role="secondary"] {
            background:#F4F0E8; color:#1E293B; border:1px solid #DDD5C7; border-radius:17px;
        }
        QPushButton[role="secondary"]:hover { background:#EAE4D7; }
        QPushButton[role="secondary"]:pressed { background:#E0D8C9; }
        QPushButton[role="subtle"] { background:#FFFFFF; color:#475569; border:1px solid #DDD6C8; }
        QPushButton[role="subtle"]:hover { background:#F4F0E8; color:#1E293B; }
        QPushButton[role="primary"] {
            background:#0284C7; color:#FFFFFF; border:none; padding:0px 16px; font-weight:600;
        }
        QPushButton[role="primary"]:hover { background:#0369A1; }
        QPushButton[role="primary"]:pressed { background:#075985; }
        QPushButton:disabled {
            background:#F2EEE6; color:#A8A29E; border:1px solid #E6E0D4;
        }
    """)

    root = QVBoxLayout(ui)
    root.setContentsMargins(20, 16, 20, 16)
    root.setSpacing(12)

    head = QVBoxLayout()
    head.setContentsMargins(0, 0, 0, 0)
    head.setSpacing(4)
    top_row = QHBoxLayout()
    top_row.setSpacing(8)
    top_row.addWidget(title)
    top_row.addStretch(1)
    top_row.addWidget(mic_lbl)
    top_row.addWidget(ui.device)
    head.addLayout(top_row)
    head.addWidget(tip)
    root.addLayout(head)

    card_lay = QVBoxLayout(card)
    card_lay.setContentsMargins(16, 14, 16, 14)
    card_lay.setSpacing(12)
    status_row = QHBoxLayout()
    status_row.setSpacing(12)
    status_row.addWidget(ui.clock, 0)
    status_row.addWidget(ui.state, 1)
    card_lay.addLayout(status_row)
    card_lay.addWidget(ui.meter, 1)

    rec_row = QHBoxLayout()
    rec_row.setSpacing(10)
    rec_row.addStretch(1)
    rec_row.addWidget(ui.start)
    rec_row.addWidget(ui.finish)
    rec_row.addWidget(ui.listen)
    rec_row.addStretch(1)
    card_lay.addLayout(rec_row)
    root.addWidget(card, 1)

    foot = QHBoxLayout()
    foot.setSpacing(8)
    foot.addWidget(privacy, 1)
    foot.addWidget(ui.keep)
    foot.addWidget(ui.use)
    root.addLayout(foot)


def paint_levels(p, box, values, recording, paused):
    r = QRectF(box)
    if r.width() <= 1.0 or r.height() <= 1.0:
        return
    p.save()
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setClipRect(r)
        is_live = bool(recording) and not bool(paused)
        is_paused = bool(paused)

        p.setBrush(QColor("#F7F4ED"))
        p.setPen(QPen(QColor("#F5B7C1" if is_live else "#E6DFD3"), 1.0))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10.0, 10.0)

        inner = r.adjusted(14.0, 14.0, -14.0, -14.0)
        if inner.width() <= 4.0 or inner.height() <= 4.0:
            return
        cy = inner.center().y()
        q_off = inner.height() * 0.25
        p.setPen(QPen(QColor(100, 116, 139, 26), 1.0))
        p.drawLine(QPointF(inner.left(), cy - q_off), QPointF(inner.right(), cy - q_off))
        p.drawLine(QPointF(inner.left(), cy + q_off), QPointF(inner.right(), cy + q_off))

        axis_color = QColor(100, 116, 139, 76) if is_paused else QColor(225, 29, 72, 48) if is_live else QColor(13, 148, 136, 48)
        axis_style = Qt.PenStyle.DashLine if is_paused else Qt.PenStyle.SolidLine
        p.setPen(QPen(axis_color, 1.0, axis_style))
        p.drawLine(QPointF(inner.left(), cy), QPointF(inner.right(), cy))

        vals = [max(0.0, min(1.0, float(v))) for v in (values or ())]
        if len(vals) < 64:
            vals = [0.0] * (64 - len(vals)) + vals
        n = len(vals)
        step = inner.width() / n
        bw = max(1.6, min(4.2, step * 0.56))
        max_h = max(6.0, inner.height() - 6.0)

        if is_live:
            c_main, c_peak, c_quiet = QColor("#E11D48"), QColor("#BE123C"), QColor("#E6C6CC")
        elif is_paused:
            c_main, c_peak, c_quiet = QColor("#94A3B8"), QColor("#64748B"), QColor("#D5DCE4")
        else:
            c_main, c_peak, c_quiet = QColor("#0D9488"), QColor("#0284C7"), QColor("#C6D8D6")

        p.setPen(Qt.PenStyle.NoPen)
        for i, v in enumerate(vals):
            lvl = math.pow(v, 0.68) if v > 0.004 else 0.0
            bh = 3.0 + lvl * (max_h - 3.0)
            bx = inner.left() + i * step + (step - bw) * 0.5
            rad = min(bw * 0.5, bh * 0.5)
            p.setBrush(c_quiet if v <= 0.004 else (c_peak if v > 0.85 else c_main))
            p.drawRoundedRect(QRectF(bx, cy - bh * 0.5, bw, bh), rad, rad)

        if is_live:
            p.setPen(QPen(QColor("#E11D48"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(inner.right() + 3.0, inner.top() + 4.0), QPointF(inner.right() + 3.0, inner.bottom() - 4.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#E11D48"))
            p.drawEllipse(QRectF(r.right() - 14.0, r.top() + 7.0, 6.5, 6.5))
        elif is_paused:
            p.setBrush(QColor("#64748B"))
            p.drawRoundedRect(QRectF(r.right() - 15.0, r.top() + 7.0, 2.3, 7.5), 1.0, 1.0)
            p.drawRoundedRect(QRectF(r.right() - 10.7, r.top() + 7.0, 2.3, 7.5), 1.0, 1.0)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#0D9488"), 1.5))
            p.drawEllipse(QRectF(r.right() - 14.0, r.top() + 7.0, 6.5, 6.5))
    finally:
        p.restore()
