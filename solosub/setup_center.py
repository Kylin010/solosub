"""Shared first-use center. Nothing is downloaded, activated or billed on open."""

from __future__ import annotations

import os
from threading import Event, Thread

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import __license__, __version__, panel_setup, resource_install, updates
from .distribution import PORTABLE, RESOURCES, ROOT, IS_LINUX, IS_MAC, OS_LABEL, UNIX_BUNDLE
from .domestic import cost_hint, keys, models, probe
from .domestic.hoist import logo
from .domestic.studio_widgets import Switch

SKIN = """
QDialog {background:#f5f7fb}
QScrollArea, QScrollArea > QWidget > QWidget {background:transparent;border:none;}
QWidget{color:#202c43;font-family:'Microsoft YaHei UI','Segoe UI';font-size:13px}
QLabel{background:transparent;border:none}
QLabel#brand{font-size:21px;font-weight:bold;letter-spacing:-.5px}
QLabel#title{font-size:22px;font-weight:bold}
QLabel#muted{color:#58667d}
QLabel#small{color:#58667d;font-size:12px}
QLabel#bold{font-weight:bold;font-size:14px}
QLabel#good{color:#007760;font-weight:600}
QLabel#error{color:#a03318;font-weight:600}
QLabel#eyebrow{font-weight:600;color:#315bd2;font-size:12px}
QFrame#card{background:#fff;border:1px solid #dae1ef;border-radius:12px}
QFrame#highlight{background:#eaf2ff;border:1px solid #cddfff;border-radius:10px}
QPushButton{background:white;border:1px solid #d5deed;border-radius:7px;padding:6px 13px;min-height:21px;font-weight:500}
QPushButton:hover{background:#f0f5ff;border-color:#95b1ea}
QPushButton#tab{color:#596780;background:transparent;border:1px solid transparent}
QPushButton#tab:checked{color:#1748b6;background:#e5eeff;border-color:#cddfff;font-weight:bold}
QPushButton#primary{color:white;background:#285dd9;border-color:#285dd9;font-weight:600}
QPushButton#primary:hover{background:#194abf}
QPushButton#text{background:transparent;color:#2854bd;border:none;padding:4px 3px}
QPushButton#text:hover{color:#183b94;text-decoration:underline}
QPushButton:disabled,QPushButton#primary:disabled{color:#7a889e;background:#e5eaf2;border-color:#e5eaf2}
QPushButton:focus,QLineEdit:focus{border:1px solid #4774e0}
QLineEdit{background:#f9fbff;min-height:22px;padding:6px 10px;border:1px solid #d7dfec;border-radius:7px}
QProgressBar{border:none;border-radius:4px;background:#e2e9f6}
QProgressBar::chunk{background:#3063db;border-radius:4px}
QCheckBox{spacing:9px;font-weight:600;font-size:15px;min-height:28px}
QCheckBox:disabled{color:#334461}
"""
SERVICES = (
    ("Doubao", "豆包 · 火山方舟", "北京区密钥，负责主听和复听"),
    ("Qwen", "千问 · AI 平台", "按量计费密钥，负责对照听写和联网核词"),
    ("DeepSeek", "DeepSeek", "文字主审，核对专名、标点和语义"),
)


def line(content, style="muted"):
    w = QLabel(content)
    w.setWordWrap(True)
    w.setObjectName(style)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def button(text, handler, style=""):
    w = QPushButton(text)
    w.setObjectName(style)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.setAutoDefault(False)
    w.clicked.connect(handler)
    return w


def row(layout, gap=10):
    q = QHBoxLayout()
    q.setSpacing(gap)
    layout.addLayout(q)
    return q


def card(layout, mode="card"):
    f = QFrame()
    f.setObjectName(mode)
    layout.addWidget(f)
    box = QVBoxLayout(f)
    box.setContentsMargins(16, 13, 16, 13)
    box.setSpacing(8)
    return box


def website(address):
    QDesktopServices.openUrl(QUrl(address))


