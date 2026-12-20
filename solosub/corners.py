"""Native desktop rounding for solosub windows. PR owns the outside of docked panels."""

import os

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QDialog, QMainWindow, QWidget


def install(app):
    if (
        os.name == "nt"
        and app.platformName() == "windows"
        and not hasattr(app, "_solosub_corners")
    ):
        app._solosub_corners = WindowCorners(app)
        app.installEventFilter(app._solosub_corners)


class WindowCorners(QObject):
    """Prefer DWM so Windows still manages the shadow and snap/maximize state."""

    def __init__(self, app):
        super().__init__(app)
        import ctypes as c
        from ctypes import wintypes as w

        self.native = c.windll.dwmapi.DwmSetWindowAttribute
        self.native.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]
        self.native.restype = c.c_long
        self.preference = w.DWORD(2)  # DWMWCP_ROUND
        self.rect = w.RECT
        self.get_rect = c.windll.user32.GetWindowRect
        self.get_rect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        self.make = c.windll.gdi32.CreateRoundRectRgn
        self.make.argtypes = [c.c_int] * 6
        self.make.restype = w.HRGN
        self.apply = c.windll.user32.SetWindowRgn
        self.apply.argtypes = [w.HWND, w.HRGN, w.BOOL]
        self.free = c.windll.gdi32.DeleteObject
        self.free.argtypes = [w.HRGN]
        self.ref = c.byref

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QEvent.Show, QEvent.Resize, QEvent.WindowStateChange):
            return False
        if not isinstance(obj, QWidget) or not obj.isWindow() or not obj.isVisible():
            return False
        if (
            not isinstance(obj, (QDialog, QMainWindow))
            and obj.windowType() != Qt.Window
        ):
            return False
        if kind != QEvent.Show and not getattr(obj, "_round_fallback", False):
            return False
        hwnd = int(obj.winId())
        if kind == QEvent.Show:
            obj._round_fallback = (
                self.native(hwnd, 33, self.ref(self.preference), 4) != 0
            )
        if not obj._round_fallback:
            return False
        if obj.isFullScreen() or obj.isMaximized():
            self.apply(hwnd, None, True)
            return False
        rect = self.rect()
        if self.get_rect(hwnd, self.ref(rect)):
            diameter = round(24 * obj.devicePixelRatioF())
            rgn = self.make(
                0,
                0,
                rect.right - rect.left + 1,
                rect.bottom - rect.top + 1,
                diameter,
                diameter,
            )
            if rgn and not self.apply(hwnd, rgn, True):
                self.free(rgn)
        return False
