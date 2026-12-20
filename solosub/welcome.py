"""Paint the final step and open the real workbench through its glass surface."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QAbstractButton, QApplication, QLayout, QWidget


def present(host, dialog, completed):
    """Keep the same native window, workspace and pending jobs during onboarding."""
    host.onboarding = dialog
    preferred = host.size()
    lower = host.minimumSize()
    constraint = host.host.sizeConstraint()
    host.host.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    host.open_shortcut.setEnabled(False)
    host.front.hide()
    dialog.setWindowFlags(Qt.WindowType.Widget)
    host.host.addWidget(dialog)
    if dialog.first:
        host.setMinimumSize(dialog.minimumSize())
        host.resize(dialog.size().boundedTo(preferred))
    dialog.show()

    def destination():
        if not dialog.first or host.isMaximized() or host.isFullScreen():
            return None
        zone = host.screen().availableGeometry().adjusted(10, 36, -10, -10)
        size = (
            host.size().expandedTo(preferred).boundedTo(zone.size()).expandedTo(lower)
        )
        end = QRect(host.geometry().topLeft(), size)
        end.moveCenter(host.geometry().center())
        end.moveLeft(max(zone.left(), min(end.left(), zone.right() - end.width() + 1)))
        end.moveTop(max(zone.top(), min(end.top(), zone.bottom() - end.height() + 1)))
        return end

    def expand():
        dialog.cover.play(host, destination())
        dialog.hide()
        host.front.show()
        host.host.activate()
        dialog.cover.raise_()

    def restore(_result):
        host.host.removeWidget(dialog)
        if dialog.cover.host is host:
            dialog.cover.hide()
            dialog.cover.deleteLater()
        else:
            end = destination()
            if end is not None:
                host.setGeometry(end)
        host.front.show()
        host.host.setSizeConstraint(constraint)
        host.setMinimumSize(lower)
        host.open_shortcut.setEnabled(True)
        host.onboarding = None
        dialog.expand = None
        completed(dialog.first)
        dialog.deleteLater()

    dialog.expand = expand
    dialog.finished.connect(restore)


def ease(value, start, end):
    t = min(1.0, max(0.0, (value - start) / (end - start)))
    return t * t * (3 - 2 * t)


def brush(a, b, colors):
    fill = QLinearGradient(a, b)
    for stop, color in colors:
        fill.setColorAt(stop, QColor(color))
    return fill


def rounded(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def light(p, x, y, radius, color):
    glow = QRadialGradient(QPointF(x, y), radius)
    tint = QColor(color)
    glow.setColorAt(0, tint)
    tint.setAlpha(0)
    glow.setColorAt(1, tint)
    p.fillRect(QRectF(x - radius, y - radius, radius * 2, radius * 2), glow)


def texture(width, height):
    """Draw the two curving wave fronts once at the target display resolution."""
    image = QPixmap(width, height)
    image.fill(QColor("#eff5ff"))
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(width / 760, height / 600)
    light(p, 75, 195, 420, "#9eecea")
    light(p, 690, 190, 460, "#c8caff")
    light(p, 405, -50, 340, "#ffffff")
    light(p, 230, 490, 330, "#b7d8ff")
    light(p, 665, 480, 430, "#dacfff")
    light(p, 355, 635, 285, "#fcffff")
    paths = [
        ((-30, 216), (135, 66, 267, 476, 507, 276), (650, 152, 729, 107, 790, 167)),
        ((-30, 283), (135, 15, 336, 547, 570, 247), (659, 128, 741, 199, 790, 157)),
        ((-30, 373), (180, 483, 336, 90, 566, 301), (673, 398, 730, 432, 790, 406)),
        ((-30, 415), (179, 353, 252, 169, 508, 311), (668, 399, 726, 559, 790, 406)),
    ]

    def contour(first, second, amount):
        values = [
            a + (b - a) * amount
            for a, b in zip(sum(paths[first], ()), sum(paths[second], ()), strict=True)
        ]
        result = QPainterPath(QPointF(*values[:2]))
        result.cubicTo(*values[2:8])
        result.cubicTo(*values[8:])
        return result

    sweep = brush(
        QPointF(0, 0),
        QPointF(760, 0),
        [(0, "#1dcdd2"), (0.30, "#328dff"), (0.64, "#5560fa"), (1, "#9762f8")],
    )
    # Low, broad colour wash. Thin contour lines bring curved edges into focus.
    for first, second in [(0, 1), (2, 3)]:
        # Tint a single alpha mask so low-opacity layers don't produce colour bands.
        mask = QPixmap(width, height)
        mask.fill(Qt.transparent)
        m = QPainter(mask)
        m.setRenderHint(QPainter.Antialiasing)
        m.scale(width / 760, height / 600)
        centre = contour(first, second, 0.35)
        for i in range(36):
            t = i / 35
            m.setOpacity(0.005 + 0.045 * (1 - t))
            m.strokePath(centre, QPen(QColor("#ffffff"), 300 * t + 6))
        m.setCompositionMode(QPainter.CompositionMode_SourceIn)
        m.setOpacity(1)
        m.fillRect(QRectF(0, 0, 760, 600), sweep)
        m.end()
        p.setOpacity(1)
        p.drawPixmap(0, 0, 760, 600, mask)
        p.setOpacity(0.16)
        wave = contour(first, second, 0)
        wave.connectPath(contour(first, second, 1).toReversed())
        wave.closeSubpath()
        p.fillPath(wave, sweep)
        for i in range(36):
            t = i / 35
            p.setOpacity(0.053 + 0.36 * (1 - t) ** 4)
            p.strokePath(
                contour(first, second, t * 1.8 - 0.23), QPen(QColor("#ffffff"), 0.95)
            )
        p.setOpacity(0.70)
        p.strokePath(contour(first, second, 0.03), QPen(QColor("#ffffff"), 1.6))
    p.setOpacity(1)
    light(p, 310, 303, 147, "#a3faffff")
    light(p, 290, 510, 275, "#96f8fcff")
    light(p, 688, 150, 193, "#52f5efff")
    p.end()
    return image


class GlassButton(QAbstractButton):
    """A real focusable hit target. The backing canvas supplies its glass material."""

    def __init__(self, parent, text):
        super().__init__(parent)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pressed.connect(parent.update)
        self.released.connect(parent.update)

    def hitButton(self, pos):
        return rounded(QRectF(self.rect()), self.height() / 2).contains(QPointF(pos))

    def paintEvent(self, event):
        pass

    def enterEvent(self, event):
        self.parentWidget().hover(self, 1)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.parentWidget().hover(self, 0)
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)


class Welcome(QWidget):
    """A glass button which grows into an aperture onto the live UI behind it."""

    launch = Signal()
    back = Signal()
    finished = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("welcomeSurface")
        self.start = GlassButton(self, "开始享受")
        self.start.clicked.connect(self.launch)
        self.previous = GlassButton(self, "返回本地模型")
        self.previous.setToolTip("上一步")
        self.previous.clicked.connect(self.back)
        self.previous.setGeometry(22, 20, 40, 40)
        self._progress = self._hover = 0.0
        self._background = None
        self._glass = None
        self._over = QVariantAnimation(self)
        self._over.setDuration(160)
        self._over.valueChanged.connect(self.set_hover)
        self.timeline = QVariantAnimation(self)
        self.timeline.setStartValue(0.0)
        self.timeline.setEndValue(1.0)
        self.timeline.setDuration(880)
        self.timeline.valueChanged.connect(self.frame)
        self.timeline.finished.connect(self.finished)
        self.host = None
        self.grow = False

    def set_hover(self, amount):
        self._hover = amount
        self.update()

    def hover(self, button, amount):
        if self.playing:
            return
        if button is self.start:
            self._over.stop()
            self._over.setStartValue(self._hover)
            self._over.setEndValue(float(amount))
            self._over.start()
        self.update()

    @property
    def playing(self):
        return self.timeline.state() == QVariantAnimation.State.Running

    def resizeEvent(self, event):
        w = min(358, self.width() - 56)
        h = min(114, round(w * 0.32))
        self.start.setGeometry((self.width() - w) // 2, (self.height() - h) // 2, w, h)
        super().resizeEvent(event)

    def play(self, host=None, destination=None):
        if self.playing:
            return
        self._over.stop()
        self.host = host
        self.grow = (
            host is not None
            and destination is not None
            and not (host.isMaximized() or host.isFullScreen())
        )
        if self.grow:
            self._source = QRectF(host.geometry())
            self._target = QRectF(destination)
        if host is not None:
            self.setParent(host)
            self.setGeometry(host.rect())
            self.show()
            self.raise_()
        self.start.setEnabled(False)
        self.previous.setEnabled(False)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.timeline.start()

    def frame(self, value):
        self._progress = value
        if self.grow and not (self.host.isMaximized() or self.host.isFullScreen()):
            fraction = ease(value, 0.19, 0.85)
            a, b = self._source, self._target
            rect = QRectF(
                a.topLeft() + (b.topLeft() - a.topLeft()) * fraction,
                a.size() + (b.size() - a.size()) * fraction,
            )
            self.host.setGeometry(rect.toRect())
        if self.host is not None:
            self.setGeometry(self.host.rect())
        elif (
            QApplication.platformName() != "offscreen"
            and self.window().windowHandle() is not None
        ):
            self.window().setWindowOpacity(1 - ease(value, 0.47, 0.95))
        self.update()

    def paintEvent(self, event):
        if self.width() < 2 or self.height() < 2:
            return
        t = self._progress
        dpr = self.devicePixelRatioF()
        size = self.size() * dpr
        if self._background is None or (
            not self.playing and self._background.size() != size
        ):
            self._background = texture(size.width(), size.height())
            # A softened copy refracts the moving colour behind the button.
            tiny = self._background.scaled(
                35, 29, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
            )
            self._glass = tiny.scaled(
                size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
            )
        full = QRectF(self.rect())
        p = QPainter(self)
        p.setRenderHints(
            QPainter.Antialiasing
            | QPainter.TextAntialiasing
            | QPainter.SmoothPixmapTransform
        )
        press = (
            float(self.start.isDown()) if not self.playing else 1 - ease(t, 0.055, 0.17)
        )
        advance = ease(t, 0.085, 0.80)
        target = self.start.geometry()
        width = target.width() * (1 + 0.025 * self._hover - 0.05 * press)
        height = target.height() * (1 + 0.04 * self._hover - 0.065 * press)
        width += (self.width() + 36 - width) * advance
        height += (self.height() + 36 - height) * ease(t, 0.115, 0.85)
        pane = QRectF(0, 0, width, height)
        pane.moveCenter(full.center() + QPointF(0, 2 * press - self._hover * 3))
        radius = min(height / 2, 59 + 21 * advance) * (1 - ease(t, 0.56, 0.9))
        shape = rounded(pane, radius)
        reveal = ease(t, 0.33, 0.85) if self.host is not None else 0
        if reveal:
            p.save()
            outside = QPainterPath()
            outside.addRect(full)
            outside.addPath(shape)
            p.setClipPath(outside)
            p.drawPixmap(self.rect(), self._background)
            p.restore()
            p.save()
            p.setClipPath(shape)
            p.setOpacity(1 - reveal)
            p.drawPixmap(self.rect(), self._background)
            p.restore()
        else:
            p.drawPixmap(self.rect(), self._background)
        if t < 0.18:
            self.paint_back(p, 1 - ease(t, 0, 0.15))
        if reveal < 1:
            self.paint_glass(p, pane, shape, radius, reveal)
        if t < 0.32:
            self.paint_label(p, pane, 1 - ease(t, 0.1, 0.28), press)
        p.end()

    def paint_back(self, p, fade):
        p.save()
        p.setOpacity(fade)
        box = QRectF(self.previous.geometry())
        p.setPen(QPen(QColor(255, 255, 255, 182), 1.2))
        p.setBrush(QColor(255, 255, 255, 200 if self.previous.underMouse() else 116))
        p.drawEllipse(box.adjusted(1, 1, -1, -1))
        p.translate(box.center())
        p.setPen(QPen(QColor("#344868"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(2, -6), QPointF(-4, 0), QPointF(2, 6)])
        p.restore()

    def paint_glass(self, p, rect, shape, radius, reveal):
        p.save()
        fade = 1 - reveal
        shadow = rect.translated(0, 14 + self._hover * 3)
        for i in range(24):
            pad = i * 1.25
            p.fillPath(
                rounded(shadow.adjusted(-pad, -pad * 0.72, pad, pad), radius + pad),
                QColor(28, 48, 134, round(fade * (1 - i / 24) * 4)),
            )
        p.setClipPath(shape)
        p.setOpacity(fade * 0.70)
        p.drawPixmap(self.rect(), self._glass)
        p.setOpacity(fade)
        film = brush(
            rect.topLeft(),
            rect.bottomLeft(),
            [
                (0, "#d7ffffff"),
                (0.09, "#b3ffffff"),
                (0.56, "#76faffff"),
                (0.89, "#92f3f9ff"),
                (1, "#cdffffff"),
            ],
        )
        p.fillPath(shape, film)
        light(p, rect.right() - 15, rect.bottom(), 103, "#74ffffff")
        light(
            p, rect.left() + 45 + self._hover * 135, rect.top() - 10, 134, "#9cffffff"
        )
        p.restore()
        p.save()
        p.setOpacity(fade)
        rim = brush(
            rect.topLeft(),
            rect.bottomRight(),
            [(0, "#ffffff"), (0.3, "#71ffffff"), (0.73, "#fdffffff"), (1, "#91ffffff")],
        )
        p.strokePath(shape, QPen(rim, 2.0))
        p.strokePath(
            rounded(rect.adjusted(3, 3, -3, -3), max(0, radius - 3)),
            QPen(QColor(255, 255, 255, 90), 1),
        )
        p.restore()

    def paint_label(self, p, rect, fade, press):
        p.save()
        p.translate(rect.center())
        p.setOpacity(fade)
        factor = 1.0 - 0.042 * press + self._hover * 0.015
        p.scale(factor, factor)
        face = QFont("Microsoft YaHei UI")
        face.setPixelSize(32)
        face.setWeight(QFont.Weight.DemiBold)
        face.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3)
        p.setFont(face)
        p.setPen(QColor("#142b50"))
        p.drawText(QRectF(-112, -32, 168, 64), Qt.AlignCenter, self.start.text())
        p.translate(78 + 5 * self._hover + 26 * (1 - fade), 0)
        p.setPen(QPen(QColor(255, 255, 255, 194), 1.3))
        p.setBrush(QColor(255, 255, 255, 130))
        p.drawEllipse(QPointF(), 22, 22)
        p.setPen(QPen(QColor("#203e75"), 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(-8, 0), QPointF(8, 0))
        p.drawPolyline([QPointF(1, -7), QPointF(8, 0), QPointF(1, 7)])
        p.restore()