class Guide(QDialog):
    received = Signal(str, object)

    def __init__(self, parent=None, *, page=0, first=False, management=False):
        super().__init__(parent)
        self.management = management
        self.panel_sync = None
        title = ("版本与更新" if IS_LINUX else "PR 插件与更新") if management else "使用向导"
        self.setWindowTitle("solosub · " + title)
        self.setWindowIcon(QIcon(logo(64)))
        self.setMinimumSize(570, 390)
        screen = self.screen().availableGeometry()
        height = 666 if IS_MAC and not management else 620
        self.resize(min(712, screen.width() - 42), min(height, screen.height() - 62))
        self.setStyleSheet(SKIN)
        self.busy = ""
        self.stop = Event()
        self.first = first
        self.received.connect(self.handle)
        self.fields = {}
        self.check_labels = {}
        self.tested = set()
        self.pending = set()
        self.batch = 0
        self.advance_after_install = False
        box = QVBoxLayout(self)
        box.setContentsMargins(25, 19, 25, 18)
        box.setSpacing(12)
        top = row(box, 8)
        emblem = QLabel()
        emblem.setPixmap(logo(32))
        top.addWidget(emblem)
        top.addWidget(line("solosub", "brand"))
        top.addStretch()
        version = line(OS_LABEL + "   /   v" + __version__, "small")
        version.setWordWrap(False)
        top.addWidget(version)
        nav = row(box, 5)
        self.group = QButtonGroup(self)
        self.pages = QStackedWidget()
        labels = (
            (("统一更新",) if IS_LINUX else ("PR 插件", "统一更新"))
            if management
            else ("01   模型接入", "02   本地模型", "03   开始使用")
        )
        for i, name in enumerate(labels):
            tab = button(name, lambda _, n=i: self.go(n), "tab")
            tab.setCheckable(True)
            self.group.addButton(tab, i)
            nav.addWidget(tab, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(self.pages)
        box.addWidget(self.scroll, 1)
        if management:
            self.client = updates.Client()
            self.latest = self.downloaded = None
            if not IS_LINUX:
                from .panel_sync import controller
                self.panel_sync = controller(QApplication.instance())
                if self.panel_sync is not None:
                    self.panel_sync.changed.connect(self.panel_changed)
                self.premiere_page()
            self.update_page()
            self.refresh_panel()
        else:
            self.keys_page()
            self.models_page()
            self.finish_page()
        self.note = line("", "small")
        self.note.setMinimumHeight(22)
        box.addWidget(self.note)
        bottom = row(box)
        self.exit = button("关闭", self.reject, "text")
        bottom.addWidget(self.exit)
        bottom.addStretch()
        self.skip = button("跳过此步", self.skip_step)
        bottom.addWidget(self.skip)
        self.next = button("继续", self.advance, "primary")
        self.next.setMinimumWidth(105)
        bottom.addWidget(self.next)
        self.go(page)

    def page(self, title, subtitle):
        p = QWidget()
        box = QVBoxLayout(p)
        box.setContentsMargins(0, 2, 0, 2)
        box.setSpacing(10)
        box.addWidget(line(title, "title"))
        box.addWidget(line(subtitle))
        self.pages.addWidget(p)
        return box

    def keys_page(self):
        box = self.page(
            "豆包 + 千问 + DeepSeek + 本地模型",
            "推荐组合 · 在我们测试的国产中文口播方案中，识别成功率最高。",
        )
        box.setSpacing(7)
        self.cost_hint = cost_hint.CostHint()
        self.cost_hint.setVisible(cost_hint.matches(models.preset()))
        box.addWidget(self.cost_hint)
        content = card(box)
        content.setContentsMargins(15, 9, 15, 10)
        content.setSpacing(6)
        for vendor, title, tip in SERVICES:
            name = row(content, 7)
            name.addWidget(line(title, "bold"))
            status = line("", "small")
            status.setWordWrap(False)
            name.addWidget(status)
            self.check_labels[vendor] = status
            if vendor == "Doubao":
                hint = line("开通模型即可，无需另开「豆包搜索」", "small")
                hint.setToolTip(cost_hint.SEARCH)
                name.addWidget(hint, 1)
            else:
                name.addStretch()
            create, _, guide = models.LINKS[vendor]
            name.addWidget(
                button("获取密钥 ↗", lambda _, url=create: website(url), "text")
            )
            name.addWidget(
                button(
                    "开通说明 ↗" if vendor == "Doubao" else "官方说明 ↗",
                    lambda _, url=guide: website(url),
                    "text",
                )
            )
            entry = QLineEdit()
            entry.setAccessibleName(title + " API Key")
            entry.setEchoMode(QLineEdit.EchoMode.Password)
            entry.setMaxLength(512)
            try:
                exists = bool(keys.get(vendor))
            except (OSError, ValueError):
                exists = False
            hint = "已配置，留空保留" if exists else "粘贴 API Key"
            entry.setPlaceholderText(f"{hint}  ·  {tip}")
            entry.textChanged.connect(lambda _, k=vendor: self.changed_key(k))
            content.addWidget(entry)
            self.fields[vendor] = entry
        if IS_MAC:
            from .domestic import mac_credentials

            storage = row(box)
            storage.addWidget(line(mac_credentials.NOTICE, "small"), 1)
            self.migrate = button("迁移旧会话", self.migrate_sessions, "text")
            self.migrate.setToolTip("仅迁移旧项目会话。旧版 API 密钥请重新填写一次。")
            storage.addWidget(self.migrate)
        box.addWidget(line("测试使用合成短音频和固定文本，通过后保存密钥。第三方 API 可能收费。", "small"))
        box.addStretch()

    def migrate_sessions(self):
        if self.busy or not IS_MAC:
            return
        from .domestic import mac_credentials

        if QMessageBox.question(
            self, "迁移旧会话",
            "仅从钥匙串读取旧项目密钥，macOS 可能要求授权。原会话文件不会改动。"
            "\n\nAPI 密钥请重新填写一次。现在迁移吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.task("migration", mac_credentials.migrate_sessions)

    def models_page(self):
        box = self.page(
            "听清字词，对准时间", "在本机运行。建议都勾选。" if IS_LINUX else "在本机运行，工作台和 PR 共用。建议都勾选。"
        )
        info = card(box)
        self.primary = QCheckBox("OmniASR  ·  本地对轴   1.30 GB")
        self.primary.setChecked(True)
        self.primary.setEnabled(False)
        info.addWidget(self.primary)
        info.addWidget(
            line("让字幕跟上原声，保留讲话时的停顿。生成字幕必需。", "small")
        )
        info.addSpacing(7)
        self.extra = QCheckBox("SenseVoice  ·  辅助识别   237 MB")
        self.extra.setChecked(True)
        info.addWidget(self.extra)
        info.addWidget(line("辅助识别语速快、发音含糊的字词。", "small"))
        info.addSpacing(9)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        info.addWidget(self.progress)
        self.resource_note = line("", "small")
        self.resource_note.setToolTip(str(RESOURCES))
        info.addWidget(self.resource_note)
        r = row(info)
        self.local = button("导入离线包", self.import_models)
        self.folder = button("选择已有目录", self.import_folder)
        self.verify = button("校验模型", self.get_models)
        self.pause = button("暂停下载", self.pause_models)
        self.pause.hide()
        for b in (self.local, self.folder, self.verify, self.pause):
            r.addWidget(b)
        r.addStretch()
        box.addStretch()
        self.extra.toggled.connect(self.refresh_models)

    def refresh_models(self):
        primary = resource_install.available()
        extra = resource_install.available(True)
        self.primary.setText(
            "OmniASR  ·  本地对轴   " + ("已安装" if primary else "1.30 GB")
        )
        self.extra.setText(
            "SenseVoice  ·  辅助识别   " + ("已安装" if extra else "237 MB")
        )
        self.extra.setEnabled(not extra and not self.busy)
        if extra and not self.extra.isChecked():
            self.extra.setChecked(True)
        self.resource_note.setText("保存位置  " + str(RESOURCES))
        self.verify.setVisible(primary)
        partial, done, total = resource_install.download_progress(self.extra.isChecked())
        resumable = bool(partial or 0 < done < total)
        if resumable and not self.busy:
            self.progress.setValue(round(done / total * 1000))
            self.resource_note.setText(f"已保留 {done / 1e6:.1f} / {total / 1e6:.1f} MB")
        self.progress.setVisible(self.busy == "models" or resumable)
        if self.pages.currentIndex() == 1:
            self.next.setText(
                "下一步" if self.ready() else "继续下载" if resumable else "下载并继续"
            )
            self.skip.setVisible(not self.ready())

    def ready(self):
        return resource_install.available() and (
            not self.extra.isChecked() or resource_install.available(True)
        )

    def finish_page(self):
        from .welcome import Welcome

        # The last page covers the entire dialog, including the navigation rail.
        self.pages.addWidget(QWidget())
        self.cover = Welcome(self)
        self.cover.hide()
        self.start = self.cover.start
        self.cover.back.connect(lambda: self.go(1))
        self.cover.launch.connect(self.open_workspace)
        self.cover.finished.connect(self.finish_opening)
        self.expand = None

    def finish_opening(self):
        self.busy = ""
        self.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "cover") and self.cover.parentWidget() is self:
            self.cover.setGeometry(self.rect())

    def open_workspace(self):
        if self.busy:
            return
        self.busy = "opening"
        if self.expand is not None:
            self.expand()
        else:
            self.cover.play()

    def premiere_page(self):
        box = self.page(
            "在 Premiere Pro 里直接生成字幕",
            "插件可选。只安装桌面版也能生成字幕，装好面板后无需先打开桌面工作台。",
        )
        info = card(box)
        paths = panel_setup.hosts()
        self.detected = line(
            "检测到  " + "、".join(p.name for p in paths)
            if paths
            else "未在常用目录检测到 Premiere Pro",
            "bold",
        )
        header = row(info)
        header.addWidget(self.detected, 1)
        self.panel_switch = Switch("启用 PR 插件")
        self.panel_switch.setProperty("opus", True)
        self.panel_switch.setFixedWidth(145)
        self.panel_switch.clicked.connect(self.toggle_pr)
        header.addWidget(self.panel_switch)
        details = row(info)
        self.panel_state = line("")
        details.addWidget(self.panel_state, 1)
        self.sync_btn = button("同步插件", self.sync_panel, "primary")
        details.addWidget(self.sync_btn)
        tip = card(box, "highlight")
        tip.addWidget(line("启用后，在 PR 的哪里打开？", "eyebrow"))
        tip.addWidget(line("窗口    ›    扩展（旧版）    ›    solosub 字幕", "bold"))
        tip.addWidget(
            line(
                "重新打开 Premiere Pro 后，从顶部菜单进入。部分版本的入口名为「扩展」。",
                "small",
            )
        )
        actions = card(box)
        actions.addWidget(line("在时间线上生成字幕", "bold"))
        actions.addWidget(line("1. 激活序列，在「生成字幕」选择音轨与范围。"))
        actions.addWidget(line("2. 填写提示词，点击「生成并新建字幕轨」。"))
        actions.addWidget(
            line(
                "支持自动建轨的版本会把成稿放回原序列。若只导入到项目面板，请把 SRT 拖到素材起点。",
                "small",
            )
        )
        box.addStretch()

    def refresh_panel(self):
        if IS_LINUX:
            return
        enabled = panel_setup.enabled()
        self.panel_switch.setChecked(enabled)
        self.panel_switch.setAccessibleName(
            "启用 PR 插件，已开启" if enabled else "启用 PR 插件，已关闭"
        )
        info = panel_setup.status()
        text = {
            "off": "未启用。需要时请先退出 PR，再打开开关。",
            "development": "开发面板，需手动同步。" if enabled else "已安装开发面板，开启后切换到安装版。",
            "unmanaged": "发现手动安装的面板，未自动更改。",
            "modified": "检测到自定义文件，已保留。请先备份，再手动更新。",
            "other": "此面板关联了另一个安装目录，请打开当前安装的 SoloSub。",
            "temporary": "请将 SoloSub 移到「应用程序」后再打开。",
            "newer": "面板版本更高，请使用新版 SoloSub。",
            "upgrade": f"可随工作台更新到 v{__version__}",
            "moved": "工作台位置已变，可重新关联。",
            "another_copy": "当前使用另一份 SoloSub，可切换到这份。",
            "current": "已同步，后续跟随工作台更新。",
        }.get(info.state, "未启用")
        dev = info.state == "development" and enabled
        if self.panel_sync and self.panel_sync.waiting and info.can_sync:
            text = "等待 PR 退出，保持 SoloSub 打开即可。"
        prefix = f"PR 插件 v{info.installed}  ·  " if info.installed else "PR 插件  ·  "
        self.panel_state.setText(prefix + text)
        for action in (self.sync_btn, self.sync_update):
            action.setVisible(dev or (info.can_sync and self.panel_sync is not None))
            action.setEnabled(not self.busy and not (self.panel_sync and self.panel_sync.waiting))
            action.setText("切换到此版本" if info.state == "another_copy" else "同步插件")
        self.panel_summary.setText(prefix + text)

    def panel_changed(self, status, note):
        self.refresh_panel()
        if note:
            self.message(note, status.state in ("failed", "modified"))
        elif status.state == "current":
            self.message("PR 插件已与工作台同步。")

    def sync_panel(self):
        if self.busy:
            return
        if self.panel_sync:
            self.sync_btn.setEnabled(False)
            self.sync_update.setEnabled(False)
            self.message("正在核对 PR 插件…")
            self.panel_sync.start(manual=True)
        elif panel_setup.enabled() and panel_setup.status().state == "development":
            self.toggle_pr(True)

    def update_page(self):
        box = self.page(
            "工作台更新" if IS_LINUX else "工作台和插件一起更新",
            "更新保留本机模型和密钥。" if IS_LINUX else
            "更新 SoloSub 时，已启用的 PR 插件会一起更新。模型、密钥和项目保留。",
        )
        group = card(box)
        version_row = row(group)
        version_row.addWidget(line(f"SoloSub  v{__version__}", "bold"), 1)
        if not IS_LINUX:
            self.sync_update = button("同步插件", self.sync_panel, "primary")
            version_row.addWidget(self.sync_update)
            self.panel_summary = line("", "muted")
            group.addWidget(self.panel_summary)
        self.release = line(
            "点击「检查更新」查看可用版本。"
            if updates.REPOSITORY
            else "在线更新尚未开放，可使用新版应用更新。"
        )
        group.addWidget(self.release)
        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 1000)
        self.update_progress.setTextVisible(False)
        self.update_progress.setFixedHeight(8)
        self.update_progress.hide()
        group.addWidget(self.update_progress)
        row_ = row(group)
        self.check = button("检查更新", self.check_update, "primary")
        self.check.setVisible(bool(updates.REPOSITORY))
        row_.addWidget(self.check)
        from .managed import previous_build

        self.backup = button("回退到上一版", self.restore_version)
        self.backup.setVisible(previous_build() is not None)
        row_.addWidget(self.backup)
        if updates.REPOSITORY:
            row_.addWidget(
                button("打开发布页 ↗", lambda: website(updates.WEB + "/latest"), "text")
            )
        row_.addStretch()
        box.addWidget(
            line(
                "关闭应用后，将新版本解压到新的目录即可。模型和项目保留在用户目录里。" if IS_LINUX else
                "保存工程并退出 PR 和 SoloSub。替换「应用程序」里的 SoloSub.app，打开一次新版即可同步。" if IS_MAC else
                "直接运行新版安装包即可。若 PR 正在运行，保存工程并退出 PR，安装会自动继续。",
                "small",
            )
        )
        legal = card(box)
        legal.addWidget(line(f"solosub  ·  {__license__}", "bold"))
        legal.addWidget(
            line(
                "本程序仅按 AGPL 第 3 版授权，依法不提供担保。第三方组件另有许可。",
                "small",
            )
        )
        self.license_button = button("查看许可与源码说明", self.show_notices, "text")
        legal.addWidget(self.license_button, 0, Qt.AlignLeft)
        box.addStretch()

    def show_notices(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("solosub · 许可与源码")
        dialog.resize(self.size())
        layout = QVBoxLayout(dialog)
        nav = row(layout)
        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setAccessibleName("许可正文")
        layout.addWidget(body)
        message = f"发行版对应的程序源码包为 solosub-v{__version__}-source.zip。"
        layout.addWidget(line(message, "small"))

        def display(name):
            try:
                body.setPlainText((ROOT / name).read_text("utf-8-sig"))
            except OSError:
                body.setPlainText("未找到本地许可文件。请检查安装目录。")

        for caption, name in (
            ("项目声明", "NOTICE.md"),
            ("AGPL 全文", "LICENSE"),
            ("第三方组件", "THIRD_PARTY.md"),
        ):
            nav.addWidget(button(caption, lambda _, f=name: display(f)))
        nav.addStretch()
        nav.addWidget(button("关闭", dialog.accept, "primary"))
        display("NOTICE.md")
        dialog.exec()
        dialog.deleteLater()

    def message(self, text="", error=False):
        self.note.setText(text)
        self.note.setObjectName("error" if error else "good")
        self.note.style().unpolish(self.note)
        self.note.style().polish(self.note)

    def skip_step(self):
        if not self.busy and not self.management:
            self.go(min(2, self.pages.currentIndex() + 1))

    def go(self, index):
        if self.busy or not 0 <= index < self.pages.count():
            return
        self.pages.setCurrentIndex(index)
        if not self.management:
            self.cover.setVisible(index == 2)
            if index == 2:
                self.cover.setGeometry(self.rect())
                self.cover.raise_()
        self.scroll.verticalScrollBar().setValue(0)
        self.group.button(index).setChecked(True)
        self.message()
        self.exit.setVisible(not self.management and index != 2)
        self.skip.setVisible(not self.management and index != 2)
        self.next.setVisible(self.management or index != 2)
        self.note.setVisible(self.management or index != 2)
        if self.management:
            self.next.setText("完成")
            self.refresh_panel()
            if index == 0 and not IS_LINUX:
                self.refresh_panel()
            return
        self.exit.setText("暂不设置，进入工作台" if self.first else "关闭向导")
        if index == 0:
            self.next.setText("测试并继续")
        elif index == 1:
            self.refresh_models()
        else:
            self.start.setFocus()

    def changed_key(self, vendor):
        self.tested.discard(vendor)
        self.check_labels[vendor].clear()
        self.check_labels[vendor].setToolTip("")
        if hasattr(self, "next") and not self.busy:
            self.message()
            self.next.setText("测试并继续")

    def result_label(self, vendor, text, style="small", tip=""):
        label = self.check_labels[vendor]
        label.setText(text)
        label.setToolTip(tip)
        label.setObjectName(style)
        label.style().unpolish(label)
        label.style().polish(label)

    def test_keys(self):
        # The recommendation always checks the three official services, never a
        # previously configured custom endpoint or the user's current recording.
        plan = models.preset("domestic")
        jobs = {}
        for vendor, name, _ in SERVICES:
            if vendor in self.tested:
                continue
            raw = self.fields[vendor].text().strip()
            try:
                if raw:
                    key = keys.valid(vendor, raw)
                    if (
                        any(os.getenv(n) for n in keys.SOURCES[vendor])
                        and keys.get(vendor) != key
                    ):
                        raise ValueError(
                            "当前由环境变量指定密钥。请先修改环境变量或留空。"
                        )
                else:
                    key = keys.get(vendor)
            except (OSError, ValueError) as exc:
                self.result_label(vendor, "请检查密钥", "error")
                self.message(
                    name
                    + " · "
                    + (
                        str(exc)
                        if isinstance(exc, ValueError)
                        else "无法读取本机密钥。"
                    ),
                    True,
                )
                self.fields[vendor].setFocus()
                return
            if key:
                jobs[vendor] = (
                    [(k, r) for k, r in plan.items() if r.vendor == vendor],
                    key,
                )
        if not jobs:
            if self.tested:
                self.go(1)
            else:
                self.message("填入密钥后再测试，或点击「跳过此步」。", True)
            return
        self.batch += 1
        ticket = self.batch
        cancelled = self.stop = Event()
        self.pending = set(jobs)
        self.activity("test")
        self.next.setText("测试中…")
        self.message("正在测试推荐模型…")

        def run(vendor, roles, key):
            try:
                checks = probe.results(roles, key, cancelled=cancelled.is_set)
            except Exception:  # noqa: BLE001 - no provider response or credential goes into the UI
                checks = []
            if not cancelled.is_set():
                try:
                    self.received.emit("tested", (ticket, vendor, checks))
                except (
                    RuntimeError
                ):  # The window was closed while an HTTP request was returning.
                    return

        for vendor, (roles, key) in jobs.items():
            self.result_label(vendor, "测试中…")
            Thread(target=run, args=(vendor, roles, key), daemon=True).start()

    def tested_key(self, ticket, vendor, checks):
        if ticket != self.batch or vendor not in self.pending:
            return
        self.pending.remove(vendor)
        entry = self.fields[vendor]
        failed = next((item for item in checks if not item.ok), None)
        if failed or not checks:
            role = models.ROLES[failed.role][0] if failed else "连接"
            detail = (
                failed.model + " · " + failed.message
                if failed
                else "请检查网络和模型权限。"
            )
            self.result_label(vendor, role + "未通过", "error", detail)
        else:
            try:
                if entry.text().strip():
                    keys.install(vendor, entry.text().strip(), replace=True)
                    entry.clear()
                    entry.setPlaceholderText("已保存在本机，留空保留" if IS_MAC else "已加密保存，留空保留")
                self.tested.add(vendor)
                self.result_label(
                    vendor,
                    "已通过",
                    "good",
                    "\n".join(i.model + " · " + i.message for i in checks),
                )
            except (OSError, ValueError, RuntimeError):
                self.result_label(
                    vendor, "保存失败", "error", "请检查当前账户的写入权限。"
                )
        if self.pending:
            return
        self.activity("")
        if any(
            l.objectName() == "error" and l.text() for l in self.check_labels.values()
        ):
            self.next.setText("重试未通过项")
            problem = next(
                (f"{name} · {label.toolTip()}" for vendor, name, _ in SERVICES
                 if (label := self.check_labels[vendor]).objectName() == "error" and label.toolTip()),
                "测试未完成，请重试。"
            )
            self.message(problem[:155], True)
        else:
            self.go(1)
            self.message(f"已通过 {len(self.tested)} 家服务的模型测试。")

    def stop_tests(self):
        self.stop.set()
        self.batch += 1
        for vendor in self.pending:
            self.result_label(vendor, "已取消")
        self.pending.clear()
        self.activity("")
        self.next.setText("测试并继续")
        self.message("已停止后续测试。")

    def restore_version(self):
        from PySide6.QtWidgets import QMessageBox

        from .managed import rollback

        if (
            QMessageBox.question(
                self,
                "切回上一个版本",
                "请先保存工作并退出 PR。切回后，重新打开工作台和已选装的插件将使用上一版。是否继续？",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.task("rollback", rollback)

    def advance(self):
        if self.busy:
            return
        if self.management:
            self.accept()
        elif self.pages.currentIndex() == 0:
            self.test_keys()
        elif self.pages.currentIndex() == 1 and not self.ready():
            self.get_models(advance=True)
        else:
            self.go(2)

    def activity(self, name):
        self.busy = name
        active = not name
        for w in (*self.group.buttons(), self.next, self.skip, self.exit):
            w.setEnabled(active)
        if self.management:
            for w in (self.backup, self.check, *(() if IS_LINUX else (self.panel_switch, self.sync_btn, self.sync_update))):
                w.setEnabled(active)
            if active:
                self.refresh_panel()
            return
        for w in (
            *self.fields.values(),
            *((self.migrate,) if IS_MAC else ()),
            self.local,
            self.folder,
            self.verify,
            self.extra,
        ):
            w.setEnabled(active)
        self.pause.setVisible(name == "models")
        self.progress.setVisible(name == "models")
        self.extra.setEnabled(active and not resource_install.available(True))
        self.exit.setEnabled(active or name == "test")
        self.exit.setText(
            "停止测试"
            if name == "test"
            else ("暂不设置，进入工作台" if self.first else "关闭向导")
        )

    def pause_models(self):
        if self.busy == "models":
            self.stop.set()
            self.pause.setEnabled(False)
            self.message("正在暂停，等待当前文件操作结束…")

    def task(self, name, fn, *, cancelled=None):
        if self.busy:
            return
        self.stop = cancelled if cancelled is not None else Event()
        self.activity(name)
        self.message("正在处理，请稍候…")

        def execute():
            try:
                value = fn()
            except InterruptedError as e:
                self.received.emit("paused" if name == "models" else "error", str(e)[:160])
            except (
                resource_install.ModelError,
                updates.UpdateError,
                ValueError,
            ) as e:
                self.received.emit("error", str(e)[:160])
            except Exception as exc:  # noqa: BLE001 - do not expose signed links, paths or command lines.
                self.received.emit(
                    "error",
                    f"操作未完成（{type(exc).__name__}），请检查磁盘空间和写入权限。",
                )
            else:
                self.received.emit(name, value)

        Thread(target=execute, daemon=True).start()

    def handle(self, name, item):
        if name == "tested":
            self.tested_key(*item)
            return
        if name == "progress":
            n, total, file = item
            bar = self.progress if self.busy == "models" else self.update_progress
            bar.setValue(round(n / total * 1000))
            msg = f"{n / 1e6:.1f} / {total / 1e6:.1f} MB   ·   {file}"
            (self.resource_note if self.busy == "models" else self.release).setText(msg)
            return
        self.activity("")
        if name == "paused":
            self.refresh_models()
            self.message(item)
        elif name == "error":
            if self.management:
                self.refresh_panel()
            else:
                self.refresh_models()
            self.message(item, True)
        elif name == "migration":
            from .domestic.project_bar import ProjectBar

            for widget in QApplication.allWidgets():
                if isinstance(widget, ProjectBar):
                    widget.reload_histories()
            self.message(item)
        elif name == "rollback":
            self.backup.hide()
            self.message(f"已切回 v{item}。请退出后重新打开工作台。")
        elif name == "models":
            self.refresh_models()
            if self.advance_after_install and self.ready():
                self.go(2)
            else:
                self.message("本地模型已就绪。")
        elif name == "disabled":
            self.refresh_panel()
            self.message("PR 插件已停用。桌面工作台仍可独立使用。")
        elif name == "panel":
            self.refresh_panel()
            self.message("PR 插件已启用。" + panel_setup.WHERE)
        elif name == "latest":
            self.latest = item
            if item.newer:
                self.release.setText(
                    f"发现 v{item.number}   ·   {item.archive.size / 1e6:.1f} MB\n"
                    + item.notes[:210]
                )
                self.check.setText("下载并打开安装器" if item.archive.name.lower().endswith(".exe") else "下载更新")
                self.message("下载后会核对安装包和校验单。")
            else:
                self.release.setText(
                    f"当前版本 v{__version__}，最新发布 v{item.number}。"
                )
                self.message("当前版本已是最新或更高。")
        elif name == "download":
            self.downloaded = item
            self.update_progress.setValue(1000)
            self.release.setText(
                f"v{self.latest.number} 校验通过。请先保存工作，确认后再安装。"
            )
            self.check.setText(
                "打开安装程序" if item.suffix.lower() == ".exe" else "打开更新目录"
            )
            self.message("尚未修改任何已安装的程序。")
            if item.suffix.lower() == ".exe":
                self.check_update()

    def get_models(self, checked=False, *, source=None, advance=False):
        if self.busy:
            return
        cancelled = Event()
        self.advance_after_install = advance
        if self.progress.isHidden():
            self.progress.setValue(0)
        selected = [False, True] if self.extra.isChecked() else [False]
        todo = [
            x
            for x in selected
            if (not resource_install.available(x) or (not advance and not source))
        ]

        def run():
            sizes = {
                extra: sum(r.size for r in resource_install.resources(extra))
                for extra in selected
            }
            total = sum(sizes.values())
            done = 0
            for extra in selected:
                if extra in todo:

                    def progress(n, size, file, offset=done):
                        self.received.emit("progress", (n + offset, total, file))

                    resource_install.install(
                        extra, source=source, report=progress, stopped=cancelled.is_set
                    )
                done += sizes[extra]

        self.pause.setText("暂停导入" if source else "暂停下载")
        self.pause.setEnabled(True)
        self.task("models", run, cancelled=cancelled)

    def import_models(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "选择离线资源包", "", "离线资源包 (*.zip)"
        )
        if selected:
            self.get_models(source=selected)

    def import_folder(self):
        selected = QFileDialog.getExistingDirectory(self, "选择已有模型目录")
        if selected:
            self.get_models(source=selected)

    def toggle_pr(self, enabled):
        self.panel_switch.setChecked(panel_setup.enabled())
        if not enabled:
            self.task("disabled", panel_setup.disable)
            return

        def install():
            if PORTABLE or IS_MAC and UNIX_BUNDLE:
                return panel_setup.install()
            from tools.install_premiere import host_dir, install

            if panel_setup.running():
                raise ValueError("请先保存并退出 PR，再点击安装。")
            return install(panel_setup.PANEL.parent, host=host_dir())

        self.task("panel", install)

    def check_update(self):
        if self.downloaded:
            item = self.downloaded
            try:
                self.latest.archive.check(item)
                if item.suffix.lower() == ".exe":
                    import subprocess

                    subprocess.Popen([str(item)], cwd=item.parent, close_fds=True)
                    self.message("已打开安装向导。请先保存工程并退出 PR。")
                else:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(item.parent)))
            except (OSError, updates.UpdateError):
                self.message("更新包不可用，请重新校验下载。", True)
                self.downloaded = None
                self.check.setText("重新下载")
        elif self.latest and self.latest.newer:
            self.update_progress.show()

            def download():
                return self.client.download(
                    self.latest,
                    progress=lambda n, total: self.received.emit(
                        "progress", (n, total, "正在下载")
                    ),
                )

            self.task("download", download)
        else:
            self.task("latest", self.client.latest)

    def reject(self):
        if self.busy == "opening":
            return
        if not self.management and self.pages.currentIndex() == 2:
            self.go(1)
            return
        if self.busy == "test":
            self.stop_tests()
            return
        if self.busy:
            self.message("请先暂停下载或等待当前步骤完成。", True)
            return
        super().reject()

    def closeEvent(self, event):
        if self.busy == "test":
            self.stop_tests()
        if self.busy:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)
