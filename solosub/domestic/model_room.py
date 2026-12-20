"""Live, local model dashboard and independent text conversations."""

from __future__ import annotations

import json
import math
import re
import time
from functools import partial
from html import escape
from threading import Thread

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..live import LABELS, clean
from ..project_session import tokens
from ..usage_display import compact_count, elapsed_time
from . import attachments, model_chat

BLUE = "#2867ed"
ROLES = ("seed", "omni", "text", "clock", "analysis", "web")
NAMES = {"Doubao": "豆包", "Qwen": "千问", "MiMo": "小米", "Local": "本地"}
SHEET = """
#modelRoom,#modelRoom QWidget{color:#182438;background:#f2f4f7;font:14px "Microsoft YaHei UI";}
#modelRoom QLabel{background:transparent}
#modelRoom QLabel#small{font-size:13px;color:#64748b}
#modelRoom QLabel#heading{font-size:17px;font-weight:700;color:#215cca}
#modelRoom QPushButton,#modelRoom QComboBox{background:white;border:1px solid #d9e2ef;border-radius:8px;color:#314767;padding:7px 13px;}
#modelRoom QPushButton:hover,#modelRoom QComboBox:hover{background:#f5f9ff;border-color:#8cb0f4;color:#1253d1}
#modelRoom QPushButton:checked{background:#e3edff;color:#1356cf;font-weight:600;border-color:#b3cdfb}
#modelRoom QPushButton#primary{background:#316ef4;color:white;border-color:#316ef4;font-weight:600;padding:10px 21px}
#modelRoom QPushButton#primary:hover{background:#1658da}
#modelRoom QPushButton:disabled{color:#8b9bb1;background:#f0f3f9;border-color:#e3e9f1}
#modelRoom QComboBox QAbstractItemView{background:white;color:#203858;selection-color:#155dd4;selection-background-color:#e5efff}
#modelRoom QScrollArea{border:0;background:transparent}
#modelRoom QTextBrowser,#modelRoom QListWidget,#modelRoom QFrame#writer{border:1px solid #dee5ed;border-radius:13px;background:white;padding:6px}
#modelRoom QTextBrowser QWidget,#modelRoom QListWidget QWidget,#modelRoom #writer QWidget{background:transparent}
#modelRoom QListWidget::item{padding:10px 8px;border-radius:8px;color:#394b63}
#modelRoom QListWidget::item:hover{background:#f2f6fc}
#modelRoom QListWidget::item:selected{background:#e8f0ff;color:#145acb}
#modelRoom QPlainTextEdit{border:none;color:#11223b;selection-background-color:#326ee4;selection-color:white}
#modelRoom #writer QPushButton{background:#edf3ff;color:#195acd;border:none;padding:8px 10px;}
#modelRoom #writer QPushButton#primary{background:#326ff6;color:white;border:none;padding:10px 22px}
#modelRoom #writer QPushButton#primary:disabled{background:#e0eafa;color:#7890b3}
#modelRoom #writer QPushButton:hover{background:#dbe9ff}
#modelRoom QScrollBar:vertical{width:8px;background:transparent}
#modelRoom QScrollBar::handle:vertical{border-radius:4px;background:#c3d2e6;min-height:38px}
#modelRoom QScrollBar::add-line:vertical,#modelRoom QScrollBar::sub-line:vertical{height:0}
#modelRoom QScrollBar::add-page:vertical,#modelRoom QScrollBar::sub-page:vertical{background:none}
#modelRoom QCheckBox{color:#435470;font-size:13px}
"""


def _font(size, bold=False, mono=False):
    f = QFont("Cascadia Mono" if mono else "Microsoft YaHei UI")
    f.setPixelSize(size)
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    return f


def _text(p, x, y, width, value, size=13, color="#617189", bold=False, mono=False):
    f = _font(size, bold, mono)
    p.setFont(f)
    p.setPen(QColor(color))
    r = QRectF(x, y, max(0, width), size + 9)
    p.drawText(
        r,
        Qt.AlignLeft | Qt.AlignVCenter,
        QFontMetrics(f).elidedText(str(value), Qt.ElideRight, max(1, int(width))),
    )


def _glow(p, point, radius, color, alpha):
    tint = QColor(color)
    tint.setAlpha(alpha)
    grad = QRadialGradient(point, radius)
    grad.setColorAt(0, tint)
    tint.setAlpha(0)
    grad.setColorAt(1, tint)
    p.fillRect(
        QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius), grad
    )


def _stamp(s):
    return f"{int(s) // 60:02d}:{int(s) % 60:02d}"


def _label(s, role=""):
    item = QLabel()
    item.setTextFormat(Qt.PlainText)
    item.setText(s)
    item.setObjectName(role)
    return item


def _button(label, action, primary=False):
    btn = QPushButton(label)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setAutoDefault(False)
    if primary:
        btn.setObjectName("primary")
    btn.clicked.connect(lambda _checked=False: action())
    return btn


def _box(widget=None, vertical=True, spacing=12):
    lay = (QVBoxLayout if vertical else QHBoxLayout)(widget)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    return lay


def _readable(text):
    if text.startswith(("[", "{")):
        try:
            return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except (ValueError, RecursionError):
            pass
    return text


def short_output(turn):
    value = clean(turn.answer)
    if not value:
        return ""
    if value.strip().startswith("{") and not turn.active:
        try:
            doc = json.loads(value)
            if isinstance(doc, dict):
                edits = doc.get("edits") or doc.get("items") or doc.get("terms")
                if isinstance(edits, list) and edits:
                    value = "\n".join(
                        "  ".join(s for s in item if isinstance(s, str))
                        for item in edits[-3:]
                        if isinstance(item, list)
                    )
        except (ValueError, RecursionError):
            pass
    return re.sub(r"\s+", " ", value).strip()[-280:]


