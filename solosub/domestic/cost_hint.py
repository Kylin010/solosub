"""Shared, offline reference for the recommended domestic preset."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QMessageBox, QPushButton

from . import models

# A historical estimate, never a cap or an account balance. See docs/模型接入与验证.md.
# Keep it tied to the sampled routes so a future model change cannot inherit this price.
SAMPLED = {
    "seed": ("Doubao", "doubao-seed-2-2-turbo-261215"),
    "omni": ("Qwen", "qwen3.8-omni-flash"),
    "clock": ("Qwen", "qwen-audio-3.1-asr-flash"),
    "web": ("Qwen", "qwen3.8-omni-flash"),
    "analysis": ("DeepSeek", "deepseek-flash"),
    "text": ("DeepSeek", "deepseek-flash"),
}
REFERENCE = "转录 10 分钟约 0.6 元"
TRIAL = "新手试用建议每家充 5 元"
SEARCH = "联网核词由千问负责，火山方舟只需开通豆包模型，无需另开「豆包搜索」。"
DETAILS = (
    "国产日常档 · 10 分钟约 0.6 元（三家合计）\n\n"
    "豆包主听与复听　约 0.25 元\n"
    "千问对照听写、时间参考和联网核词　约 0.12 元\n"
    "DeepSeek 文字校对　约 0.21 元\n"
    "本地对轴和辅助识别不产生 API 费用。\n\n"
    "按 12 条中文口播的用量回执和当时的内置费率估算，"
    "单片折算约 0.4～0.8 元。语速、复听次数、增强检索和推理档位都会影响费用，实际以平台账单为准。\n\n"
    "有免费额度可先用。余额不足时，每家先充 5 元通常够测试。"
    "实际可充金额以各平台为准。"
)


def matches(plan):
    """The Premiere preset can omit the auxiliary cloud clock."""
    return {
        k: (r.vendor, r.model)
        for k, r in models.listening_plan(plan).items()
        if not r.endpoint
    } == SAMPLED


class CostHint(QFrame):
    """No network requests or billing operations on open or on details."""

    def __init__(self):
        super().__init__()
        self.setObjectName("costHint")
        self.setStyleSheet("""
            QFrame#costHint {background:#EDF3FF; border:1px solid #D1DEFE; border-radius:12px}
            #costHint QLabel {background:transparent; border:0; color:#536785; font-size:12px}
            #costHint QLabel#headline {color:#1647BB; font-weight:700; font-size:15px}
            #costHint QFrame#divider {background:#CEDCFA; border:none}
            #costHint QPushButton#about {background:transparent; border:0; min-height:19px;
                padding:0 3px; font-size:12px; color:#2459EA; font-weight:600}
            #costHint QPushButton#about:hover {text-decoration:underline}
        """)
        layout = QGridLayout(self)
        layout.setContentsMargins(15, 8, 15, 8)
        layout.setVerticalSpacing(3)
        layout.setHorizontalSpacing(10)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(3, 2)
        self.amount = QLabel(REFERENCE)
        self.trial = QLabel(TRIAL)
        for text in (self.amount, self.trial):
            text.setObjectName("headline")
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.amount, 0, 0, 1, 2)
        self.details = QPushButton("费用说明")
        self.details.setObjectName("about")
        self.details.setAutoDefault(False)
        self.details.setCursor(Qt.PointingHandCursor)
        self.details.clicked.connect(self.explain)
        layout.addWidget(QLabel("国产日常档 · 三家合计"), 1, 0)
        layout.addWidget(self.details, 1, 1, Qt.AlignLeft)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedWidth(1)
        layout.addWidget(divider, 0, 2, 2, 1)
        layout.addWidget(self.trial, 0, 3)
        suggestion = QLabel("优先用免费额度。三家共 15 元，通常够测试。")
        suggestion.setWordWrap(True)
        layout.addWidget(suggestion, 1, 3)

    def explain(self):
        box = QMessageBox(self)
        box.setWindowTitle("solosub · 费用说明")
        box.setTextFormat(Qt.PlainText)
        box.setText(DETAILS)
        box.setStandardButtons(QMessageBox.Ok)
        box.button(QMessageBox.Ok).setText("知道了")
        box.exec()
