"""Small native controls used by the desktop queue and its preferences."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
)

from .hoist import NO, A, C, P, R, font, graphic, icon, pen, text

STYLE = """
QWidget { font: 14px "Microsoft YaHei UI"; color:#172f31; }
QWidget#paper,QDialog {background:#fff;}
QWidget#rail {background:#f2f6f5;border-right:1px solid #e1eae7;}
QWidget#top {background:white;border-bottom:1px solid #e3ebe9;}
QFrame#rule {background:#e3ebe9;border:0;max-height:1px}
QLabel {background:transparent;border:0;}
QLabel#muted {font-size:12px;color:#627774}
QLabel#caption {font-size:13px;color:#425a58;font-weight:600}
QLabel#h1 {font-size:21px;font-weight:bold; color:#112e30;}
QLabel#h2 {font-size:16px;font-weight:bold;color:#173836;}
QLabel#brand {font: 700 23px "Segoe UI";color:#0c3532}
QLabel#sub {font-size:13px;color:#66817c;}
QLabel#tag {font-size:12px;font-weight:bold;color:#226454;background:#dceee7;border-radius:9px;padding:1px 7px;}
QLabel#ready {font-size:12px; color:#128168}
QLabel#pending {font-size:12px;color:#99602c}
QToolTip {color:#fff;background-color:#133d39;border:0;padding:6px}
QLineEdit,QComboBox,QPlainTextEdit {background:#fbfcfc;border:1px solid #d7e1de;border-radius:9px;padding:8px 11px;selection-background-color:#c3efe1;selection-color:#143431;}
QLineEdit:hover,QComboBox:hover,QPlainTextEdit:hover {border:1px solid #9abbb2;}
QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus {border:1px solid #05a583;background:#fafffd;}
QLineEdit:disabled,QComboBox:disabled,QPlainTextEdit:disabled {background:#f6f8f7;color:#607773;}
QComboBox {padding-right:30px}
QComboBox::drop-down{border:none;width:26px}
QComboBox::down-arrow{image:none}
QComboBox QAbstractItemView{background:white;border:1px solid #d6e3df;outline:none;selection-background-color:#dbf5ec;selection-color:#114639;padding:4px;}
QComboBox QAbstractItemView::item{min-height:30px;}
QPushButton {background:white;color:#244a44;border:1px solid #d4e1dc;border-radius:9px; padding:6px 12px; font-size:13px;font-weight:500;}
QPushButton:hover {background:#f0fbf6;border:1px solid #96c9b9;color:#006754;}
QPushButton:pressed{background:#d7eee9;}
QPushButton:focus {border:1px solid #19b193;}
QPushButton:disabled {border-color:#e3e9e7;color:#97aaa6;background:#f4f7f6;}
QPushButton#primary{background:#007c68;color:#fff;border:1px solid #007764;border-radius:11px;font-size:15px;font-weight:bold;padding:8px 20px;}
QPushButton#primary:hover{background:#006854;border-color:#006854;}
QPushButton#primary:pressed{background:#005343;}
QPushButton#primary:disabled{background:#a4c9c0;color:white;border-color:#a4c9c0;}
QPushButton#quiet{background:transparent;border:1px solid transparent;padding:4px 6px;color:#416860;}
QPushButton#quiet:hover{background:#e0eeea;color:#115044;}
QPushButton#quiet:disabled{color:#a1b2b0;}
QPushButton#link{background:transparent;border:0;padding:3px;color:#007d65;font-weight:600;}
QPushButton#link:hover{color:#004e41}
QCheckBox{spacing:8px;font-size:13px;}
QListWidget {outline:none;background:transparent;border:0;}
QListWidget::item {border:0;background:transparent;}
QScrollBar:vertical{border:0;background:transparent;width:7px;margin:0px;}
QScrollBar::handle:vertical{border-radius:3px;background:#bbd2cd;min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none}
"""


def row(spacing=10):
    w = QHBoxLayout()
    w.setSpacing(spacing)
    w.setContentsMargins(0, 0, 0, 0)
    return w


def stack(parent, margins=(0, 0, 0, 0), gap=10):
    w = QVBoxLayout(parent)
    w.setContentsMargins(*margins)
    w.setSpacing(gap)
    return w


def label(t, kind="muted"):
    w = QLabel(t)
    w.setObjectName(kind)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def button(t, art="", style="", tip=""):
    w = QPushButton(t)
    w.setObjectName(style)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    if art:
        w.setIcon(icon(art, "#ffffff" if style == "primary" else "#146e5c"))
        w.setIconSize(QSize(18, 18))
    if tip:
        w.setToolTip(tip)
    w.setAutoDefault(False)
    w.setMinimumHeight(32 if style != "primary" else 46)
    return w


def rule():
    f = QFrame()
    f.setObjectName("rule")
    f.setFixedHeight(1)
    return f


def trim(lab):
    lab.setMinimumWidth(0)
    lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return lab


class GapControl(QFrame):
    """The same, reversible end-time preference in setup and export."""

    changed = Signal()

    def __init__(self, ms):
        super().__init__()
        from ..interchange import DEFAULT_GAP_MS, MAX_GAP_MS
        layout = row(10)
        self.setLayout(layout)
        self.toggle = QCheckBox("连贯 · 字幕延长")
        self.spin = QSpinBox()
        self.spin.setAccessibleName("允许补齐的最大间隙，毫秒")
        self.spin.setRange(1, MAX_GAP_MS)
        self.spin.setSingleStep(50)
        self.spin.setSuffix(" 毫秒")
        self.spin.setMinimumWidth(116)
        self.spin.setMinimumHeight(31)
        self.spin.setStyleSheet(
            "QSpinBox {background:white;color:#122343;border:1px solid #d3dded;"
            "border-radius:7px;padding-left:9px;} QSpinBox:focus {border-color:#3e76ef;}"
            "QSpinBox:disabled {color:#8493ac;background:#f3f6fc;}"
        )
        self.setToolTip("空隙不超过此值时，前一句保留到下一句出现。不会移动下一句或改变口播。")
        layout.addWidget(self.toggle)
        layout.addWidget(self.spin)
        self.toggle.toggled.connect(self.spin.setEnabled)
        self.toggle.toggled.connect(self.changed)
        self.spin.valueChanged.connect(self.changed)
        self.default = DEFAULT_GAP_MS
        self.setValue(ms)

    def value(self):
        return self.spin.value() if self.toggle.isChecked() else 0

    def setValue(self, ms):
        self.spin.setValue(ms or self.default)
        self.toggle.setChecked(bool(ms))
        self.spin.setEnabled(bool(ms))


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.arrow = graphic("chevron", "#627d77", 16)
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMaxVisibleItems(12)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        p = QPainter(self)
        p.drawPixmap(self.width() - 27, (self.height() - 16) // 2, self.arrow)
        p.end()

    def wheelEvent(self, ev):
        ev.ignore()


class Switch(QCheckBox):
    def __init__(self, txt):
        super().__init__(txt)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(110, 28)
        self.setAccessibleName(txt)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def sizeHint(self):
        return QSize(52 + QFontMetrics(font(13)).horizontalAdvance(self.text()), 28)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = self.width() - 38
        y = self.height() / 2
        text(
            p,
            R(0, 0, x - 8, self.height()),
            self.text(),
            "#34425B" if self.property("opus") else "#355550",
            13,
            False,
            A.AlignRight,
        )
        p.setPen(NO)
        on, off, muted = (
            ("#3069F8", "#A6B2CA", "#C7D0E2")
            if self.property("opus") else ("#00866e", "#a2b5b1", "#bed5cf")
        )
        p.setBrush(C((on if self.isChecked() else off) if self.isEnabled() else muted))
        p.drawRoundedRect(R(x, y - 10, 36, 20), 10, 10)
        p.setBrush(C("white"))
        p.drawEllipse(P(x + (26 if self.isChecked() else 10), y), 7, 7)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(pen("#6A99FF" if self.property("opus") else "#5ec8b0"))
            p.drawRoundedRect(R(x - 2, y - 12, 40, 24), 12, 12)
        p.end()
