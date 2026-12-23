"""A single editable model plan shared by guide, advanced controls, and engine."""

from __future__ import annotations

import os
from threading import Thread

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QSizePolicy,
    QTabBar,
    QWidget,
)

from .. import support
from ..distribution import IS_LINUX, IS_MAC, OS_LABEL
from . import cost_hint, models, opus_layout, probe, reasoning
from .hoist import graphic, icon
from .keys import SOURCES, get, install, valid
from .launch import error_message, split_terms
from .placement import Placement
from .studio_widgets import Combo, GapControl, button, label, row, rule, stack

SKIN = opus_layout.settings_base() + """
#ssSettings {background:#F2F4F7;}
#ssSettings QWidget {font-family:'Microsoft YaHei UI','Segoe UI';font-size:13px;color:#1E2430;}
#ssSettings QLabel {background:transparent;border:none;}
#ssSettings QLabel#h1 {font-size:20px;color:#121722;font-weight:700}
#ssSettings QLabel#h2 {font-size:16px;font-weight:700;color:#162036}
#ssSettings QLabel#caption {font-size:14px;color:#1E2430;font-weight:600}
#ssSettings QLabel#muted {font-size:13px;color:#5E6778}
#ssSettings QLabel#small {font-size:12px;color:#606D82}
#ssSettings QLabel#modelId {font:13px "Segoe UI";color:#525E77}
#ssSettings QLabel#pending {color:#B5571F}
#ssSettings QLabel#role {color:#305EC9;background:#EEF3FF;border-radius:6px;padding:2px 8px;font-size:12px}
#ssSettings QFrame#rule {background:#E2E6EC;border:0;max-height:1px}
#ssSettings QTabBar {background:#E3E8F0;border-radius:11px;padding:3px}
#ssSettings QTabBar::tab {font-size:13px;font-weight:500;padding:9px 19px;color:#58667E;background:transparent;border:0;border-radius:9px}
#ssSettings QTabBar::tab:hover {background:#F5F8FF;color:#184DC2}
#ssSettings QTabBar::tab:selected {background:#FFFFFF;color:#2459EA;font-weight:700}
#ssSettings QScrollArea, #ssSettings QScrollArea > QWidget > QWidget, #ssSettings QWidget#paper {background:transparent;border:none;}
#ssSettings QFrame#card,#ssSettings QFrame#section {background:#FFFFFF;border:1px solid #DFE5EF;border-radius:14px}
#ssSettings QFrame#selected {background:#EAF1FF;border:1px solid #6893FF;border-radius:14px}
#ssSettings QFrame#selected QLabel#h2 {color:#1744BF}
#ssSettings QFrame#selected QPushButton:disabled {color:#FFFFFF;background:#3168F4;border:1px solid #3168F4;border-radius:9px}
#ssSettings QFrame#actions {background:#FFFFFF;border:0;border-top:1px solid #DFE5EE}
#ssSettings QComboBox,#ssSettings QLineEdit {padding:0 10px; min-height:32px;color:#172237;background:#F8FAFE;border-color:#D8E0ED; font-size:13px}
#ssSettings QLineEdit:focus,#ssSettings QComboBox:focus {background:#FFFFFF;border:1px solid #3675FF}
#ssSettings QComboBox QLineEdit {background:transparent;min-height:0;padding:0;border:0}
#ssSettings QComboBox::down-arrow {image:none}
#ssSettings QComboBox QAbstractItemView {color:#182633;background:white;selection-background-color:#E5EEFF;selection-color:#194CB6}
#ssSettings QPushButton {min-height:32px;padding:0 12px;font-size:13px;font-weight:500}
#ssSettings QPushButton#link {border:0;background:transparent;color:#2358DD;font-weight:600;min-height:25px;font-size:12px;padding:2px 6px}
#ssSettings QPushButton#link:hover {background:#EBF2FF}
#ssSettings QPushButton#support {background:#edf3ff;color:#2155c1;border:0;border-radius:8px;padding:0 10px}
#ssSettings QPushButton#support:hover {background:#dce8ff}
#ssSettings QPushButton#primary {color:#fff;font-size:14px;font-weight:bold;min-height:42px;padding:0 22px;}
#ssSettings QPushButton#primary:disabled {background:#BACBF7;border-color:#BACBF7;color:#F8FAFF}
#ssSettings QCheckBox {spacing:8px;color:#2A3951}
#ssSettings QCheckBox:disabled {color:#8D98AB}
#ssSettings QSlider::groove:horizontal {height:5px;background:#E1E7F1;border-radius:2px}
#ssSettings QSlider::sub-page:horizontal {background:#437BFB;border-radius:2px}
#ssSettings QSlider::handle:horizontal {width:14px;margin:-5px 0;border-radius:7px;background:#2C63EC}
QToolTip {border:none;color:white;background:#182441;padding:6px}
"""
KEY_HINTS = {
    "seed": "主听原声并复听疑点",
    "omni": "独立听写和复听",
    "analysis": "备词和全文查错",
    "web": "查专名",
    "text": "文字裁决",
    "clock": "字级定时",
}


