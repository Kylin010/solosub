"""Shared GUI/CLI entry point for relocatable application directories."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main(argv=None):
    from .distribution import ROOT, USER

    args = list(sys.argv[1:] if argv is None else argv)
    args = [arg for arg in args if not arg.startswith("-psn_")]
    base = (
        Path(sys.prefix).resolve()
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )
    plugins = base / "PySide6" / "Qt" / "plugins"
    if plugins.is_dir():
        os.environ["QT_PLUGIN_PATH"] = str(plugins)
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    USER.mkdir(parents=True, exist_ok=True)
    from .domestic.launch import entrypoint

    if args[:1] == ["--domestic"]:
        return entrypoint(args[1:])
    if args[:1] == ["--cli"]:
        from .cli import entrypoint as legacy

        sys.argv = [str(ROOT / "solosub"), *args[1:]]
        return legacy()
    if args[:1] == ["--guide"]:
        os.environ["SOLOSUB_OPEN_GUIDE"] = "1"
        args.pop(0)
    if args[:1] == ["--workbench"]:
        os.environ["SOLOSUB_OPEN_GUIDE"] = "0"
        args.pop(0)
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    class Desktop(QApplication):
        """Finder can deliver file-open events instead of command-line paths."""

        def event(self, ev):
            if ev.type() == QEvent.Type.FileOpen and ev.file():
                if getattr(self, "workspace", None):
                    self.workspace.add([Path(ev.file())])
                else:
                    self.pending_files.append(Path(ev.file()))
                return True
            return super().event(ev)

    app = Desktop([sys.argv[0]])
    app.pending_files = []
    if sys.platform == "darwin":
        for source, family in (
            ("Microsoft YaHei UI", "PingFang SC"),
            ("Microsoft YaHei", "PingFang SC"),
            ("Segoe UI", "Helvetica Neue"),
            ("Cascadia Mono", "Menlo"),
        ):
            QFont.insertSubstitution(source, family)
        app.setApplicationDisplayName("SoloSub")
    return entrypoint(["--interactive", *args])
