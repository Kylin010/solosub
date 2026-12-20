"""Follow an opted-in CEP panel from the desktop, without starting a background service."""

from threading import Thread

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from . import __version__, panel_setup
from .distribution import PORTABLE, IS_MAC, UNIX_BUNDLE


class PanelSync(QObject):
    changed = Signal(object, str)
    _received = Signal(object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        self.active = False
        self.manual = False
        self.waiting = False
        self._received.connect(self.completed)

    def start(self, *, manual=False):
        self.manual = self.manual or manual
        if self.active:
            return
        self.timer.stop()
        self.active = True
        requested = self.manual

        def check():
            error = ""
            try:
                status = panel_setup.sync_existing(manual=requested)
            except Exception:
                # Do not interrupt rendering or expose a private path in the status bar.
                status = panel_setup.PanelStatus("failed")
                error = "PR 插件未同步，请在「设置 → PR 插件与更新」重试。"
            try:
                self._received.emit(status, error)
            except RuntimeError:
                pass  # The application was closed during the filesystem check.

        # An in-progress atomic replacement must finish even if the window closes.
        Thread(target=check, name="SoloSub-CEP", daemon=False).start()

    @Slot(object, str)
    def completed(self, status, error):
        self.active = False
        if status.state == "waiting":
            self.timer.start(2500)
            if self.waiting:
                return
            self.waiting = True
            note = "请保存工程并退出 PR，保持 SoloSub 打开，插件会自动同步。"
        else:
            self.waiting = self.manual = False
            note = {
                "updated": f"PR 插件已更新至 v{__version__}，可以重新打开 PR。",
                "modified": "PR 插件文件有改动，已保留。请查看「PR 插件与更新」。",
                "temporary": "请将 SoloSub 放入「应用程序」后重新打开。",
            }.get(status.state, error)
        self.changed.emit(status, note)


def controller(app):
    if not (PORTABLE or (IS_MAC and UNIX_BUNDLE)):
        return None
    if not hasattr(app, "_solosub_panel_sync"):
        app._solosub_panel_sync = PanelSync(app)
    return app._solosub_panel_sync


def follow_on_launch(app, window):
    sync = controller(app)
    if sync is None or not panel_setup.state() or not panel_setup.enabled():
        return

    def report(status, note):
        if note and window.busy is None:
            window.set_note(note)

    sync.changed.connect(report)
    sync.timer.start(150)
