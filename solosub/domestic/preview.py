"""Open a finished local subtitle in a non-modal player, only on request."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QMenu,
    QPushButton,
    QLabel,
    QWidget,
    QWidgetAction,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
)

from . import models
from .hoist import icon
from .media_control import Player, clock
from .placement import Placement, current_position, save_position
from .studio_widgets import Combo

READY = "#04764c"
PENDING = "#bd283d"


class QueueRows(QStyledItemDelegate):
    def paint(self, painter, options, index):
        painter.save()
        focused = options.state & (
            QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver
        )
        r = options.rect
        painter.fillRect(r, QColor("#e4f0ed" if focused else "#ffffff"))
        ready = index.data(Qt.ItemDataRole.UserRole)
        left = r.left() + 12
        if ready:
            index.data(Qt.ItemDataRole.DecorationRole).paint(
                painter, left, r.center().y() - 9, 18, 18
            )
            left += 23
        painter.setPen(QColor(READY if ready else PENDING))
        bounds = r.adjusted(left - r.left(), 0, -9, 0)
        s = options.fontMetrics.elidedText(
            index.data(), Qt.TextElideMode.ElideMiddle, max(10, bounds.width())
        )
        painter.drawText(
            bounds, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, s
        )
        painter.restore()

    def sizeHint(self, options, index):
        return QSize(
            max(236, options.fontMetrics.horizontalAdvance(index.data()) + 58), 36
        )


class ClipPicker(Combo):
    """A selection never starts a player. Double-click a name or use Preview."""

    requested = Signal()

    def __init__(self):
        super().__init__()
        self.playable = False
        self.setItemDelegate(QueueRows(self))
        self.setIconSize(QSize(19, 19))
        self.tick = icon("check", READY, 20)
        self.view().setMinimumWidth(340)

    def append_clip(self, text, ready):
        if ready:
            self.addItem(self.tick, text, True)
        else:
            self.addItem(text, False)
        self.setItemData(
            self.count() - 1,
            QBrush(QColor(READY if ready else PENDING)),
            Qt.ItemDataRole.ForegroundRole,
        )

    def show_state(self, ready):
        self.playable = bool(ready)
        color = (READY if ready else PENDING) if self.count() else "#637379"
        style = (
            getattr(self, "base_sheet", "")
            + "\nQComboBox {color:"
            + color
            + ";font-weight:600;}"
        )
        if style != self.styleSheet():
            self.setStyleSheet(style)
        self.setAccessibleDescription(
            "字幕已完成，双击预览"
            if ready
            else ("暂无成品字幕" if self.count() else "点击导入")
        )

    def mousePressEvent(self, event):
        body = event.position().x() < self.width() - 34
        if event.button() == Qt.MouseButton.LeftButton and (not self.count() or body):
            event.accept()
            self.setFocus()
            if not self.count():
                self.requested.emit()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.count()
            and event.position().x() < self.width() - 34
        ):
            event.accept()
            self.requested.emit()
            return
        super().mouseDoubleClickEvent(event)


def delivered_subtitle(clip):
    """Resolve only the chosen project's published A track, never an intermediate draft."""
    if not clip or not clip.result:
        return None
    root = Path(clip.result).parent.resolve()

    def local(name):
        if not isinstance(name, str) or not name or Path(name).name != name:
            return None
        f = root / name
        return (
            f
            if f.suffix.lower() == ".srt" and f.is_file() and f.resolve().parent == root
            else None
        )

    if clip.result.suffix.lower() == ".srt":
        return local(clip.result.name)
    if clip.stats.get("subtitle_file"):
        return local(clip.stats["subtitle_file"])
    files = list(root.glob("*稿*.srt"))
    if len(files) == 1:
        return local(files[0].name)
    # Older exports identify the exact published SRT in the review page.
    try:
        text = clip.result.read_text("utf-8-sig")
        fields = json.loads(text.split("id=data>", 1)[1].split("</script>", 1)[0])
        return local(unquote(fields["tracks"]["a"]["srt"]))
    except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError):
        matches = list(root.glob("*稿*.srt"))
        return local(matches[0].name) if len(matches) == 1 else None