def link(name, url):
    w = button(name, style="link", tip=url)
    w.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
    return w


def money_button(vendor):
    if vendor == "Neon":
        return "额度入口"
    if vendor in ("DeepSeek", "OpenRouter"):
        return "查询余额"
    return "余额官网"


class Preferences(QDialog):
    response = Signal(object)

    def __init__(self, parent, opts, dest):
        super().__init__(parent)
        self.opts = opts
        self.keys = {}
        self.test_results = {}
        self.cards = {}
        self.pending = set()
        self.route_widgets = {}
        self.fields = {}
        self.loading = True
        self.saved = False
        self.plan = models.resolve(opts.routes)
        self.setObjectName("ssSettings")
        self.setWindowIcon(QIcon(opus_layout.brand()))
        palette = self.palette()
        palette.setColor(QPalette.Highlight, QColor("#2459EA"))
        palette.setColor(QPalette.PlaceholderText, QColor("#8491A7"))
        self.setPalette(palette)
        self.setStyleSheet(SKIN)
        self.setWindowTitle("模型与接入 · solosub")
        self.setMinimumSize(798, 565)
        self.resize(910, 748)
        body = stack(self, gap=0)
        heading = row(9)
        heading.setContentsMargins(22, 15, 22, 15)
        emblem = label("")
        emblem.setPixmap(opus_layout.brand())
        heading.addWidget(emblem)
        heading.addWidget(label("模型与接入", "h1"))
        self.guide_btn = button("使用向导", style="link", tip="按 F1 设置密钥和本地模型")
        self.guide_btn.clicked.connect(self.open_guide)
        heading.addWidget(self.guide_btn)
        self.manage_btn = button("版本与更新" if IS_LINUX else "PR 插件与更新", style="link", tip="检查版本更新" if IS_LINUX else "开启或停用 PR 插件，检查版本更新")
        self.manage_btn.clicked.connect(lambda: self.open_guide(management=True))
        heading.addWidget(self.manage_btn)
        heading.addStretch()
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setCursor(Qt.PointingHandCursor)
        self.tabs.setExpanding(False)
        for title in ["指引模式", "高级模式", "转写与输出"]:
            self.tabs.addTab(title)
        heading.addWidget(self.tabs)
        body.addLayout(heading)
        self.preflight = label("", "pending")
        self.preflight.setContentsMargins(22,0,22,8)
        self.preflight.setWordWrap(True)
        if parent and getattr(parent,"missing",[]) and hasattr(parent,"missing_message"):
            self.preflight.setText(parent.missing_message())
        self.preflight.setVisible(bool(self.preflight.text()))
        body.addWidget(self.preflight)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas = QWidget()
        self.canvas.setObjectName("paper")
        self.inner = stack(self.canvas, (20, 1, 20, 16), 12)
        self.scroll.setWidget(self.canvas)
        body.addWidget(self.scroll, 1)
        self.guide = QWidget()
        self.inner.addWidget(self.guide)
        controls = stack(self.guide, gap=10)
        top = row(12)
        controls.addLayout(top)
        self.plans = {}
        for code, title, subtitle, hint in [
            (
                "domestic",
                "国产联合",
                "豆包 + 千问 + DeepSeek",
                "日常推荐 · 只需三家密钥",
            ),
            (
                "premium",
                "高成本精校",
                "Astra 高推理 + Neon 最高档",
                "OpenAI 密钥 + 已登录的 agy CLI",
            ),
        ]:
            panel = QFrame()
            lines = stack(panel, (15, 11, 15, 11), 6)
            a = row()
            a.addWidget(label(title, "h2"))
            a.addStretch()
            action = button("选择方案")
            action.setProperty("ssRole", "accent")
            action.clicked.connect(lambda _=False, c=code: self.use(c))
            a.addWidget(action)
            lines.addLayout(a)
            lines.addWidget(label(subtitle, "caption"))
            lines.addWidget(label(hint))
            self.plans[code] = (panel, action)
            top.addWidget(panel, 1)
        self.advice = label("", "muted")
        self.advice.setWordWrap(True)
        controls.addWidget(self.advice)
        self.advanced = QFrame()
        self.advanced.setObjectName("section")
        self.inner.addWidget(self.advanced)
        pro = stack(self.advanced,(16,14,16,14),gap=9)
        caption = row()
        caption.addWidget(label("按任务分配模型", "h2"))
        caption.addStretch()
        caption.addWidget(label("模型 ID 可直接输入，切换方案不会删除已存密钥。"))
        pro.addLayout(caption)
        grid = QGridLayout()
        grid.setHorizontalSpacing(9)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 5)
        pro.addLayout(grid)
        for j, (role, (title, desc)) in enumerate(models.ROLES.items()):
            lab = label(title, "caption")
            lab.setToolTip(desc)
            grid.addWidget(lab, j * 2, 0)
            service = Combo()
            service.setFixedHeight(35)
            service.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            for key in models.CHOICES[role]:
                service.addItem(models.NAMES[key], key)
            service.setAccessibleName(title + "服务")
            grid.addWidget(service, j * 2, 1)
            model = Combo()
            model.setFixedHeight(35)
            model.setEditable(True)
            model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            model.lineEdit().setPlaceholderText("填写模型 ID")
            model.setAccessibleName(title + "模型")
            grid.addWidget(model, j * 2, 2)
            addr = QLineEdit()
            addr.setPlaceholderText("独立 HTTPS Base URL，例如 https://example.com/v1")
            addr.setAccessibleName(title + "接口地址")
            grid.addWidget(addr, j * 2 + 1, 1, 1, 2)
            addr.hide()
            self.route_widgets[role] = (service, model, addr)
            service.currentIndexChanged.connect(
                lambda _, r=role: self.service_changed(r)
            )
            model.lineEdit().editingFinished.connect(self.defer_refresh)
            model.activated.connect(self.defer_refresh)
            addr.editingFinished.connect(self.defer_refresh)
        note = label(
            "自定义服务须支持对应任务的请求格式。自定义地址单独保存密钥，不会收到其他平台的密钥。"
        )
        note.setWordWrap(True)
        pro.addWidget(note)
        from ..project_session import preferences as monitor_settings
        view = monitor_settings(self.opts.monitor)
        pro.addWidget(rule())
        pro.addWidget(label("实时输出与项目上下文","h2"))
        self.monitor_fields = {}
        metrics = QGridLayout()
        metrics.setVerticalSpacing(10)
        for j,(key,name) in enumerate((("time","思考 / 等待时长"),("tokens","输入与输出 token"),
                                        ("context","上下文占用"),("compression","显示压缩情况"),
                                        ("stream","可用时流式返回"),("compact","自动精简项目历史"))):
            flag=QCheckBox(name)
            flag.setChecked(view[key])
            self.monitor_fields[key]=flag
            metrics.addWidget(flag,j//2,j%2*2,1,2)
        for j,(key,name,lo,hi,step,suffix) in enumerate((
            ("refresh","刷新间隔",75,2000,25," 毫秒"),
            ("limit","本地上下文预算",4096,2000000,1024," token"),
            ("threshold","精简阈值",20,95,5," %"),
            ("history","历史预算",256,65536,256," token"),
        )):
            field=QSpinBox()
            field.setRange(lo,hi);field.setSingleStep(step);field.setSuffix(suffix)
            field.setValue(view[key]);field.setMinimumHeight(30);field.setAccessibleName(name)
            field.setStyleSheet("QSpinBox{border:1px solid #d4dfef;background:white;border-radius:6px;padding-left:8px}")
            self.monitor_fields[key]=field
            metrics.addWidget(label(name),3+j//2,(j%2)*2)
            metrics.addWidget(field,3+j//2,(j%2)*2+1)
            if key in ("threshold","history"):
                field.setEnabled(view["compact"])
                self.monitor_fields["compact"].toggled.connect(field.setEnabled)
        pro.addLayout(metrics)
        detail=label("占用按本地文字预算估算，结束后优先用回执。仅精简历史，不截当前素材。服务商的窗口上限不会随此设置改变。","small")
        detail.setWordWrap(True);pro.addWidget(detail)
        self.problem = label("", "pending")
        self.problem.setWordWrap(True)
        self.problem.hide()
        pro.addWidget(self.problem)
        self.connections = QWidget()
        self.inner.addWidget(self.connections)
        connections = stack(self.connections, gap=9)
        self.cost_hint = cost_hint.CostHint()
        connections.addWidget(self.cost_hint)
        if IS_MAC:
            from .mac_credentials import NOTICE

            storage = label(NOTICE + " 环境变量优先。")
            storage.setWordWrap(True)
            connections.addWidget(storage)
        self.services = QWidget()
        self.group = stack(self.services, gap=8)
        connections.addWidget(self.services)
        self.general = QFrame()
        self.general.setObjectName("section")
        self.inner.addWidget(self.general)
        self.general_ui(dest)
        self.inner.addStretch()
        actions = QFrame()
        actions.setObjectName("actions")
        bottom = QHBoxLayout(actions)
        bottom.setContentsMargins(22, 11, 22, 11)
        bottom.setSpacing(10)
        card = support.card_bytes()
        if card:
            tip = button("支持作者", style="support", tip="用微信扫一扫，自愿赞赏")
            tip.setAutoDefault(False)
            tip.clicked.connect(lambda: support.show_card(self, card))
            bottom.addWidget(tip)
        self.notice = label(
            "点击测试会发送程序合成的短音频或固定文本，可能计费。不会读取用户素材。"
        )
        self.notice.setWordWrap(True)
        bottom.addWidget(self.notice, 1)
        close = button("取消")
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        self.commit = button("保存设置", "check", "primary")
        self.commit.setProperty("ssRole", "primary")
        self.commit.clicked.connect(self.submit)
        bottom.addWidget(self.commit)
        body.addWidget(actions)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh)
        self.response.connect(self.report)
        self.fill(self.plan)
        self.tabs.currentChanged.connect(self.tab)
        self.tab(0 if self.plan in (models.preset(), models.preset("premium")) else 1)
        self.loading = False
        self.refresh()
        for control in self.findChildren(Combo):
            control.arrow = graphic("chevron", "#5E6778", 16)

    def open_guide(self, *, management=False):
        from ..setup_center import Guide
        if self.pending:
            return
        dialog = Guide(self, management=management)
        dialog.exec()
        dialog.deleteLater()
        self.cards.clear()
        self.refresh()

    def general_ui(self, dest):
        general = stack(self.general, (18, 17, 18, 18), 15)
        title = row()
        title.addWidget(label("推理与用量", "h2"))
        title.addStretch()
        self.daily = button("恢复国产日常档")
        self.daily.setProperty("ssRole", "accent")
        self.daily.clicked.connect(self.restore_daily)
        title.addWidget(self.daily)
        general.addLayout(title)
        self.custom_reason = QCheckBox(
            "自定义推理档位 · 深度推理可能明显增加费用和耗时"
        )
        general.addWidget(self.custom_reason)
        self.cost_note = label("", "small")
        self.cost_note.setWordWrap(True)
        general.addWidget(self.cost_note)
        self.depth_box = QWidget()
        depth = QGridLayout(self.depth_box)
        depth.setContentsMargins(0, 0, 0, 0)
        depth.setHorizontalSpacing(14)
        depth.setVerticalSpacing(9)
        self.level_widgets = {}
        for num, (key, name) in enumerate(reasoning.STAGES.items()):
            title = label(name)
            menu = Combo()
            menu.setFixedHeight(36)
            menu.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            menu.setAccessibleName(name + "推理强度")
            depth.addWidget(title, num // 2, 2 * (num % 2))
            depth.addWidget(menu, num // 2, 2 * (num % 2) + 1)
            self.level_widgets[key] = (title, menu)
        self.selective = QCheckBox("仅高风险分歧启用对照复核推理")
        self.selective.setChecked(self.opts.selective_review)
        depth.addWidget(self.selective, 4, 0, 1, 4)
        general.addWidget(self.depth_box)
        self.custom_reason.toggled.connect(self.depth_box.setVisible)
        self.custom_reason.toggled.connect(self.describe_cost)
        current = reasoning.resolve(self.plan, self.opts)
        self.update_levels(current)
        self.selective.toggled.connect(self.sync_selective)
        self.sync_selective(self.selective.isChecked())
        self.custom_reason.setChecked(
            current != reasoning.defaults(self.plan) or self.opts.selective_review
        )
        self.depth_box.setVisible(self.custom_reason.isChecked())
        self.describe_cost()
        general.addWidget(rule())
        search_row = row()
        search_row.addWidget(label("联网核词", "h2"))
        self.search_depth = Combo()
        self.search_depth.setAccessibleName("联网核词档位")
        self.search_depth.addItem("标准检索 · 日常", False)
        self.search_depth.addItem("增强检索 · 按作品查证", True)
        self.search_depth.setCurrentIndex(int(self.opts.extended_search))
        self.search_depth.setFixedHeight(36)
        search_row.addWidget(self.search_depth, 1)
        general.addLayout(search_row)
        hint = label(
            "增强档单独核对当前作品的角色、曲目和术语，会增加搜索与文字调用。关闭主界面的联网核词后不搜索。",
            "small",
        )
        hint.setWordWrap(True)
        general.addWidget(hint)
        general.addWidget(label("识别与复听", "h2"))
        flags = QGridLayout()
        for i, (key, title, value) in enumerate(
            [
                ("production", "正式制作 · 局部复核", self.opts.production),
                ("auto_terms", "智能备词与疑词检查", self.opts.auto_terms),
                ("clean", "清理卡顿", self.opts.speech == "clean"),
                ("store", "复用云端会话", self.opts.store),
                ("game_library", "加载作品资料库", self.opts.game_library),
                ("semantic", "语义断句与标点（额外调用）", self.opts.semantic),
                ("final_audit", "合并后全文终审（额外调用）", self.opts.final_audit),
                (
                    "frame_reference",
                    "仅对疑点参考画面（会启用终审）",
                    self.opts.frame_reference,
                ),
                ("neon_audit", "选用 Neon 时由它终审", self.opts.neon_audit),
                ("single_line", "单行字幕 · 长句按停顿分屏", self.opts.single_line),
                ("double_stops", "双行保留句间句号", self.opts.double_stops),
                ("name_review", "片内专名复核 · 本机比对原声", self.opts.name_review is not False),
            ]
        ):
            item = QCheckBox(title)
            item.setChecked(value)
            flags.addWidget(item, i // 2, i % 2)
            self.fields[key] = item
        self.fields["single_line"].setToolTip(
            "只改排版。接近上限时延长一行，尽量保留完整短语与型号。"
        )
        self.fields["double_stops"].setToolTip(
            "默认用全角空格分开同一行内的两句话。开启只影响双行稿，行尾仍不加句号。"
        )
        self.fields["double_stops"].setEnabled(not self.fields["single_line"].isChecked())
        self.fields["single_line"].toggled.connect(self.fields["double_stops"].setDisabled)
        self.fields["name_review"].setToolTip(
            "本机核对原声。联网时，外文名与中文听法相近可能额外查证译名并复核语境。"
            "缺少支持判音的本地对齐工具时，只记录分歧。"
        )
        flags.setVerticalSpacing(12)
        general.addLayout(flags)
        self.fields["frame_reference"].toggled.connect(self.require_audit)
        self.fields["final_audit"].toggled.connect(
            lambda _: self.sync_production(self.fields["production"].isChecked())
        )
        self.fields["production"].setEnabled(not self.opts.focus_review)
        self.fields["production"].toggled.connect(self.sync_production)
        self.sync_production(self.opts.production)
        note = label(
            "主界面的联网开关控制资料检索。关闭后，听写服务仍会接收音轨。Neon 仅通过本机 agy CLI 使用，不填写 Gemini API 密钥。"
        )
        note.setWordWrap(True)
        general.addWidget(note)
        image_note = label(
            "参考画面默认关闭。开启后仅从导入视频抽取相关帧和短音频，交给主听模型或 Neon 终审。画面可能包含个人信息。不会截取桌面，DeepSeek 只接收文字。",
            "small",
        )
        image_note.setWordWrap(True)
        general.addWidget(image_note)
        general.addWidget(rule())
        general.addWidget(label("主播与专名", "h2"))
        self.strong_terms = self.opts.strong
        self.strong = QLineEdit("，".join(self.strong_terms))
        self.strong.setAccessibleName("强热词")
        self.strong.setPlaceholderText(
            "强热词 · 人名、地名、按键等，用逗号隔开，最多 50 个"
        )
        general.addWidget(self.strong)
        self.profile = self.opts.profile
        self.profile_path = None
        self.profile_label = label(
            self.profile.name if self.profile else "未加载发音档案"
        )
        self.profile_label.setWordWrap(True)
        line = row()
        line.addWidget(self.profile_label, 1)
        browse = button("加载发音档案", "folder")
        browse.setIcon(icon("folder", "#2459EA"))
        remove = button("清除")
        browse.clicked.connect(self.choose_profile)
        remove.clicked.connect(self.clear_profile)
        line.addWidget(browse)
        line.addWidget(remove)
        general.addLayout(line)
        self.voice_examples = QCheckBox("同时向听写模型提供示范录音（最多 3 段）")
        self.voice_examples.setChecked(
            bool(self.profile and any(a for _, a in self.profile.examples))
        )
        self.voice_examples.setEnabled(
            bool(self.profile and self.voice_examples.isChecked())
        )
        general.addWidget(self.voice_examples)
        info = label(
            "热词和档案仅用于本次工作台。默认只加载档案文字。强热词在千问 ASR 中使用最高词表权重。",
            "small",
        )
        info.setWordWrap(True)
        general.addWidget(info)
        general.addWidget(rule())
        general.addWidget(label("字幕排版", "h2"))
        from .caption_lengths import Lengths

        self.lengths = Lengths(self.opts.caption_lengths)
        single = self.fields["single_line"]
        self.lengths.choose("solo", 1 if single.isChecked() else 2)
        single.toggled.connect(lambda on: self.lengths.choose("solo", 1 if on else 2))
        self.lengths.changed.connect(
            lambda: single.setChecked(self.lengths.settings["solo"][0] == 1)
        )
        general.addWidget(self.lengths)
        self.gap = GapControl(self.opts.gap_ms)
        track_settings = row()
        track_settings.addWidget(self.gap)
        track_settings.addStretch()
        general.addLayout(track_settings)
        hint = label("间隙不超过设定值时，前一句留到下一句出现。关闭后保留原间隙。", "small")
        hint.setWordWrap(True)
        general.addWidget(hint)
        general.addWidget(rule())
        general.addWidget(label("默认字幕位置", "h2"))
        self.placement = Placement((self.opts.caption_x, self.opts.caption_y))
        general.addWidget(self.placement)
        hint = label(
            "应用于新导出的 ASS 和复听页。已完成的视频可从预览窗口单独调整。", "small"
        )
        hint.setWordWrap(True)
        general.addWidget(hint)
        general.addWidget(rule())
        general.addWidget(label("输出目录", "h2"))
        r = row()
        self.dest = QLineEdit(str(dest))
        self.dest.setReadOnly(True)
        r.addWidget(self.dest, 1)
        select = button("选择", "folder")
        select.setIcon(icon("folder", "#2459EA"))
        select.clicked.connect(self.pick)
        r.addWidget(select)
        general.addLayout(r)
        if not IS_MAC:
            general.addWidget(
                label(f"模型方案会保存到本地。密钥使用 {OS_LABEL} 的系统凭据服务，环境变量优先。")
            )

    def sync_production(self, active):
        self.search_depth.setEnabled(active)
        for key in ("semantic", "final_audit", "frame_reference"):
            self.fields[key].setEnabled(active)
        self.fields["name_review"].setEnabled(active and self.opts.model_editor is not False)
        if not (active and self.fields["final_audit"].isChecked()):
            self.fields["frame_reference"].setChecked(False)
        self.fields["neon_audit"].setVisible(
            any(r.vendor == "Neon" for r in self.plan.values())
        )
        self.fields["neon_audit"].setEnabled(
            active and self.fields["final_audit"].isChecked()
        )
        self.selective.setEnabled(active)

    def sync_selective(self, active):
        primary = self.level_widgets["review_seed"][1]
        contrast = self.level_widgets["review_omni"][1]
        if active:
            if primary.findData("none") >= 0:
                primary.setCurrentIndex(primary.findData("none"))
            if contrast.currentData() == "none":
                contrast.setCurrentIndex(1)
        primary.setEnabled(primary.count() > 1 and not active)

    def require_audit(self, checked):
        if checked:
            self.fields["final_audit"].setChecked(True)

    def describe_cost(self, *_):
        if self.custom_reason.isChecked():
            note = "单独选择每个环节的推理强度。关闭推理仍会正常调用该模型。"
        elif self.plan == models.preset():
            note = (
                "日常档  ·  仅 DeepSeek 文字主审开低推理。听写、检索和备词关闭推理，疑点按需复听。"
            )
        else:
            note = "当前方案使用各服务的预设档位。已选择的高成本服务仍会计费。"
        self.cost_note.setText(note)

    def update_levels(self, values):
        for key, (title, control) in self.level_widgets.items():
            route = reasoning.route(self.plan, key)
            title.setText(reasoning.STAGES[key] + " · " + route.name[:12])
            title.setToolTip(route.model)
            control.clear()
            for level in reasoning.choices(self.plan, key):
                control.addItem(reasoning.NAMES[level], level)
            control.setCurrentIndex(control.findData(values[key]))
            control.setEnabled(control.count() > 1)
        self.describe_cost()

    def restore_daily(self):
        self.use("domestic")
        self.search_depth.setCurrentIndex(0)
        self.custom_reason.setChecked(False)
        self.selective.setChecked(False)
        self.update_levels(reasoning.defaults(self.plan))
        for key in ("frame_reference", "final_audit", "semantic"):
            self.fields[key].setChecked(False)
        for key in ("auto_terms", "game_library", "production", "name_review"):
            if self.fields[key].isEnabled():
                self.fields[key].setChecked(True)

    def applied_options(self):
        """Use one settings contract for the workbench and Premiere panel."""
        from dataclasses import replace

        updated = {k: v.isChecked() for k, v in self.fields.items()}
        if self.opts.name_review is None and updated["name_review"]:
            updated["name_review"] = None
        updated["speech"] = "clean" if updated.pop("clean") else "keep"
        updated["strong"] = self.strong_terms
        updated["profile"] = self.profile
        updated.update(self.effort_config())
        updated["caption_x"], updated["caption_y"] = self.placement.value()
        updated["caption_lengths"] = self.lengths.value()
        updated["gap_ms"] = self.gap.value()
        updated["monitor"] = {k:f.isChecked() if isinstance(f,QCheckBox) else f.value()
                              for k,f in self.monitor_fields.items()}
        updated["extended_search"] = bool(self.search_depth.currentData())
        return replace(self.opts, routes=self.plan, **updated)

    def effort_config(self):
        defaults = reasoning.defaults(self.plan)
        selected = (
            {k: v.currentData() for k, (_, v) in self.level_widgets.items()}
            if self.custom_reason.isChecked()
            else defaults
        )
        selective = (
            self.custom_reason.isChecked()
            and self.selective.isChecked()
            and self.selective.isEnabled()
        )
        return dict(
            efforts={k: v for k, v in selected.items() if v != defaults[k]},
            selective_review=selective,
            search_reason=False,
            audio_reason=False,
            review_reason=False,
            text_reason=True,
        )

    def choose_profile(self):
        from .. import speaker

        path, _ = QFileDialog.getOpenFileName(
            self, "选择主播发音档案", "", "发音档案 (*.json)"
        )
        if not path:
            return
        try:
            profile = speaker.load(path, text_only=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            QMessageBox.warning(
                self, "无法读取", "请使用 solosub 生成的主播发音档案 JSON。"
            )
            return
        self.profile, self.profile_path = profile, path
        self.profile_label.setText(profile.name)
        self.voice_examples.setChecked(False)
        self.voice_examples.setEnabled(bool(profile.examples))

    def clear_profile(self):
        self.profile_path = self.profile = None
        self.profile_label.setText("未加载发音档案")
        self.voice_examples.setChecked(False)
        self.voice_examples.setEnabled(False)

    def pick(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择输出目录", self.dest.text()
        )
        if folder:
            self.dest.setText(folder)

    def tab(self, index):
        self.tabs.setCurrentIndex(index)
        self.guide.setVisible(index == 0)
        self.advanced.setVisible(index == 1)
        self.general.setVisible(index == 2)
        self.connections.setVisible(index != 2 and self.problem.isHidden())
        self.scroll.verticalScrollBar().setValue(0)

    def defer_refresh(self, *args):
        if not self.loading:
            self.refresh_timer.start(40)

    def use(self, code):
        plan = models.preset(code)
        if code == "domestic" and self.opts.sparse_timeline and self.opts.routes and models.resolve(self.opts.routes)["clock"].vendor=="Local":
            plan["clock"]=models.route("clock","Local")
        self.fill(plan)
        self.refresh()

    def fill(self, plan):
        prev = self.loading
        self.loading = True
        for role, r in plan.items():
            service, model, addr = self.route_widgets[role]
            service.setCurrentIndex(service.findData(r.vendor))
            self.service_changed(role, force=True)
            model.setCurrentText(r.model)
            addr.setText(r.endpoint)
        self.loading = prev

    def service_changed(self, role, force=False):
        if self.loading and not force:
            return
        service, model, addr = self.route_widgets[role]
        vendor = service.currentData()
        model.clear()
        model.addItems(models.choices(role, vendor))
        model.setCurrentIndex(0)
        model.setEnabled(vendor != "Local")
        addr.setVisible(vendor in models.CUSTOM)
        addr.clear()
        self.defer_refresh()

    def selected(self):
        plan = {}
        for role, (service, name, addr) in self.route_widgets.items():
            plan[role] = models.route(
                role, service.currentData(), name.currentText(), addr.text()
            )
        return models.resolve(plan)

    def refresh(self):
        if self.loading:
            return
        self.refresh_timer.stop()
        self.problem.hide()
        try:
            plan = self.selected()
        except ValueError as e:
            self.problem.setText(str(e))
            self.problem.show()
            self.connections.hide()
            self.cost_hint.hide()
            self.commit.setEnabled(False)
            self.advice.setText("高级配置尚未填写完整。可以选择上方方案重新配置。")
            for panel, action in self.plans.values():
                action.setText("选择方案")
                action.setEnabled(True)
            return
        self.connections.setVisible(self.tabs.currentIndex() != 2)
        self.cost_hint.setVisible(cost_hint.matches(plan))
        self.commit.setEnabled(not self.pending)
        for code, (panel, action) in self.plans.items():
            current = (models.listening_plan(plan) if code=="domestic" else plan) == models.preset(code)
            panel.setObjectName("selected" if current else "card")
            panel.style().unpolish(panel)
            panel.style().polish(panel)
            action.setText("已选择" if current else "选择方案")
            action.setEnabled(not current)
        if models.listening_plan(plan) == models.preset():
            self.advice.setText(
                "千问请选择按量计费密钥。" + cost_hint.SEARCH
            )
        elif plan == models.preset("premium"):
            self.advice.setText(
                "Astra 负责听写、查词与文字判断。Neon 通过 agy CLI 独立听写和复听。使用本地时间轴，原声会发往两家服务。"
            )
        else:
            self.advice.setText("当前使用自定义组合。可在高级模式分别调整六项任务。")
        if self.cards and plan == self.plan:
            return
        if plan != self.plan:
            self.test_results.clear()
        if self.plan != plan:
            defaults = reasoning.defaults(plan)
            for key, (_, control) in self.level_widgets.items():
                if reasoning.route(plan, key) == reasoning.route(self.plan, key):
                    defaults[key] = control.currentData()
            self.plan = plan
            self.update_levels(defaults)
            self.sync_selective(self.selective.isChecked())
        self.sync_production(self.fields["production"].isChecked())
        self.cards = {}
        while self.group.count():
            child = self.group.takeAt(0).widget()
            if child:
                child.deleteLater()
        grouped = {}
        for role, r in plan.items():
            if r.vendor == "Local":
                continue
            grouped.setdefault(r.secret or r.vendor, []).append((role, r))
        for identity, pairs in grouped.items():
            self.add_card(identity, pairs)

    def add_card(self, identity, pairs):
        route = pairs[0][1]
        vendor = route.vendor
        box = QFrame()
        box.setObjectName("card")
        layout = stack(box, (13, 8, 13, 10), 5)
        top = row(6)
        top.addWidget(label(models.NAMES[vendor], "caption"))
        role_names = " · ".join(models.ROLES[k][0] for k, _ in pairs)
        role_lab = label(role_names, "role")
        role_lab.setToolTip(role_names)
        top.addWidget(role_lab)
        top.addStretch()
        if vendor in models.LINKS:
            create, bill, guide = models.LINKS[vendor]
            top.addWidget(
                link("登录指引" if vendor == "Neon" else "获取密钥 ↗", create)
            )
            if vendor != "Neon":
                top.addWidget(link("接入文档", guide))
        layout.addLayout(top)
        description = "   /   ".join(dict.fromkeys(r.model for _, r in pairs))
        if vendor in models.CUSTOM:
            description += "   ·   " + route.url
        model = label(description, "modelId")
        model.setWordWrap(True)
        model.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(model)
        value = self.keys.get(identity, "")
        info = "、".join(KEY_HINTS[k] for k, _ in pairs)
        line = row(7)
        if vendor == "Neon":
            state = (
                "发现 agy CLI，首次使用请先完成登录"
                if models.agy_path()
                else "未发现 agy CLI，请先安装并登录"
            )
            note = label(state + " · " + info)
            note.setWordWrap(True)
            line.addWidget(note, 1)
            entry = None
        else:
            try:
                ready = bool(get(identity))
            except (OSError, ValueError):
                ready = False
            env = any(os.getenv(n) for n in SOURCES.get(identity, ()))
            saved = (
                "环境变量优先"
                if env
                else "已保存，留空不变"
                if ready
                else "填入 API Key"
            )
            entry = QLineEdit()
            entry.setEchoMode(QLineEdit.EchoMode.Password)
            entry.setAccessibleName(models.NAMES[vendor] + " 密钥")
            entry.setText(value)
            entry.setPlaceholderText(info + " · " + saved)
            entry.setToolTip(info + " · " + saved)
            entry.textChanged.connect(lambda s, key=identity: self.key_changed(key, s))
            line.addWidget(entry, 1)
        call = button("测试可用性")
        call.setProperty("ssRole", "accent")
        call.clicked.connect(lambda _=False, key=identity: self.action(key, "test"))
        call.setToolTip(
            "向所选模型发送固定短测试。不会使用当前视频，模型推理可能计费。"
        )
        line.addWidget(call)
        money = None
        if vendor in ("DeepSeek", "OpenRouter"):
            money = button(money_button(vendor))
            money.clicked.connect(
                lambda _=False, key=identity: self.action(key, "balance")
            )
        elif vendor in models.LINKS:
            money = link(money_button(vendor) + " ↗", models.LINKS[vendor][1])
            money.setToolTip("不使用推理密钥读取财务数据，点击打开官方中心。")
        if money:
            line.addWidget(money)
        layout.addLayout(line)
        status = label("", "ready")
        status.setWordWrap(True)
        layout.addWidget(status)
        status.hide()
        self.group.addWidget(box)
        self.cards[identity] = (entry, pairs, call, money, status)
        self.paint_result(identity)

    def key_changed(self, key, value):
        self.keys[key] = value
        self.test_results.pop(key, None)
        self.paint_result(key)

    def action(self, key, method):
        self.refresh()
        if key not in self.cards or key in self.pending or self.problem.isVisible():
            return
        _, pairs, *_ = self.cards[key]
        vendor = pairs[0][1].vendor
        provided = self.keys.get(key, "").strip()
        try:
            credential = (
                ""
                if vendor == "Neon"
                else valid(key, provided)
                if provided
                else get(key)
            )
            if vendor != "Neon" and not credential:
                raise ValueError("请先填写密钥。")
        except (OSError, ValueError) as exc:
            self.test_results[key] = error_message(exc)
            self.paint_result(key)
            return
        self.pending.add(key)
        self.commit.setEnabled(False)
        self.test_results[key] = (
            "正在测试所选模型…" if method == "test" else "正在查询额度…"
        )
        self.paint_result(key)

        def worker():
            try:
                ans = (
                    probe.probe(pairs, credential)
                    if method == "test"
                    else probe.balance(vendor, credential)
                )
                if credential and credential in ans:
                    ans = "返回内容异常，已隐藏。"
            except Exception as e:
                ans = error_message(e)
                if credential and credential in ans:
                    ans = "请求失败，未显示敏感信息。"
            try:
                self.response.emit((key, pairs, provided, ans))
            except RuntimeError:
                pass

        Thread(target=worker, daemon=True).start()

    def report(self, result):
        key, pairs, provided, answer = result
        self.pending.discard(key)
        if (
            key in self.cards
            and self.cards[key][1] == pairs
            and self.keys.get(key, "").strip() == provided
        ):
            self.test_results[key] = answer
        else:
            self.test_results.pop(key, None)
        self.paint_result(key)
        self.commit.setEnabled(not self.pending and self.problem.isHidden())

    def paint_result(self, key):
        if key not in self.cards:
            return
        entry, pairs, button, balance, notice = self.cards[key]
        active = key in self.pending
        button.setEnabled(not active)
        if balance:
            balance.setEnabled(not active)
        if entry:
            entry.setEnabled(not active)
        msg = self.test_results.get(key, "")
        notice.setText(msg)
        notice.setStyleSheet(
            "color:#ad5320"
            if any(
                x in msg
                for x in [
                    "失败",
                    "未",
                    "异常",
                    "无效",
                    "不正确",
                    "检查",
                    "超时",
                    "HTTP",
                ]
            )
            else "color:#2459EA"
        )
        notice.setVisible(bool(msg))

    def submit(self):
        if self.pending:
            return
        try:
            self.refresh()
            plan = self.selected()
            from dataclasses import replace

            from .. import speaker

            self.strong_terms = tuple(dict.fromkeys(split_terms(self.strong.text())))
            if len(self.strong_terms) > 50:
                raise ValueError("强热词最多 50 个。")
            if self.profile_path:
                self.profile = speaker.load(
                    self.profile_path, text_only=not self.voice_examples.isChecked()
                )
            elif self.profile and not self.voice_examples.isChecked():
                self.profile = replace(
                    self.profile,
                    examples=tuple((s, None) for s, _ in self.profile.examples),
                )
            checked = [
                (key, valid(key, self.keys[key]))
                for key in self.cards
                if self.keys.get(key, "").strip()
            ]
            for key, val in checked:
                install(key, val, replace=True)
            models.save(plan)
            self.saved = True
        except Exception as exc:
            QMessageBox.warning(self, "无法保存", error_message(exc))
            return
        self.accept()
