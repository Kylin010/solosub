"""Explicitly group videos. The ungrouped queue never participates in a shared thread."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from ..distribution import IS_MAC, USER
from ..project_session import Project
from .studio_widgets import Combo


class ProjectBar(QFrame):
    switched = Signal(object, object)
    renamed = Signal()

    def __init__(self, store, videos):
        super().__init__()
        self.setObjectName("ssProjects")
        self.store, self.videos = store, videos
        self.folder = (USER / "projects") if store is not None else None
        self.catalog = {}
        self.items = {}
        self.active = None
        self.copy_queue = False
        if store:
            try:
                saved = json.loads(store.value("videoProjectsV1", "{}"))
                self.catalog = {
                    uid: v
                    for uid, v in saved.items()
                    if re.fullmatch("[a-f0-9]{32}", uid)
                    and isinstance(v, dict)
                    and isinstance(v.get("name"), str)
                    and isinstance(v.get("media"), list)
                }
            except (TypeError, ValueError, AttributeError):
                pass
        lay = QHBoxLayout(self)
        lay.setContentsMargins(17, 3, 16, 6)
        lay.setSpacing(8)
        self.pick = Combo()
        self.pick.setFixedSize(175, 32)
        self.pick.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.pick.setAccessibleName("视频项目")
        self.pick.addItem("独立视频", "")
        for k, v in self.catalog.items():
            self.pick.addItem(v["name"], k)
        self.create = QPushButton("＋ 新建项目")
        self.edit = QPushButton("改名")
        self.edit.setEnabled(False)
        self.hint = QLabel()
        self.hint.setObjectName("shareHint")
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setMinimumWidth(30)
        lay.addWidget(self.pick)
        lay.addWidget(self.create)
        lay.addWidget(self.edit)
        lay.addWidget(self.hint, 1)
        self.batch = QPushButton("批量处理")
        self.batch.setObjectName("batchEntry")
        self.batch.setToolTip("选择要生成的素材，查看进度、续跑或重试")
        lay.addWidget(self.batch)
        self._hint()
        self.setStyleSheet("""
            QFrame#ssProjects{background:#f1f5fb;border:0}
            #ssProjects QLabel#shareHint{font-size:12px;color:#456282;border:0;background:transparent}
            #ssProjects QComboBox,#ssProjects QPushButton {background:white;color:#1f477b;border:1px solid #d4dfef;
                 border-radius:7px;padding:4px 9px;font:13px "Microsoft YaHei UI";min-height:21px;}
            #ssProjects QPushButton:hover{background:#eaf2ff;color:#195bda}
            #ssProjects QPushButton#batchEntry{color:#205aca;background:#e5efff;border-color:#cadaff;font-weight:600}
            #ssProjects QPushButton#batchEntry:hover{background:#d6e7ff}
            #ssProjects QPushButton:disabled{color:#8b9db4;background:#eef3f9}
        """)
        self.create.clicked.connect(lambda: self.dialog(False))
        self.edit.clicked.connect(lambda: self.dialog(True))
        self.pick.currentIndexChanged.connect(self.activate)

    def _hint(self):
        text = (
            "同一项目，同一模型沿用对话。每条视频单独出稿。"
            if self.active
            else "每条视频独立对话。需要跨视频沿用上下文时请新建项目。"
        )
        self.hint.setText(text)
        self.hint.setToolTip(text + " 纯语音识别和本地对轴没有多轮对话。")
        if self.active and self.active.notice:
            self.hint.setText(self.active.notice)
            self.hint.setToolTip(self.active.notice)

    def reload_histories(self):
        for project in self.items.values():
            project.retry_history()
        self._hint()

    def save(self, paths=None):
        if self.active and paths is not None:
            self.catalog[self.active.uid]["media"] = [str(p) for p in paths]
        if self.store:
            self.store.setValue(
                "videoProjectsV1", json.dumps(self.catalog, ensure_ascii=False)
            )
            self.store.sync()

    def dialog(self, rename):
        if rename and not self.active:
            return
        w = QDialog(self.window())
        w.setWindowTitle("修改项目名称" if rename else "新建视频项目")
        w.setMinimumWidth(430)
        v = QVBoxLayout(w)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(14)
        v.addWidget(QLabel("项目名称"))
        field = QLineEdit(self.active.name if rename else "")
        field.setPlaceholderText("例如 杭州旅行系列")
        field.setMaxLength(48)
        v.addWidget(field)
        info = QLabel(
            "同一项目的同一模型沿用对话和近期文字。视频独立生成，不会自动开始。项目列表保存在本机。"
        )
        info.setWordWrap(True)
        v.addWidget(info)
        take = QCheckBox("包含当前队列中的视频")
        take.setChecked(bool(self.videos()))
        take.setVisible(not rename and bool(self.videos()))
        v.addWidget(take)
        v.addWidget(
            QLabel(
                "改名不会改变已有会话或移动文件。"
                if rename
                else "只加入你希望共享上下文的视频。"
            )
        )
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        no = QPushButton("取消")
        yes = QPushButton("保存" if rename else "创建")
        yes.setDefault(True)
        no.clicked.connect(w.reject)

        def apply():
            try:
                self.apply(field.text(), rename, False if rename else take.isChecked())
            except ValueError as exc:
                QMessageBox.information(w, "请检查名称", str(exc))
                return
            w.accept()

        yes.clicked.connect(apply)
        buttons.addWidget(no)
        buttons.addWidget(yes)
        v.addLayout(buttons)
        field.selectAll()
        field.setFocus()
        w.exec()

    def apply(self, name, rename=False, include=False):
        name = name.strip()
        if not name or len(name) > 48 or not name.isprintable():
            raise ValueError("项目名称请使用 1 到 48 个字。")
        if name == "独立视频" or any(
            v["name"].casefold() == name.casefold()
            for k, v in self.catalog.items()
            if not rename or not self.active or k != self.active.uid
        ):
            raise ValueError("项目名称已使用，请换一个。")
        if rename:
            if not self.active:
                return
            self.active.name = name
            self.catalog[self.active.uid]["name"] = name
            self.pick.setItemText(self.pick.currentIndex(), name)
            self.renamed.emit()
        else:
            project = Project(name, folder=self.folder)
            self.items[project.uid] = project
            self.catalog[project.uid] = {
                "name": name,
                "media": [str(p) for p in self.videos()] if include else [],
            }
            self.pick.addItem(name, project.uid)
            self.copy_queue = include
            try:
                self.pick.setCurrentIndex(self.pick.count() - 1)
            finally:
                self.copy_queue = False
        self.save()

    def activate(self, index):
        uid = self.pick.itemData(index)
        if uid:
            if uid not in self.items:
                self.items[uid] = Project(self.catalog[uid]["name"], uid, self.folder)
            elif IS_MAC:
                self.items[uid].retry_history()
            self.active = self.items[uid]
        else:
            self.active = None
        self.edit.setEnabled(bool(uid))
        self._hint()
        files = [
            Path(p)
            for p in self.catalog.get(uid, {}).get("media", [])
            if isinstance(p, str)
            and Path(p).is_absolute()
            and not p.startswith(("\\\\", "//"))
        ]
        self.switched.emit(self.active, files)
