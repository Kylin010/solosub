# SPDX-License-Identifier: AGPL-3.0-only
"""Display the bundled WeChat appreciation card without a network request."""

import hashlib
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QSizePolicy, QVBoxLayout

CARD = Path(__file__).with_name("wechat-appreciation.png")
CARD_SHA256 = "ed70d0769cb0692cda9be310584ba65ae5466535fe60121c25910150abac9b09"


def card_bytes():
    """Only display the reviewed payment destination, never an arbitrary local file."""
    try:
        if CARD.is_symlink() or not CARD.is_file() or CARD.stat().st_size > 1024 * 1024:
            return None
        data = CARD.read_bytes()
    except OSError:
        return None
    return data if hashlib.sha256(data).hexdigest() == CARD_SHA256 else None


def show_card(parent, data):
    dialog = Appreciation(parent, data)
    dialog.exec()
    dialog.deleteLater()


class Appreciation(QDialog):
    def __init__(self, parent, data):
        super().__init__(parent)
        self.setWindowTitle("微信赞赏 · SoloSub")
        self.setWindowIcon(parent.windowIcon())
        self.setObjectName("appreciation")
        self.setStyleSheet("""
            QDialog#appreciation { background: white; }
            #appreciation QLabel { background: transparent; color: #48617c; font-size: 14px; }
            #appreciation QLabel#thanks { color: #15294b; font-size: 20px; font-weight: bold; }
            #appreciation QPushButton { border: 1px solid #cbd9ed; border-radius: 8px;
                background: #f7faff; color: #2459d6; min-height: 32px; padding: 0 16px; }
            #appreciation QPushButton:hover { background: #e6efff; }
        """)
        self._original = QPixmap()
        self._original.loadFromData(data, "PNG")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(9)
        title = QLabel("谢谢你支持 SoloSub")
        title.setObjectName("thanks")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        note = QLabel("如果 SoloSub 帮你省了时间，欢迎用微信扫一扫。")
        note.setWordWrap(True)
        note.setAlignment(Qt.AlignCenter)
        layout.addWidget(note)
        self.image = QLabel()
        self.image.setAccessibleName("开发者的微信赞赏码")
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.image, 1)
        buttons = QDialogButtonBox()
        buttons.addButton("关闭", QDialogButtonBox.RejectRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumSize(335, 405)
        self.resize(488, min(590, self.screen().availableGeometry().height() - 75))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        ratio = self.devicePixelRatioF()
        pix = self._original.scaled(
            self.image.size() * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        pix.setDevicePixelRatio(ratio)
        self.image.setPixmap(pix)
