"""Explicit user actions on the workbench's serial queue."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import Thread

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .intake import atomic_text
from .task_queue import _STATES
from .task_store import fingerprint


_PHASE = dict(prepare="智能备词", hear="听写", align="对齐", check="复核", export="导出")
_COLOR = dict(running="#245be8", done="#087c66", failed="#bd3349", paused="#9c5a0e")


def _verified(clip, new, known):
    return (new.is_file() and fingerprint(new) == clip.task.fingerprint
            and (not known or known == fingerprint(new, full=True)))


def _relink_page(clip, path):
    """The original media can move without changing any cue, audio selection or note ID."""
    page = clip.result
    if not page or page.suffix != ".html" or not page.exists():
        return
    if (page.name != "打开字幕复听.html" or page.resolve() != page
            or page.parent != Path(clip.task.folder)):
        raise ValueError("成品目录有变化。")
    head, data = page.read_text("utf8").split("id=data>", 1)
    value, tail = data.split("</script>", 1)
    payload = json.loads(value)
    if not isinstance(payload, dict) or "video" not in payload:
        raise ValueError("无法识别复听页面。")
    payload["video"] = path.as_uri()
    value = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    atomic_text(page, head + "id=data>" + value + "</script>" + tail)


class BatchDialog(QDialog):
    located = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.queue = window.queue_state
        self.verifying = False
        self.rows = []
        self.setWindowTitle("批量处理 · SoloSub")
        self.setObjectName("batch")
        self.resize(845, 495)
        self.setMinimumSize(765, 410)
        self.setStyleSheet("""
            #batch{background:#f3f6fc}
            #batch QLabel{color:#354969;background:transparent;border:none;font-size:13px}
            #batch QLabel#heading{color:#152e56;font-size:17px;font-weight:650}
            #batch QPushButton{background:white;border:1px solid #d6e0f2;color:#254878;
                border-radius:8px;padding:7px 12px;font-size:13px;min-height:18px}
            #batch QPushButton:hover{background:#edf4ff;border-color:#85afff}
            #batch QPushButton#primary{color:white;background:#3265eb;border-color:#3265eb;font-weight:600}
            #batch QPushButton#primary:hover{background:#224fc9}
            #batch QPushButton#delete{color:#b0384b;background:transparent;border:none}
            #batch QPushButton:disabled,#batch QPushButton#primary:disabled{background:#edf1f9;color:#8b9ab4;border-color:#e4eafa}
            #batch QTableWidget{background:white;color:#213653;border:1px solid #dbe4f2;
                border-radius:10px;outline:none;selection-background-color:#eaf2ff;
                selection-color:#173963;font-size:13px}
            #batch QHeaderView::section{background:#eaf0fb;color:#506886;border:none;padding:7px}
            #batch QProgressBar{background:#dbe6fa;border:none;border-radius:4px;max-height:8px}
            #batch QProgressBar::chunk{background:#3266f4;border-radius:4px}
        """)
        panel = QVBoxLayout(self)
        panel.setContentsMargins(20, 18, 20, 18)
        panel.setSpacing(12)
        head = QHBoxLayout()
        self.heading = QLabel()
        self.heading.setObjectName("heading")
        self.heading.setTextFormat(Qt.PlainText)
        self.heading.setMinimumWidth(0)
        self.summary = QLabel()
        head.addWidget(self.heading, 1)
        head.addWidget(self.summary)
        panel.addLayout(head)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        panel.addWidget(self.progress)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["选择", "素材", "音轨", "状态", "进度"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for column, width in ((0, 58), (2, 68), (3, 140), (4, 75)):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self.buttons)
        self.table.itemSelectionChanged.connect(self.buttons)
        self.table.cellDoubleClicked.connect(self.choose)
        panel.addWidget(self.table, 1)
        controls = QHBoxLayout()
        actions = QHBoxLayout()

        def add(layout, text, fun):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda: fun())
            layout.addWidget(b)
            return b

        self.all = add(controls, "全选", lambda: self.check(True))
        self.none = add(controls, "全不选", lambda: self.check(False))
        self.link = add(controls, "重新定位", self.relocate)
        self.remove = add(controls, "移出队列", self.drop)
        controls.addStretch()
        self.delete = add(controls, "删除项目数据", self.erase)
        self.delete.setObjectName("delete")
        panel.addLayout(controls)
        self.info = QLabel()
        self.info.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        panel.addWidget(self.info)
        self.pause = add(actions, "暂停后续", self.queue.pause_next)
        self.retry = add(actions, "重试选中失败项", lambda: self.start(failed=True))
        actions.addStretch()
        self.resume = add(actions, "继续未完成批次", self.resume_batch)
        self.go = add(actions, "批量生成选中项", self.start)
        self.go.setObjectName("primary")
        panel.addLayout(actions)
        self.located.connect(self.rebound)

    def refresh(self):
        w = self.w
        title = w.project_group.name if w.project_group else "独立视频"
        self.heading.setText(self.heading.fontMetrics().elidedText(title, Qt.ElideRight, max(140, self.width()-410)))
        group = self.queue.members() or w.tasks
        done = sum(t.task.status == "done" for t in group)
        failed = sum(t.task.status == "failed" for t in group)
        percent = self.queue.total()
        self.progress.setValue(percent)
        self.summary.setText(f"已完成 {done}/{len(group)}    失败 {failed}    总进度 {percent}%")
        table = self.table
        items = [t.task.uid for t in w.tasks]
        table.blockSignals(True)
        if items != self.rows:
            states = {uid: table.item(i, 0).checkState() for i, uid in enumerate(self.rows)}
            table.clearContents()
            table.setRowCount(len(items))
            self.rows = items
            for i, t in enumerate(w.tasks):
                for j in range(5):
                    cell = QTableWidgetItem()
                    if j == 0:
                        cell.setFlags(cell.flags() | Qt.ItemIsUserCheckable)
                        cell.setCheckState(states.get(t.task.uid, Qt.Unchecked if t.result else Qt.Checked))
                    if j != 1:
                        cell.setTextAlignment(Qt.AlignCenter)
                    table.setItem(i, j, cell)
            if w.current in w.tasks:
                table.selectRow(w.tasks.index(w.current))
        for i, t in enumerate(w.tasks):
            state = t.task.status
            status = "素材待定位" if t.task.missing else _STATES[state]
            if state in ("running", "paused", "failed") and not t.task.missing:
                status += " · " + _PHASE.get(t.task.phase, "准备")
            for j, text in enumerate((t.path.name, str(t.track+1), status, f"{int(t.task.percent)}%"), 1):
                cell = table.item(i, j)
                cell.setText(text)
                cell.setToolTip(t.note if j == 3 else str(t.path))
            table.item(i, 3).setForeground(QColor(_COLOR.get("failed" if t.task.missing else state, "#576d8c")))
        table.blockSignals(False)
        self.buttons()

    def selected(self):
        return [t for i, t in enumerate(self.w.tasks)
                if self.table.item(i, 0).checkState() == Qt.Checked]

    def current(self):
        i = self.table.currentRow()
        return self.w.tasks[i] if 0 <= i < len(self.w.tasks) else None

    def buttons(self):
        if not hasattr(self, "go"):
            return
        w = self.w
        free = not w.busy and not self.verifying
        clips = self.selected()
        waiting = self.queue.waiting()
        self.go.setEnabled(free and any(not t.result and not t.task.missing for t in clips))
        self.pause.setEnabled(bool(w.busy and w.todo))
        self.resume.setEnabled(bool(free and waiting))
        self.retry.setEnabled(free and any(t.task.status == "failed" and not t.task.missing for t in clips))
        self.remove.setEnabled(bool(free and clips))
        self.delete.setEnabled(bool(free and (w.project_group or w.tasks)))
        t = self.current()
        self.link.setEnabled(bool(free and t))
        if self.verifying:
            msg = "正在核对文件内容…"
        elif t and (t.task.missing or t.task.status in ("failed", "paused")):
            msg = t.note or t.task.problem or "已保存处理进度，可在需要时继续。"
        elif self.queue.paused and waiting:
            msg = "后续任务已暂停。点击「继续未完成批次」时按原顺序接着生成。"
        else:
            msg = f"已选 {len(clips)} 条，按列表顺序处理，自动跳过已完成和找不到的素材。"
        self.info.setText(msg)

    def check(self, on):
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            self.table.item(i, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self.buttons()

    def choose(self, row, column):
        if column != 0 and not self.w.busy and not self.verifying:
            self.w.switch_clip(row)
            if self.w.current.task.missing:
                self.relocate()
            else:
                self.hide()

    def start(self, failed=False):
        clips = [t for t in self.selected() if not t.result and not t.task.missing
                 and (not failed or t.task.status == "failed")]
        self.w.start_items(clips)
        self.refresh()

    def resume_batch(self):
        self.w.start_items(self.queue.waiting(), continuing=True)
        self.refresh()

    def drop(self):
        if self.w.busy or self.verifying:
            return
        w = self.w
        selected = self.selected()
        if not selected:
            return
        ids = {t.task.uid for t in selected}
        w.tasks[:] = [t for t in w.tasks if t.task.uid not in ids]
        if w.last_finished in selected:
            w.last_finished = None
        if w.model_room:
            w.model_room.hide()
        if w.tasks:
            w.choose(w.tasks.index(w.current) if w.current in w.tasks else 0)
        else:
            w.current = None
            w.meter.reset()
            w.loading = True
            w.project.clear()
            w.title_input.clear()
            w.prompt.clear()
            w.kind.setCurrentIndex(0)
            w.audio.clear()
            w.loading = False
        self.queue.forget_removed()
        w.cards()
        w.sync()
        self.refresh()
        self.info.setText(f"已移出 {len(selected)} 条，原素材、进度和导出文件均已保留。")

    def erase(self):
        if self.w.busy or self.verifying:
            return
        w, q = self.w, self.queue
        project = w.project_group
        title = project.name if project else "独立视频"
        if QMessageBox.question(
            self, "删除项目数据",
            f"删除「{title}」的任务记录和本机项目对话？此操作无法撤销。\n保留原素材、进度文件和已导出的字幕。",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        if not q.acquire():
            self.info.setText("项目正在其他窗口中处理。")
            return
        try:
            if q.db:
                q.db.check_version(q.scope)
            if project and project.folder:
                if project.path.resolve() != project.path or project.path.is_symlink():
                    raise ValueError()
                project.path.unlink(missing_ok=True)
            if q.db:
                q.db.delete(q.scope)
            q.memory.pop(q.scope, None)
            for clip in w.tasks:
                q.revisions.pop(clip.task.uid, None)
            q.restoring = True
            if project:
                bar = w.project_bar
                bar.items.pop(project.uid, None)
                bar.catalog.pop(project.uid, None)
                bar.pick.blockSignals(True)
                bar.pick.removeItem(bar.pick.currentIndex())
                bar.pick.blockSignals(False)
                bar.pick.setCurrentIndex(0)
                if bar.active:
                    bar.activate(0)
                bar.save()
            else:
                q.load(None, [])
        except (OSError, ValueError, sqlite3.Error):
            self.info.setText("无法删除本机项目数据，请检查目录权限。")
            return
        finally:
            q.restoring = False
            q.release()
        q.save()
        self.refresh()

    def relocate(self, clip=None):
        t = clip or self.current()
        if self.w.busy or self.verifying or not t:
            return
        path, _ = QFileDialog.getOpenFileName(self, "重新定位 · " + t.path.name, str(t.path.parent))
        if path:
            self.verify(t, Path(path).resolve())

    def verify(self, t, new):
        if any(other is not t and other.path == new for other in self.w.tasks):
            self.info.setText("这份素材已经在当前队列中。")
            return
        q = self.queue
        scope = q.scope
        self.verifying = True
        self.buttons()

        def check():
            try:
                known = q.db.run(scope, t.task.uid).get("full") if q.db else None
                ok = _verified(t, new, known)
            except (OSError, ValueError, sqlite3.Error):
                ok = False
            try:
                self.located.emit((scope, t, new, ok))
            except RuntimeError:
                pass

        Thread(target=check, daemon=True).start()

    def rebound(self, result):
        scope, t, path, ok = result
        self.verifying = False
        self.buttons()
        if self.w.busy or scope != self.queue.scope or t not in self.w.tasks:
            return
        if not ok:
            self.info.setText("文件与原素材不匹配，未修改任务。")
            return
        try:
            _relink_page(t, path)
        except (OSError, ValueError):
            self.info.setText("无法更新复听页的原片地址，未更换素材。")
            return
        t.path, t.task.missing, t.task.problem = path, False, ""
        if not t.result and t.task.status == "failed":
            t.task.status, t.state = "paused", "可续跑"
        t.note = "已重新定位，保留原音轨和进度。"
        self.queue.forget_removed()
        self.w.cards()
        self.w.sync()
        self.refresh()
        self.info.setText(self.queue.problem or t.note)