def exact_usage(t, settings):
    parts = []
    if t and settings["tokens"]:
        for title, actual, estimate in (
            ("输入", t.input_tokens, t.estimated_input),
            (
                "输出",
                t.output_tokens,
                t.estimated_output
                if not t.active
                else tokens(t.answer) + math.ceil(t.thought_units / 18),
            ),
        ):
            if actual is not None:
                parts.append(f"{title} {actual:,} token")
            elif estimate:
                parts.append(f"估算{title} {estimate:,} token")
    if t and settings["compression"] and t.compressed[0] > t.compressed[1]:
        parts.append(f"估算历史 {t.compressed[0]:,} → {t.compressed[1]:,} token")
    if settings["context"]:
        parts.append(f"本地预算 {settings['limit']:,} token")
    return "\n".join(parts)


def measurements(t, cfg):
    if not t:
        return []
    items = []
    if cfg["time"] and (not t.cached or t.elapsed):
        now = t.started + t.elapsed if t.elapsed is not None else time.monotonic()
        if t.thought_begin is not None:
            seconds = max(0, (t.answer_begin or now) - t.thought_begin)
            items.append("思考 " + elapsed_time(seconds))
        else:
            items.append(
                ("等待 " if t.active and not t.answer else "耗时 ")
                + elapsed_time(now - t.started)
            )
    actual = t.input_tokens is not None
    inc = t.input_tokens if actual else t.estimated_input
    out = (
        t.output_tokens
        if t.output_tokens is not None
        else (
            tokens(t.answer) + math.ceil(t.thought_units / 18)
            if t.active
            else t.estimated_output
        )
    )
    if cfg["tokens"]:
        if actual or inc:
            items.append(
                ("文本输入 " if t.media and not actual else "输入 ")
                + ("" if actual else "≈")
                + compact_count(inc)
            )
        if t.output_tokens is not None or out:
            items.append(
                "输出 "
                + ("" if t.output_tokens is not None else "≈")
                + compact_count(out)
            )
    if cfg["context"]:
        if inc and not (t.media and not actual):
            items.append(f"本地预算 ≈{(inc + out) * 100 / cfg['limit']:.1f}%")
    if cfg["compression"] and not t.cached:
        pre, post = t.compressed
        if pre > post:
            items.append(f"已压缩 ≈{compact_count(pre)}→{compact_count(post)}")
        elif pre:
            items.append("未压缩")
        else:
            items.append("无项目历史")
    return items


class Banner(QWidget):
    def __init__(self, title):
        super().__init__()
        self.title = clean(title)
        self.setFixedHeight(70)
        self.is_live = False
        self.summary = "等待开始"

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        _text(p, 2, 0, w * 0.64, "模型动态", 23, "#142038", True)
        _text(p, 3, 36, w * 0.60, self.title, 14, "#596b86")
        phase = time.monotonic() * 1.5 if self.is_live else 0.9
        for n in range(12):
            path = QPainterPath()
            for i in range(0, 251, 2):
                t = i / 250
                y = 33 + (8 + math.sin(7 * t + phase) * 5) * math.sin(
                    13 * t + phase + n * 0.16
                ) * math.sin(t * math.pi)
                if i == 0:
                    path.moveTo(w - 390 + i, y)
                else:
                    path.lineTo(w - 390 + i, y)
            p.setPen(QPen(QColor(56, 116, 248, 94 - n * 5), 1.3))
            p.drawPath(path)
        p.setBrush(QColor("#e1ecff"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(w - 132, 15, 130, 34), 17, 17)
        p.setBrush(QColor(BLUE))
        p.drawEllipse(QPointF(w - 112, 32), 4, 4)
        _text(p, w - 99, 21, 94, self.summary, 13, "#1358d6", True)
        p.end()


class TranscriptView(QTextBrowser):
    """Stay at the live edge on resize without pulling a scrolling reader back."""

    def resizeEvent(self, event):
        bar = self.verticalScrollBar()
        pinned = bar.maximum() - bar.value() <= 2
        super().resizeEvent(event)
        if pinned:
            bar.setValue(bar.maximum())

    def render(self, html, size, *, follow):
        bar = self.verticalScrollBar()
        old = bar.value()
        self.setHtml(html)
        doc = self.document()
        frame = doc.rootFrame()
        fmt = frame.frameFormat()
        # CSS margins on the final QTextBlock can be lost below a long table.
        fmt.setBottomMargin(max(24, size + 6))
        frame.setFrameFormat(fmt)
        # Force layout before reading maximum; it can change when the scrollbar
        # appears or the text wraps after a font-size adjustment.
        doc.documentLayout().documentSize()
        bar.setValue(bar.maximum() if follow else min(old, bar.maximum()))


class ModelTile(QAbstractButton):
    def __init__(self, route, roles, index, settings, feed=None):
        super().__init__()
        self.feed = feed
        self.route, self.roles, self.settings = route, roles, settings
        self.caption = NAMES.get(route.vendor, route.name)
        self.title = " · ".join(dict.fromkeys(LABELS.get(r, r) for r in roles))
        self.tone = BLUE
        self.events = []
        self.zoom = 1.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(self.caption + " " + route.model + "，查看对话")
        self.setToolTip(route.model + "  ·  点击打开完整对话")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        outer = QRectF(1, 1, w - 2, h - 2)
        path = QPainterPath()
        path.addRoundedRect(outer, 15, 15)
        p.setClipPath(path)
        active = [t for t in self.events if t.active]
        t = (active or self.events or [None])[-1]
        hot = bool(active)
        p.fillPath(path, QColor("white"))
        color = BLUE if hot else "#869bb8"
        _glow(p, QPointF(w * 0.91, 0), w * 0.58, "#468bfe", 33 if hot else 13)
        title = self.caption + "    " + self.title
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(20, 18, 4, 19), 2, 2)
        _text(p, 34, 12, w - 152, title, 16, BLUE if hot else "#253d5d", True)
        model = t.model_label if t else "配置  " + self.route.model
        _text(p, 20, 39, w - 46, model, 13, BLUE if hot else "#627894")
        state = "已配置" if not t else t.state
        if len(active) > 1:
            state = f"{len(active)} 路并行"
        p.setBrush(QColor("#dfebff" if hot else "#eff3f8"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(w - 117, 14, 99, 29), 14, 14)
        for i in range(4):
            hh = 5 + 10 * abs(math.sin(time.monotonic() * 6 - i * 0.9)) if hot else 4
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(w - 105 + 4 * i, 28 - hh / 2, 2.5, hh), 1.2, 1.2)
        _text(p, w - 83, 18, 68, state, 12, "#1857cf" if hot else "#687f99", True)
        status = measurements(t, self.settings)
        line = "     ".join(status)
        fm = QFontMetrics(_font(13))
        two = fm.horizontalAdvance(line) > w - 37
        foot = (58 if two else 37) if status else 6
        size = max(16, round(18 * self.zoom))
        f = _font(size)
        p.setFont(f)
        val = short_output(t) if t and t.answer else ""
        if t and t.active and not val and self.feed:
            val = " ".join(self.feed.reasoning(t).split())[-280:]
        if t and not val:
            val = "正在思考…" if t.thought_begin is not None and hot else t.state
        if not t:
            val = ""
        p.setPen(QColor("#192943" if t and t.answer else "#6881ae"))
        rect = QRectF(20, 72, w - 40, max(0, h - foot - 83))
        fm = QFontMetrics(f)
        count = max(1, int(rect.height() / fm.lineSpacing()))
        val = fm.elidedText(val, Qt.ElideLeft, int(max(20, rect.width() - 10) * count))
        p.drawText(rect, Qt.TextWrapAnywhere | Qt.AlignTop, val)
        if status:
            p.setPen(QColor("#e7edf8"))
            p.drawLine(19, h - foot, w - 19, h - foot)
            if two:
                _text(
                    p, 20, h - foot + 6, w - 40, "     ".join(status[:3]), 13, "#526987"
                )
                _text(
                    p,
                    20,
                    h - foot + 28,
                    w - 40,
                    "     ".join(status[3:]),
                    13,
                    "#526987",
                )
            else:
                _text(p, 20, h - foot + 7, w - 40, line, 13, "#526987")
        p.setClipping(False)
        p.setPen(
            QPen(
                QColor(color if hot or self.underMouse() else "#dce3ec"),
                1.6 if hot else 1,
            )
        )
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


