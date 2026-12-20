"""Confirmation UI for proposed subtitle edits, including pending generation jobs."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..captions import timestamp
from .chat_edits import Change, Document, hits, rewrite


def _label(value):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setText(value)
    label.setWordWrap(True)
    return label


def error_text(exc):
    if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
        return str(exc)[:170]
    return "无法更新成稿，请检查文件权限、格式和占用情况。"


ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AssertionError, sqlite3.Error)


class Review(QDialog):
    def __init__(self, room, editor, proposals=()):
        super().__init__(room)
        editor.check()
        self.editor = editor
        clip = editor.clip
        self.doc = Document(clip) if clip.result else None
        self.changes = list(proposals)
        self.message = ""
        self.receipt = ""
        self.setObjectName("changeDraft")
        self.setWindowTitle("改稿 · " + clip.path.name)
        self.resize(730, 510)
        self.setMinimumSize(610, 430)
        self.setStyleSheet("""
          #changeDraft{background:#f4f7fd}
          #changeDraft QLabel,#changeDraft QCheckBox{color:#324e73;font-size:14px;background:none}
          #changeDraft QLabel#main{font-size:19px;color:#102e59;font-weight:650}
          #changeDraft QLabel#status{font-size:13px;color:#456288}
          #changeDraft QLineEdit,#changeDraft QTableWidget{background:white;color:#14294d;
              border:1px solid #d8e2f1;border-radius:9px;padding:6px;font-size:15px}
          #changeDraft QLineEdit:focus{border:1px solid #5188f6}
          #changeDraft QTableWidget{selection-background-color:#edf4ff;selection-color:#123461}
          #changeDraft QHeaderView::section{background:#eef4ff;color:#43628f;border:0;padding:6px}
          #changeDraft QPushButton{border:1px solid #d0dff7;border-radius:8px;
              color:#2354a2;background:white;padding:7px 14px;font-size:14px}
          #changeDraft QPushButton:hover{background:#e3edff}
          #changeDraft QPushButton#primary{color:white;background:#2d64ee;border-color:#2d64ee}
          #changeDraft QPushButton#primary:disabled{background:#c0cdec;border-color:#c0cdec}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(12)
        heading = _label("确认修改字幕" if self.doc else "给这条素材添加纠错")
        heading.setObjectName("main")
        box.addWidget(heading)
        box.addWidget(_label(clip.title or clip.path.name))
        form = QHBoxLayout()
        self.old = QLineEdit()
        self.new = QLineEdit()
        self.old.setPlaceholderText("原文")
        self.new.setPlaceholderText("改成")
        for field in (self.old, self.new):
            field.setMaxLength(360)
        form.addWidget(self.old)
        form.addWidget(_label("→"))
        form.addWidget(self.new)
        check = QPushButton("查找")
        check.setDefault(True)
        check.clicked.connect(self.lookup)
        form.addWidget(check)
        box.addLayout(form)
        if len(self.changes) == 1:
            self.old.setText(self.changes[0].before)
            self.new.setText(self.changes[0].after)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["选用", "位置", "原文", "修改后"])
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(1, 102)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.itemChanged.connect(self.changed)
        box.addWidget(self.table, 1)
        self.learn = QCheckBox("记住本次勾选的专名，供这个项目后续视频参考")
        self.learn.setVisible(bool(editor.w.project_group))
        self.learn.toggled.connect(self.changed)
        box.addWidget(self.learn)
        self.info = _label("")
        self.info.setObjectName("status")
        box.addWidget(self.info)
        foot = QHBoxLayout()
        self.toggle = QPushButton("全选")
        self.toggle.setAutoDefault(False)
        self.toggle.clicked.connect(self.toggle_rows)
        foot.addWidget(self.toggle)
        foot.addStretch()
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        self.apply_btn = QPushButton("应用到成稿" if self.doc else "生成后自动应用")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.setAutoDefault(False)
        self.apply_btn.clicked.connect(self.commit)
        foot.addWidget(self.apply_btn)
        box.addLayout(foot)
        self.fill()
        self.old.textEdited.connect(self.dirty)
        self.new.textEdited.connect(self.dirty)

    def dirty(self):
        self.apply_btn.setEnabled(False)
        self.info.setText("点击查找，核对新文字。")

    def lookup(self):
        try:
            self.changes = [Change(self.old.text().strip(), self.new.text().strip())]
            self.fill()
        except ValueError as e:
            self.info.setText(str(e))

    def fill(self):
        table = self.table
        table.blockSignals(True)
        table.setRowCount(0)
        self.entries = []
        for change in self.changes:
            matches = hits(self.doc.rows, change) if self.doc else []
            for hit in matches or [None]:
                active = not self.doc or hit is not None
                marked = active and (change.at is None or len(matches) <= 1)
                before, after = change.before, change.after
                label = "未找到" if self.doc else "待生成"
                if hit:
                    label = timestamp(hit.start).split(",")[0]
                    before = hit.text
                    i, _, j, _ = hit.span
                    try:
                        near = replace(hit, span=(0, hit.span[1], j-i, hit.span[3]))
                        after = "\n".join(row[2] for row in rewrite(self.doc.rows[i:j+1], [near]))
                    except ValueError:
                        label, active, marked = "需调轴", False, False
                elif change.at is not None:
                    label = timestamp(change.at).split(",")[0] if not self.doc else "未找到"
                i = table.rowCount()
                table.insertRow(i)
                self.entries.append((change, hit))
                for col, text in enumerate(("", label, before, after)):
                    cell = QTableWidgetItem(text)
                    cell.setToolTip(text)
                    if col == 0:
                        cell.setFlags(cell.flags() | Qt.ItemIsUserCheckable)
                        cell.setCheckState(Qt.Checked if marked else Qt.Unchecked)
                        if not active and not self.editor.w.project_group:
                            cell.setFlags(Qt.NoItemFlags)
                    if col == 3:
                        cell.setForeground(QColor("#076750"))
                    if col == 1:
                        cell.setTextAlignment(Qt.AlignCenter)
                    table.setItem(i, col, cell)
        table.resizeRowsToContents()
        table.blockSignals(False)
        self.changed()

    def selected(self):
        return [row for i, row in enumerate(self.entries) if self.table.item(i, 0).checkState() == Qt.Checked]

    def toggle_rows(self):
        mark = Qt.Unchecked if len(self.selected()) == len(self.entries) else Qt.Checked
        self.table.blockSignals(True)
        for i in range(len(self.entries)):
            box = self.table.item(i, 0)
            if box.flags() & Qt.ItemIsEnabled:
                box.setCheckState(mark)
        self.table.blockSignals(False)
        self.changed()

    def changed(self):
        selected = self.selected()
        valid = bool(selected)
        if self.doc:
            count = sum(hit is not None for _, hit in selected)
            valid &= len(selected) == count or self.learn.isChecked()
            label = f"勾选 {count} 处，同步成稿和复听页，保留初听和时间轴。"
            if count == 0 and self.learn.isChecked() and selected:
                label = "仅保存项目写法，当前字幕不变。"
            self.apply_btn.setText("应用到成稿" if count else "保存项目写法")
        else:
            label = "生成后只替换本片完全匹配的原文。未找到的词会留待核对。"
        if not self.entries:
            label = "输入原文和改文，点击查找。"
        elif not selected:
            label = "请核对原文和位置，勾选要改的条目。"
        self.info.setText(label)
        self.toggle.setText("全不选" if selected and len(selected) == len(self.entries) else "全选")
        self.apply_btn.setEnabled(valid)

    def commit(self):
        chosen = self.selected()
        selected = [h for _, h in chosen if h]
        changes = list(dict.fromkeys(c for c, _ in chosen))
        pending = None
        if not self.doc:
            if self.editor.clip.result:
                self.info.setText("字幕刚刚生成，请重新打开改稿核对实际位置。")
                return
            pending = list(self.editor.clip.task.pending_edits)
            for item in changes:
                if asdict(item) not in pending:
                    pending.append(asdict(item))
        elif self.editor.clip.task.pending_edits:
            used = [asdict(h.change) for h in selected]
            pending = [c for c in self.editor.clip.task.pending_edits if c not in used]
        try:
            self.editor.apply(self.doc, selected, remember=changes if self.learn.isChecked() else (), pending=pending)
        except ERRORS as exc:
            self.info.setText(error_text(exc))
            return
        self.message = (f"已修改 {len(selected)} 处，重新打开复听页可见。" if selected else
                        "已加入本片，生成后应用。" if not self.doc else "已保存项目写法。")
        summary = [f"「{c.before}」 → 「{c.after}」" for c in changes]
        if self.learn.isChecked() and selected:
            summary.append("已作为本项目后续视频的写法提示。")
        self.receipt = self.message + "\n" + "\n".join(summary)
        self.accept()


def undo(room, editor):
    if QMessageBox.question(room, "撤销改稿", "撤销这条素材最近一次确认的修改？",
                            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes:
        editor.undo()
        return True
    return False