def open_web_preview(clip, issue=None):
    """Open the same offline review used by the export button, preserving its notes."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    sub = delivered_subtitle(clip)
    if not sub or not clip.path.is_file():
        raise ValueError("未找到原片或对应的成品字幕，请检查文件位置。")
    page = clip.result if clip.result.suffix.lower() == ".html" else sub.parent / "打开字幕复听.html"
    if not page.is_file():
        from ..player.compare import build

        page = sub.with_suffix(".预览.html")
        build(clip.path, [(sub.stem, sub)], page, title=clip.title or clip.path.stem,
              allow_single=True, preserve_layout=True)
    if page.resolve().parent != sub.parent.resolve():
        raise ValueError("网页与成稿目录不一致，请检查文件位置。")
    url = QUrl.fromLocalFile(str(page.resolve()))
    if isinstance(issue,dict) and isinstance(issue.get("start"),(int,float)):
        url.setFragment(f"a/t{max(0, issue['start']-1.6):.3f}")
    if not QDesktopServices.openUrl(url):
        raise ValueError("无法打开字幕复听网页，请检查默认浏览器。")


def doubts(clip):
    if not clip or not clip.result:
        return []
    records = clip.stats.get("suggestions") or []
    return [
        row
        for row in records
        if isinstance(row, dict)
        and row.get("raw")
        and isinstance(row.get("start"), (float, int))
        and isinstance(row.get("end"), (float, int))
        and 0 <= row["start"] < row["end"]
    ]


def local_edits(clip):
    report = clip.stats.get("quality", {}).get("editor", {}).get("name_review", {})
    return [
        item for item in report.get("applied", ())
        if isinstance(item, dict) and item.get("old") and item.get("new")
        and isinstance(item.get("start"), (float, int))
        and isinstance(item.get("end"), (float, int))
        and 0 <= item["start"] < item["end"]
    ]


def review_label(clip):
    count = len(doubts(clip))
    if not count and (edits := local_edits(clip)):
        return f"已复核 · {len(edits)}"
    return f"疑难词 · {count}"


def show_doubts(button, clip, play, terms=None):
    items = doubts(clip)
    role = "text" if clip.stats.get("model_editor") else "analysis"
    model = clip.stats.get("models", {}).get(role, {})
    label = model.get("model") or models.NAMES.get(model.get("vendor"), "全文检查").split(" · ")[
        0
    ]
    if clip.stats.get("final_audit", {}).get("pending"):
        label = "终审"
    unconfirmed = clip.stats.get("quality", {}).get("editor", {}).get("name_review", {}).get("unresolved", [])
    if any(a.get("id") == b.get("id") and a["raw"] == b.get("raw")
           for a in items for b in unconfirmed):
        label = "综合核对"
    menu = QMenu(button)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    menu.setStyleSheet("""
    QMenu { background:#12202f; color:#f2f7ff; border:1px solid #405169; padding:5px; }
    QMenu::item { font:14px "Microsoft YaHei UI"; padding:9px 17px; border-radius:5px; }
    QMenu::item:disabled { color:#adc1d7; font-size:12px; }
    QMenu::item:selected {background:#284c79; color:white;}
    QMenu::separator {height:1px;background:#35445a;margin:4px 6px;}
    """)
    reviewed = clip.stats.get("terminology_audit", {}).get("odd") or []
    if items:
        msg = f"{label} · 成稿中待听 {len(items)} 处"
        if len(reviewed) > len(items):
            msg += f"（初筛 {len(reviewed)} 处）"
    elif not clip.stats.get("terminology_audit"):
        msg = "本次没有全文疑词检查记录"
    else:
        msg = "成稿中暂无待复听的疑难词"
    menu.addAction(msg).setEnabled(False)
    for item in items:
        guess = (item["guess"] + "？") if item.get("guess") else "待听"
        act = menu.addAction(f"▶   {clock(item['start'])}    {item['raw']}  →  {guess}")
        act.triggered.connect(lambda _=False, row=item: play(row))
    edits = local_edits(clip)
    if edits:
        menu.addSeparator()
        # Keep the submenu wrapper alive on PySide 6.9 as well as 6.12.
        changes = QMenu(f"本机复核 · 已修改 {len(edits)} 处", menu)
        menu.changes_menu = changes
        menu.addMenu(changes)
        for change in edits:
            caption = f"▶   {clock(change['start'])}    {change['old']}  →  {change['new']}"
            changes.addAction(caption).triggered.connect(
                lambda _=False, row=change: play(row)
            )
    if terms is not None:
        menu.addSeparator()
        menu.addAction("查看词表和初听核词记录").triggered.connect(lambda: terms())
    menu.popup(button.mapToGlobal(QPoint(0, button.height() + 3)))
    return menu


class ListenTrack(QDialog):
    """Audition at the same time point before committing a per-clip choice."""
    def __init__(self,parent,clip):
        super().__init__(parent)
        from PySide6.QtWidgets import QHBoxLayout
        self.clip=clip
        self.setWindowTitle("试听音轨 · "+clip.path.name)
        self.setMinimumSize(480,320)
        self.resize(700,465)
        box=QVBoxLayout(self)
        self.selector=Combo()
        self.selector.setAccessibleName("试听音轨")
        self.selector.addItems(clip.tracks)
        self.selector.setCurrentIndex(clip.track)
        box.addWidget(self.selector)
        self.player=Player(self)
        box.addWidget(self.player,1)
        self.note=QLabel("切换音轨会保留播放位置。")
        self.note.setWordWrap(True)
        row=QHBoxLayout()
        row.addWidget(self.note,1)
        close=QPushButton("取消");close.clicked.connect(self.reject)
        self.confirm=QPushButton("使用此音轨");self.confirm.clicked.connect(self.accept)
        row.addWidget(close);row.addWidget(self.confirm);box.addLayout(row)
        self.player.problem.connect(self.note.setText)
        self.selector.currentIndexChanged.connect(self.choose)
        for shortcut,fn in (("Space",self.player.toggle),("Left",lambda:self.player.seek(self.player.position-3)),
                ("Right",lambda:self.player.seek(self.player.position+3))):
            QShortcut(QKeySequence(shortcut),self).activated.connect(fn)
        self.choose(clip.track)

    def choose(self,index):
        playing, at=self.player.playing,self.player.position
        self.player.load(self.clip.path,index+1,title=self.clip.tracks[index])
        self.confirm.setEnabled(self.player.file is not None)
        if self.player.file:
            self.player.seek(at)
            if playing:self.player.toggle()

    def done(self,result):
        self.player.unload()
        super().done(result)


class PreviewWindow(QDialog):
    """Reuse the existing player, but release the decoder and output stream when closed."""

    def __init__(self, parent, clip, subtitle):
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle(
            "字幕预览  ·  " + (clip.title or clip.path.stem) + "  —  solosub"
        )
        self.setMinimumSize(456, 288)
        self.setStyleSheet("QDialog { background:#0a131e; }")
        self.player = Player()
        self.player.caption_position = current_position(subtitle)
        self.place_btn = QPushButton("位置")
        self.place_btn.setToolTip("调整字幕位置 · 即时预览或保存到 ASS")
        self.place_btn.setProperty("kind", "text")
        self.place_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.place_btn.clicked.connect(lambda: self.show_placement(clip, subtitle))
        controls = self.player.controls.layout()
        controls.insertWidget(controls.indexOf(self.player.full), self.place_btn)
        self.layout_button = QPushButton("排版")
        self.layout_button.setToolTip("预览单轨或双轨，按轨调整行数和字数")
        self.layout_button.setProperty("kind", "text")
        self.layout_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.layout_dialog = None
        self.layout_button.clicked.connect(lambda: self.show_layout(subtitle))
        controls.insertWidget(controls.indexOf(self.place_btn), self.layout_button)
        self.doubts_btn = QPushButton(review_label(clip))
        self.doubts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.doubts_btn.setToolTip("查看成稿疑点和本机改词，点击短语复听原声")
        self.doubts_btn.setStyleSheet(
            "QPushButton{color:#ffdb9d;background:#2b3040;border:1px solid #705841;border-radius:6px;font-size:12px;padding:3px 8px;}"
        )
        self.doubts_btn.clicked.connect(
            lambda: show_doubts(self.doubts_btn, clip, self.replay_doubt)
        )
        self.player.controls.layout().insertWidget(
            self.player.controls.layout().indexOf(self.player.full), self.doubts_btn
        )
        self.review_timer = QTimer(self)
        self.review_timer.setInterval(40)
        self.review_timer.timeout.connect(self.check_replay)
        self.player.slider.sliderPressed.connect(self.review_timer.stop)
        self.player.play.clicked.connect(self.review_timer.stop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.player)
        self.player.problem.connect(parent.set_note)
        self.key = (clip.path, clip.track, subtitle, subtitle.stat().st_mtime_ns)
        self.player.load(
            clip.path, clip.track + 1, subtitle, clip.title or clip.path.stem
        )
        if not self.player.rows or not self.player.file:
            self.player.unload()
            self.deleteLater()
            raise ValueError("无法打开视频或成品字幕，请检查文件。")
        area = parent.screen().availableGeometry()
        width = max(450, min(1080, int(area.width() * 0.78)))
        height = (
            min(int(area.height() * 0.8), round(width * 9 / 16) + 38)
            if self.player.mode == "video"
            else 315
        )
        self.resize(width, height)
        for key, fn in [
            ("Space", self.player.toggle),
            ("Left", lambda: self.player.seek(self.player.position - 3)),
            ("Right", lambda: self.player.seek(self.player.position + 3)),
            ("F", self.player.fullscreen),
        ]:
            action = QShortcut(QKeySequence(key), self)
            action.activated.connect(fn)
        self.player.play.setToolTip("播放 / 暂停（空格）")
        self.player.cc.setChecked(True)

    def show_layout(self, path):
        from .caption_lengths import LiveLayout

        if self.layout_dialog is None:
            opts = getattr(self.parent(), "opts", None)
            self.layout_dialog = LiveLayout(self, path, getattr(opts, "caption_lengths", {}))
        self.layout_dialog.show()
        self.layout_dialog.raise_()

    def show_placement(self, clip, subtitle):
        menu = QMenu(self)
        panel = QWidget()
        panel.setObjectName("placement")
        panel.setStyleSheet("""
            QWidget#placement {background:#10202b;border:1px solid #334957;}
            QLabel {color:#d9e5ee;font-size:12px}
            QPushButton {color:#e6f2fd;background:#233848;padding:6px;border-radius:5px}
            QPushButton:hover {background:#365570}
            QPushButton#save {color:white;background:#08796b}
            QSlider::groove:horizontal{height:4px;background:#334757;border-radius:2px}
            QSlider::sub-page:horizontal{background:#63e4cf;border-radius:2px}
            QSlider::handle:horizontal{margin:-5px 0;width:14px;background:#75ead5;border-radius:7px}
        """)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        layout.addWidget(QLabel("字幕位置"))
        editor = Placement(self.player.caption_position)
        layout.addWidget(editor)
        self.player.cc.setChecked(True)

        def preview(x, y):
            self.player.caption_position = (x, y)
            self.player.canvas.update()

        editor.changed.connect(preview)
        msg = QLabel("拖动即时预览，SRT 保持不变")
        msg.setWordWrap(True)
        layout.addWidget(msg)
        save = QPushButton("保存到 ASS 和复听页")
        save.setObjectName("save")

        def apply():
            try:
                result = save_position(clip, subtitle, editor.value())
            except (OSError, ValueError, KeyError, TypeError) as exc:
                msg.setText(
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "保存失败，请检查文件。"
                )
                return
            save.setText(result + " ✓")
            self.place_btn.setToolTip(result)

        save.clicked.connect(apply)
        editor.changed.connect(lambda *_: save.setText("保存到 ASS 和复听页"))
        layout.addWidget(save)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        size = menu.sizeHint()
        menu.exec(
            self.place_btn.mapToGlobal(
                QPoint(self.place_btn.width() - size.width(), -size.height() - 5)
            )
        )
        menu.deleteLater()

    def replay_doubt(self, item):
        self.review_timer.stop()
        self.player.pause()
        self.review_start = max(0.0, item["start"] - 1.6)
        self.review_end = min(self.player.length, item["end"] + 1.0)
        self.player.cc.setChecked(True)
        self.player.seek(self.review_start)
        self.player.toggle()
        self.review_timer.start()

    def check_replay(self):
        t = self.player.position
        if (
            not self.player.playing
            or t < self.review_start - 0.05
            or t > self.review_end + 0.35
        ):
            self.review_timer.stop()
        elif t >= self.review_end:
            self.player.pause()
            self.review_timer.stop()

    def done(self, result):
        self.review_timer.stop()
        if self.layout_dialog:
            self.layout_dialog.close()
        self.player.unload()
        super().done(result)