class TileDeck(QWidget):
    """Animate physical rectangles so a second worker doesn't snap the first card."""

    def __init__(self):
        super().__init__()
        self.active = []
        self.animation = None
        self.setMinimumHeight(390)

    def arrange(self, tiles, animate=True):
        before = self.active
        changed = before != tiles
        self.active = list(tiles)
        if self.animation:
            self.animation.stop()
        group = QParallelAnimationGroup(self)
        if self.animation:
            self.animation.deleteLater()
        self.animation = group
        n = len(tiles)
        cols = 1 if n <= 1 else 2
        rows = max(1, (n + cols - 1) // cols)
        minimum = 225 * rows + (rows - 1) * 12
        if self.minimumHeight() != minimum:
            self.setMinimumHeight(minimum)
        gap = 12
        cw = (self.width() - gap * (cols - 1)) / cols
        ch = (self.height() - gap * (rows - 1)) / rows
        for old in before:
            if old not in tiles:
                old.hide()
        for j, widget in enumerate(tiles):
            widget.setParent(self)
            target = QRect(
                round((j % cols) * (cw + gap)),
                round((j // cols) * (ch + gap)),
                round(self.width() if n % 2 and j == n - 1 else cw),
                round(ch),
            )
            if animate and changed and before and self.isVisible():
                if widget in before:
                    start = widget.geometry()
                elif j and j % 2:
                    start = target.translated(self.width() + gap - target.x(), 0)
                else:
                    start = target.translated(0, self.height() + gap - target.y())
                anim = QPropertyAnimation(widget, b"geometry", group)
                anim.setStartValue(start)
                anim.setEndValue(target)
                anim.setDuration(410)
                anim.setEasingCurve(QEasingCurve.InOutCubic)
                widget.setGeometry(start)
                group.addAnimation(anim)
            else:
                widget.setGeometry(target)
            widget.show()
        if group.animationCount():
            group.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange(self.active, False)


class Composer(QPlainTextEdit):
    pasted = Signal(object)
    entering = Signal()

    def mousePressEvent(self, event):
        self.entering.emit()
        super().mousePressEvent(event)

    def canInsertFromMimeData(self, m):
        return m.hasImage() or m.hasUrls() or super().canInsertFromMimeData(m)

    def insertFromMimeData(self, m):
        if m.hasUrls() and any(u.isLocalFile() for u in m.urls()):
            self.pasted.emit([u.toLocalFile() for u in m.urls() if u.isLocalFile()])
        elif m.hasImage():
            self.pasted.emit(m.imageData())
        else:
            super().insertFromMimeData(m)


class FirstChat(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("首次提醒")
        self.setFixedWidth(460)
        self.setStyleSheet("""
        QFrame#askCard{background:white;border:1px solid #d5dfef;border-radius:18px}
        #askCard QLabel{font:18px "Microsoft YaHei UI";background:transparent;color:#172946}
        #askCard QPushButton{font:15px "Microsoft YaHei UI";color:white;padding:10px 32px;
        border-radius:9px;background:#316ef4;border:none}
        #askCard QPushButton:hover{background:#205add}
        """)
        box = _box(self)
        card = QFrame()
        card.setObjectName("askCard")
        box.addWidget(card)
        row = _box(card, spacing=22)
        row.setContentsMargins(30, 29, 30, 25)
        label = _label("介入 AI 模型可能导致字幕与您预期出现偏差。")
        label.setWordWrap(True)
        row.addWidget(label)
        self.accept_btn = _button("知道了", self.accept, True)
        row.addWidget(self.accept_btn, 0, Qt.AlignRight)


class ModelRoom(QDialog):
    reply = Signal(object)

    def __init__(
        self, parent, feed, plan, title, *, store=None, playback=None, project="", editor=None
    ):
        super().__init__(parent)
        self.setWindowTitle("SoloSub · 模型动态")
        self.setObjectName("modelRoom")
        self.setWindowFlags(
            Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint
        )
        self.setStyleSheet(SHEET)
        self.resize(1100, 780)
        self.setMinimumSize(782, 600)
        self.setModal(False)
        self.store = store
        self.playback = playback
        self.editor = editor
        self.proposals = {}
        self.feed = feed
        self.project = project
        self.plan = plan
        self.selected = None
        self.turn_id = None
        self.basis = {}
        self.revision = -1
        self.debates = []
        self.waiting = set()
        self.history = feed.__dict__.setdefault("chat_log", {})
        self.confirmations = feed.__dict__.setdefault("local_edits", {})
        self.files = {}
        self.unsent = {}
        self.expanded_text = set()
        self.active_zoom = 100
        self.draft_notice = False
        self.warned = False
        self._calls = ()
        self._text_key = None
        self.tiles = {}
        self._init_ui(title)
        self.ticker = QTimer(self)
        self.ticker.setInterval(self.feed.settings["refresh"])
        self.ticker.timeout.connect(self.tick)
        self.reply.connect(self.received)
        self.send_key = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.send_key.activated.connect(self.send)
        self.tick()

    def _init_ui(self, title):
        outer = _box(self, spacing=15)
        outer.setContentsMargins(22, 19, 22, 17)
        self.banner = Banner((self.project + "   /   " if self.project else "") + title)
        outer.addWidget(self.banner)
        top = _box(vertical=False, spacing=8)
        self.nav = []
        for i, title in enumerate(("全部模型", "模型对话", "争议与改字")):
            item = _button(title, partial(self.show_page, i))
            item.setCheckable(True)
            top.addWidget(item)
            self.nav.append(item)
        top.addStretch()
        self.head_note = _label("", "small")
        top.addWidget(self.head_note)
        self.minus = _button("－", lambda: self.zoom(-10))
        self.reset_size = _button("100%", lambda: self.zoom(0))
        self.plus = _button("＋", lambda: self.zoom(10))
        for b, name in (
            (self.minus, "缩小文字"),
            (self.reset_size, "恢复字号"),
            (self.plus, "放大文字"),
        ):
            b.setAccessibleName(name)
            b.setToolTip(name)
            top.addWidget(b)
        for key, delta in (
            ("Ctrl++", 10),
            ("Ctrl+=", 10),
            ("Ctrl+-", -10),
            ("Ctrl+0", 0),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(partial(self.zoom, delta))
        outer.addLayout(top)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        view = QScrollArea()
        view.setWidgetResizable(True)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.deck = TileDeck()
        view.setWidget(self.deck)
        self.pages.addWidget(view)
        roles = {}
        for role in ROLES:
            r = self.plan.get(role)
            if r and r.vendor != "Local":
                roles.setdefault((r.vendor, r.model), []).append(role)
        for i, (key, task) in enumerate(roles.items()):
            tile = ModelTile(self.plan[task[0]], task, i, self.feed.settings, self.feed)
            tile.clicked.connect(lambda checked=False, k=key: self.select_model(k))
            self.tiles[key] = tile
            tile.setParent(self.deck)
            tile.hide()
        self.pages.addWidget(self.detail_ui())
        self.pages.addWidget(self.review_ui())
        self.show_page(0)

    def zoom(self, delta):
        self.active_zoom = min(180, max(80, self.active_zoom + delta)) if delta else 100
        self.reset_size.setText(str(self.active_zoom) + "%")
        for tile in self.tiles.values():
            tile.zoom = self.active_zoom / 100
            tile.update()
        self._text_key = None
        self.refresh_text()

    def detail_ui(self):
        pane = QWidget()
        body = _box(pane, False)
        left = QWidget()
        left.setFixedWidth(208)
        side = _box(left, spacing=9)
        self.chooser = QComboBox()
        self.chooser.setAccessibleName("选择模型")
        for k, m in self.tiles.items():
            self.chooser.addItem(m.caption + " · " + LABELS[m.roles[0]], k)
        side.addWidget(self.chooser)
        self.calls = QListWidget()
        self.calls.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.calls.setSpacing(2)
        self.calls.setAccessibleName("调用记录")
        self.calls.currentItemChanged.connect(self.on_call)
        side.addWidget(self.calls, 1)
        self.chooser.activated.connect(
            lambda i: self.select_model(self.chooser.itemData(i))
        )
        self.follow = QCheckBox("跟随最新返回")
        self.follow.setChecked(True)
        self.follow.toggled.connect(self.follow_last)
        side.addWidget(self.follow)
        body.addWidget(left)
        right = _box()
        body.addLayout(right, 1)
        bar = _box(vertical=False)
        self.heading = _label("", "heading")
        self.heading.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.heading, 1)
        self.state = _label("", "small")
        bar.addWidget(self.state)
        right.addLayout(bar)
        self.metrics = _label("", "small")
        self.metrics.setWordWrap(True)
        self.metrics.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.metrics)
        self.display = TranscriptView()
        self.display.setOpenExternalLinks(False)
        self.display.setOpenLinks(False)
        self.display.anchorClicked.connect(self.expand_section)
        self.display.setAccessibleName("模型对话记录")
        self.display.setMinimumHeight(110)
        self.display.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right.addWidget(self.display, 1)
        self.compose_area = QFrame()
        self.compose_area.setObjectName("writer")
        stack = _box(self.compose_area, spacing=4)
        stack.setContentsMargins(7, 6, 7, 7)
        self.uploads = QWidget()
        self.chips = _box(self.uploads, False, 4)
        self.uploads.hide()
        stack.addWidget(self.uploads)
        self.compose = Composer()
        self.compose.setPlaceholderText("发送消息，或输入「把原词改成新词」…" if self.editor else "发送消息…")
        self.compose.setAccessibleName("发送消息")
        self.compose.setObjectName("compose")
        self.compose.setStyleSheet(
            "font:16px 'Microsoft YaHei UI';background:white;padding:3px;"
        )
        self.compose.setFixedHeight(54)
        self.compose.entering.connect(self.notice)
        self.compose.pasted.connect(self.paste)
        self.compose.textChanged.connect(self.can_send)
        self.compose.installEventFilter(self)
        stack.addWidget(self.compose)
        composer = _box(vertical=False, spacing=8)
        self.attach = _button("＋  添加文件", self.pick_files)
        composer.addWidget(self.attach)
        self.edit_btn = _button("改稿", self.review_edits)
        self.edit_btn.setToolTip("查找并修改当前素材的字幕")
        self.undo_btn = _button("撤销", self.undo_edits)
        self.undo_btn.setToolTip("撤销本片最近一次改稿")
        for btn in (self.edit_btn, self.undo_btn):
            btn.setVisible(self.editor is not None)
            composer.addWidget(btn)
        self.hint = _label("", "small")
        self.hint.setWordWrap(True)
        composer.addWidget(self.hint, 1)
        self.submit = _button("发送  ↑", self.send, True)
        self.submit.setMinimumWidth(97)
        composer.addWidget(self.submit)
        stack.addLayout(composer)
        right.addWidget(self.compose_area)
        return pane

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent

        if obj is getattr(self, "compose", None) and event.type() == QEvent.KeyPress:
            if not self.notice():
                return True
        return super().eventFilter(obj, event)

    def notice(self):
        if self.warned or (
            self.store and self.store.value("modelChatNoticeV1", False, type=bool)
        ):
            return True
        self.warned = True
        if self.store:
            self.store.setValue("modelChatNoticeV1", True)
            self.store.sync()
        popup = FirstChat(self)
        ok = popup.exec() == QDialog.Accepted
        popup.deleteLater()
        return ok

    def pick_files(self):
        if not self.notice() or not self.selected:
            return
        route = self.tiles[self.selected].route
        masks = " ".join("*" + ext for ext in sorted(attachments.allowed(route)))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加文件", "", f"支持的文件 ({masks})"
        )
        if paths:
            self.paste(paths)

    def paste(self, source):
        key = self.selected
        if not key or not self.notice():
            return
        try:
            if isinstance(source, list):
                new = [attachments.from_path(p) for p in source]
            else:
                if hasattr(source, "toImage"):
                    source = source.toImage()
                new = [attachments.image_file(source)]
            files = [*self.files.get(key, ()), *new]
            attachments.validate(self.tiles[key].route, files)
        except (ValueError, OSError) as exc:
            self.hint.setText(
                str(exc) if isinstance(exc, ValueError) else "文件无法打开"
            )
            return
        self.files[key] = files
        self.render_files()
        self.compose.setFocus()

    def remove_file(self, i):
        self.files[self.selected].pop(i)
        self.render_files()

    def render_files(self):
        while self.chips.count():
            item = self.chips.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        files = self.files.get(self.selected, [])
        self.uploads.setVisible(bool(files))
        for idx, f in enumerate(files):
            btn = _button(f.name[:15] + "  ×", partial(self.remove_file, idx))
            btn.setToolTip("移除 " + f.name)
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            btn.setMaximumWidth(182)
            self.chips.addWidget(btn, 1)
        self.hint.setText("")
        self.can_send()

    def can_send(self):
        if not hasattr(self, "submit"):
            return
        busy = self.selected in self.waiting
        self.submit.setEnabled(
            not busy
            and bool(
                self.compose.toPlainText().strip() or self.files.get(self.selected)
            )
        )
        self.submit.setText("回复中…" if busy else "发送  ↑")

    def edit_status(self, text=""):
        if not self.editor:
            return
        from .chat_review import ERRORS

        pending = self.editor.clip.task.pending_edits
        count = len(self.proposals.get(self.selected, ())) or len(pending)
        self.edit_btn.setText(f"核对修改 · {count}" if count else "改稿")
        self.edit_btn.setEnabled(self.editor.valid())
        try:
            self.undo_btn.setEnabled(self.editor.valid() and bool(self.editor.history(peek=True)))
        except ERRORS:
            self.undo_btn.setEnabled(False)
        self.hint.setText(text)
        self.hint.setToolTip(text)

    def edit_receipt(self, text):
        # Local confirmations are display events, never additional model history.
        self.confirmations[self.selected] = (len(self.history.get(self.selected, [])), text)
        self._text_key = None
        self.refresh_text()

    def review_edits(self):
        if not self.editor:
            return
        from .chat_edits import Change
        from .chat_review import ERRORS, Review, error_text
        try:
            changes = self.proposals.get(self.selected) or [
                Change(**value) for value in self.editor.clip.task.pending_edits
            ]
            dialog = Review(self, self.editor, changes)
            if dialog.exec():
                self.proposals.pop(self.selected, None)
                self.edit_status(dialog.message)
                self.edit_receipt(dialog.receipt)
            dialog.deleteLater()
        except ERRORS as exc:
            self.edit_status(error_text(exc))

    def undo_edits(self):
        from .chat_review import ERRORS, error_text, undo
        try:
            if self.editor and undo(self, self.editor):
                self.edit_status("已撤销上次改稿。")
                self.edit_receipt("已撤销本片上次改稿。")
        except ERRORS as exc:
            self.edit_status(error_text(exc))

    def expand_section(self, url):
        label = url.toString()
        if not label.startswith("section:"):
            return
        if label in self.expanded_text:
            self.expanded_text.remove(label)
        else:
            self.expanded_text.add(label)
        self._text_key = None
        self.refresh_text(scroll=False)

    def review_ui(self):
        pane = QWidget()
        layout = _box(pane)
        bar = _box(vertical=False)
        self.recap = _label("", "heading")
        bar.addWidget(self.recap)
        bar.addStretch()
        self.more = _button("查看更多", self.expand)
        self.expanded = False
        bar.addWidget(self.more)
        layout.addLayout(bar)
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.setSpacing(3)
        self.issues.setAccessibleName("争议与改字列表")
        self.issues.currentRowChanged.connect(self.pick_issue)
        self.issues.itemDoubleClicked.connect(lambda *_: self.replay())
        layout.addWidget(self.issues, 1)
        self.evidence = _label("", "small")
        self.evidence.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.evidence.setWordWrap(True)
        layout.addWidget(self.evidence)
        foot = _box(vertical=False)
        self.relisten = _button("复听这句", self.replay)
        foot.addWidget(self.relisten)
        foot.addStretch()
        self.ask_editor = _button("追问主审  →", self.ask_review, True)
        foot.addWidget(self.ask_editor)
        layout.addLayout(foot)
        return pane

    def show_page(self, i):
        if i == 1 and self.selected is None:
            if self.tiles:
                self.select_model(next(iter(self.tiles)))
            return
        self.pages.setCurrentIndex(i)
        for j, btn in enumerate(self.nav):
            btn.setChecked(i == j)
        self.refresh_cost()
        if i == 2:
            self.show_issues()
        self.refresh_text()

    def show_issues(self):
        priority = [d for d in self.feed.debates if d.get("featured")]
        self.debates = self.feed.debates if self.expanded else priority
        self.more.setVisible(len(self.feed.debates) > len(priority))
        self.more.setText(
            "只看优先"
            if self.expanded
            else f"查看更多 · 共 {len(self.feed.debates)} 处"
        )
        self.recap.setText(
            ("全部记录" if self.expanded else "主审优先")
            + "  ·  "
            + str(len(self.debates))
            + " 处"
        )
        self.issues.clear()
        for it in self.debates:
            intro = it.get("before") or "未提供另一听法"
            item = QListWidgetItem(
                _stamp(it["start"])
                + "    "
                + it["source"]
                + "    "
                + intro
                + "   →   "
                + it["after"]
            )
            self.issues.addItem(item)
        if self.debates:
            self.issues.setCurrentRow(0)
        self.pick_issue(self.issues.currentRow())

    def pick_issue(self, index):
        ok = 0 <= index < len(self.debates)
        self.relisten.setEnabled(ok and bool(self.playback))
        self.ask_editor.setEnabled(
            ok and "text" in self.plan and model_chat.capable("text", self.plan["text"])
        )
        if ok:
            ref = self.debates[index]
            self.evidence.setText(ref.get("why") or "")
        else:
            self.evidence.setText(
                "暂无优先复听项"
                if self.feed.completed
                else "字幕完成后，这里会显示本片的主审记录。"
            )

    def expand(self):
        self.expanded = not self.expanded
        self.show_issues()

    def replay(self):
        i = self.issues.currentRow()
        if self.playback and 0 <= i < len(self.debates):
            self.playback(self.debates[i])

    def ask_review(self):
        i = self.issues.currentRow()
        if not 0 <= i < len(self.debates):
            return
        decision = self.debates[i]
        route = self.plan["text"]
        key = (route.vendor, route.model)
        self.select_model(key)
        self.basis[key] = model_chat.context(decision=decision)
        if self.notice():
            self.compose.setPlainText(
                f"{_stamp(decision['start'])} 这里为什么采用“{decision['after']}”？其他听法有什么依据？"
            )

    def select_model(self, key):
        if key not in self.tiles:
            return
        if self.selected:
            self.unsent[self.selected] = self.compose.toPlainText()
        self.selected = key
        self.chooser.setCurrentIndex(list(self.tiles).index(key))
        tile = self.tiles[key]
        self.heading.setText(key[1])
        self.heading.setToolTip(key[1])
        self.turn_id = None
        self._calls = ()
        self.calls.clear()
        if self.feed.project and key not in self.waiting and key not in self.history:
            self.history[key] = self.feed.project.chat_log(tile.route)
        self.compose.setPlainText(self.unsent.get(key, ""))
        allowed = model_chat.capable(tile.roles[0], tile.route)
        self.compose_area.setVisible(allowed)
        self.render_files()
        self.edit_status()
        self.refresh_calls()
        self._text_key = None
        self.show_page(1)
        self.refresh_text()

    def current_turn(self):
        return next((t for t in self.feed.snapshot() if t.number == self.turn_id), None)

    def on_call(self, item, previous=None):
        if not item:
            return
        self.turn_id = item.data(Qt.UserRole)
        self._text_key = None
        if self.calls.currentRow() > 0:
            self.follow.setChecked(False)
        if self.selected not in self.waiting:
            self.basis.pop(self.selected, None)
        self.refresh_text()

    def follow_last(self, on):
        if on and self.calls.count():
            self.calls.setCurrentRow(0)

    def refresh_calls(self):
        tile = self.tiles.get(self.selected)
        if not tile:
            return
        calls = [t for t in reversed(tile.events) if not t.chat]
        sig = tuple((t.number, t.state) for t in calls)
        if sig == self._calls:
            return
        self._calls = sig
        self.calls.blockSignals(True)
        self.calls.clear()
        index = 0
        for n, t in enumerate(calls):
            elapsed = elapsed_time(t.elapsed) if t.elapsed is not None else t.state
            state = t.state if t.elapsed is not None else "进行中"
            item = QListWidgetItem(f"#{t.number:02}    {t.task}\n{state}  ·  {elapsed}")
            item.setData(Qt.UserRole, t.number)
            item.setToolTip(t.model_label)
            if t.active:
                item.setForeground(QColor(tile.tone))
            self.calls.addItem(item)
            if self.turn_id == t.number:
                index = n
        self.calls.blockSignals(False)
        if self.follow.isChecked() or self.turn_id is None:
            index = 0
        if calls:
            self.calls.setCurrentRow(index)
        else:
            self.turn_id = None

    def _thought_html(self, turn, size):
        if turn.thought_begin is None and not turn.thought:
            return ""
        active = turn.active
        text = self.feed.reasoning(turn)
        # The first content delta can precede the terminal packet. It adds
        # the answer below the reasoning; only completion resets the fold.
        if active:
            status = "正在思考" if turn.answer_begin is None else "思考过程"
        else:
            status = "思考已中断" if turn.partial else "思考已完成"
        if self.feed.settings["time"] and turn.thought_begin is not None:
            end = turn.answer_begin or (
                time.monotonic() if active else turn.started + turn.elapsed
            )
            status += "  ·  " + elapsed_time(end - turn.thought_begin)
        px = max(14, size - 2)
        title = f"◌  {status}"
        body = ""
        if text:
            phase = "live" if active else "final"
            ref = f"section:thought-{turn.number}-{phase}"
            opened = active != (ref in self.expanded_text)
            action = "收起" if opened else "展开"
            title = (
                f'<a href="{ref}" style="color:#456ba1;text-decoration:none">'
                f'{title}　<span style="color:{BLUE}">{action}</span></a>'
            )
            if opened:
                safe = escape(text).replace("\n", "<br>")
                body = (
                    f'<div style="color:#4e6790;font-size:{px}px;'
                    f'margin:5px 12px 6px 12px;">{safe}</div>'
                )
        header = (
            f'<div style="color:#456ba1;font-size:{px}px;'
            f'margin:2px 12px 4px 12px;">{title}</div>'
        )
        # Keep the live status visible under the latest text on long turns.
        return body + header if active else header + body

    def refresh_text(self, scroll=True):
        key = self.selected
        if not key or self.pages.currentIndex() != 1:
            return
        tile = self.tiles[key]
        t = self.current_turn()
        busy = key in self.waiting
        replies = self.history.get(key, [])
        last = next((item for item in reversed(tile.events) if item.chat), None)
        source = last if last and (busy or (replies and not t)) else t
        self.state.setText(source.state if source else "")
        if source:
            self.heading.setText(source.model_label)
            self.heading.setToolTip(
                "请求  "
                + source.model
                + ("\n返回  " + source.response_model if source.response_model else "")
            )
        info = "      ".join(measurements(source, self.feed.settings))
        self.metrics.setText(info)
        self.metrics.setVisible(bool(info))
        self.metrics.setToolTip(exact_usage(source, self.feed.settings))
        self.can_send()
        stamp = (
            key,
            t.number if t else None,
            t.revision if t else 0,
            len(replies),
            busy,
            last.revision if last else 0,
            self.active_zoom,
            int(time.monotonic() * 10)
            if t
            and t.active
            and t.thought_begin is not None
            and t.answer_begin is None
            and self.feed.settings["time"]
            else None,
        )
        if self._text_key == stamp:
            return
        reset = not self._text_key or stamp[:2] != self._text_key[:2]
        self._text_key = stamp
        size = round(17 * self.active_zoom / 100)
        rows = []

        def bubble(label, text, *, mine=False, tint="#ffffff", short=False, tag=""):
            value = clean(text)
            ref = f"section:{self.turn_id or 0}.{tag}"
            expand = len(value) > 340 and short
            button = ""
            if expand:
                if ref not in self.expanded_text:
                    value = value[:280] + "…"
                button = (
                    f'<a href="{ref}" style="text-decoration:none;color:#2867ed">'
                    + ("收起" if ref in self.expanded_text else "展开")
                    + "</a>"
                )
            ink = "#142440"
            align = "right" if mine else "left"
            body = escape(value).replace("\n", "<br>")
            rows.append(
                f'<table width="100%" cellspacing="0" cellpadding="0"><tr><td align="{align}">'
                f'<table width="96%" border="0" cellspacing="0" cellpadding="10" bgcolor="{tint}"><tr><td>'
                f'<span style="font-size:{max(13, size - 3)}px;font-weight:600;color:{BLUE if mine else "#3a68ad"};">{escape(label)}</span>　{button}'
                + (
                    f'<div style="font-size:{size}px;color:{ink};margin-top:5px;">{body}</div>'
                    if body
                    else ""
                )
                + '</td></tr></table></td></tr></table><div style="font-size:7px">&nbsp;</div>'
            )

        if t:
            for j, (kind, origin, content) in enumerate(t.inputs):
                if kind in ("图片", "音频", "视频"):
                    bubble(
                        origin + "  ·  " + kind,
                        ("♫    " if kind == "音频" else "▣    ") + content,
                        mine=True,
                        tint="#e7f0ff",
                        tag=str(j),
                    )
                else:
                    bubble(
                        origin + "  ·  " + kind,
                        content,
                        mine=True,
                        tint="#f0f5ff",
                        short=True,
                        tag=str(j),
                    )
            rows.append(self._thought_html(t, size))
            if t.answer:
                value = clean(t.answer)
                bubble(
                    tile.caption + "   ·   " + t.task,
                    value if t.active else _readable(value),
                    tag="answer",
                )
            elif not t.thought_begin:
                bubble(tile.caption, t.state)
        done, receipt = self.confirmations.get(key, (-1, ""))
        if done == 0:
            bubble("SoloSub · 本机改稿", receipt, tint="#e5f6f3", short=True, tag="local")
        for j, (question, answer) in enumerate(replies):
            bubble("你", question, mine=True, tint="#e8f1ff", tag="question" + str(j))
            if busy and j == len(replies) - 1 and last and last.active:
                answer = last.answer.partition("<edits>")[0] or last.state
            bubble(tile.caption, answer, tag="reply" + str(j))
            if done == j+1:
                bubble("SoloSub · 本机改稿", receipt, tint="#e5f6f3", short=True, tag="local")
        scroll_bar = self.display.verticalScrollBar()
        bottom = scroll_bar.value() >= scroll_bar.maximum() - 8
        self.display.render("".join(rows), size, follow=scroll and (reset or bottom))

    def send(self):
        key = self.selected
        if self.pages.currentIndex() != 1 or not key or key in self.waiting:
            return
        tile = self.tiles[key]
        role = tile.roles[0]
        if not model_chat.capable(role, tile.route):
            return
        files = list(self.files.get(key, []))
        question = self.compose.toPlainText().strip()
        if (not question and not files) or not self.notice():
            return
        if len(question) > 4000 or clean(question) != question:
            self.hint.setText("请检查消息长度和敏感字段。")
            return
        if not question:
            question = "请结合所附材料核对这条字幕。"
        current = self.current_turn()
        context = self.basis.get(key) or model_chat.context(current)
        editing = self.editor is not None
        if editing:
            from . import chat_edits
            from .chat_review import ERRORS, error_text
            try:
                self.editor.check()
                literal = None if files else chat_edits.direct(question)
                if literal:
                    self.proposals[key] = [literal]
                    self.compose.clear()
                    self.edit_status("本机查找，确认后写入。")
                    self.review_edits()
                    return
                focused = re.search(r"时间 (\d+\.\d+) 秒", self.basis.get(key, ""))
                when = float(focused[1]) if focused else None
                ref = chat_edits.excerpt(self.editor.clip, question, when)
                context = ref + "\n" + context
            except ERRORS as exc:
                self.edit_status(error_text(exc))
                return
        if self.feed.project and key not in self.history:
            self.history[key] = self.feed.project.chat_log(tile.route)
        history = self.history.setdefault(key, [])
        prior = list(history)
        history.append(["\n".join([*(f.name for f in files), question]), "正在回复…"])
        self.waiting.add(key)
        self.compose.clear()
        self.files.pop(key, None)
        self.render_files()
        self.follow.setChecked(False)
        self.refresh_text()
        self.display.verticalScrollBar().setValue(
            self.display.verticalScrollBar().maximum()
        )

        def worker():
            try:
                answer = model_chat.send(
                    self.feed, role, tile.route, question, context, prior, files, editing=editing
                )
                ok = True
            except ValueError as exc:
                answer = clean(str(exc))[:140]
                ok = False
            except Exception:
                answer = "未能发送，请检查接口和网络。"
                ok = False
            try:
                self.reply.emit((key, answer, ok, files, question))
            except RuntimeError:
                pass

        Thread(target=worker, daemon=True).start()

    def received(self, event):
        key, answer, ok, files, question = event
        self.waiting.discard(key)
        if ok and self.editor:
            from .chat_edits import decode
            answer, proposals = decode(answer)
            if proposals:
                self.proposals[key] = proposals
                answer += "\n点击「核对修改」查看原文和改文。"
        self.history[key][-1][1] = answer
        if not ok:
            self.files.setdefault(key, files)
            if key == self.selected and not self.compose.toPlainText():
                self.compose.setPlainText(question)
        if key == self.selected:
            self.render_files()
            self.edit_status()
        self.refresh_text()
        self.refresh_cost()

    def refresh_cost(self):
        costs = "  ".join(
            ("¥" if k == "CNY" else "$") + f"{v:.4f}"
            for k, v in self.feed.chat_cost.copy().items()
        )
        self.head_note.setText("对话  " + costs if costs else "")

    def tick(self):
        changed = self.revision != self.feed.revision
        if changed:
            self.revision = self.feed.revision
            turns = self.feed.snapshot()
            count = sum(t.active for t in turns)
            self.banner.is_live = bool(count)
            self.banner.summary = (
                f"{count} 路正在处理"
                if count
                else "已完成"
                if self.feed.completed
                else "等待调用"
            )
            self.banner.update()
            for key, tile in self.tiles.items():
                tile.events = [t for t in turns if t.route_key == key]
                recent = next((t for t in reversed(tile.events) if t.active), None)
                if recent is None and tile.events:
                    recent = tile.events[-1]
                if recent:
                    tile.setToolTip(
                        recent.model_label
                        + "\n"
                        + exact_usage(recent, self.feed.settings)
                    )
                tile.update()
            used = [tile for tile in self.tiles.values() if tile.events]
            chosen = used or list(self.tiles.values())
            if chosen != self.deck.active:
                self.deck.arrange(chosen)
            if self.pages.currentIndex() == 1:
                self.refresh_calls()
            if (
                self.pages.currentIndex() == 2
                and self.feed.completed
                and not self.debates
            ):
                self.show_issues()
            self.nav[2].setText(
                f"争议与改字  {len(self.feed.debates)}"
                if self.feed.debates
                else "争议与改字"
            )
            self.refresh_cost()
        if self.pages.currentIndex() == 1:
            self.refresh_text()
        if self.banner.is_live:
            self.banner.update()
        for tile in self.tiles.values():
            if any(t.active for t in tile.events):
                tile.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.ticker.setInterval(self.feed.settings["refresh"])
        self.ticker.start()
        self.tick()

    def hideEvent(self, event):
        self.ticker.stop()
        super().hideEvent(event)
