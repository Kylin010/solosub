"""A local, cancellable file chooser for Premiere. No host dialogs or network calls."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TYPES = {
    "draft": ("导入参考稿", "稿件 (*.txt *.md *.docx)", (".txt", ".md", ".docx")),
    "srt": ("选择字幕", "字幕 (*.srt)", (".srt",)),
    "alignment": ("仅对轴 · 选择定稿", "字幕或文稿 (*.srt *.txt)", (".srt", ".txt")),
}


def choose(kind, *, opened=None):
    # This process owns the dialog. A Windows shell extension cannot block
    # Premiere's ExtendScript thread, even when a directory is inaccessible.
    from PySide6.QtCore import QLibraryInfo, QStandardPaths, Qt, QTimer, QTranslator
    from PySide6.QtGui import QCursor
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

    app = QApplication.instance() or QApplication(["solosub"])
    app.setApplicationName("solosub")
    translator = QTranslator()
    if translator.load(
        "qtbase_zh_CN",
        QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath),
    ):
        app.installTranslator(translator)
    title, filters, _ = TYPES[kind]
    directory = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DocumentsLocation
    )
    dialog = QFileDialog()
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setOption(QFileDialog.Option.DontUseCustomDirectoryIcons, True)
    dialog.setWindowTitle("solosub · " + title)
    dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
    dialog.setDirectory(directory)
    dialog.setNameFilter(filters)
    dialog.setLabelText(QFileDialog.DialogLabel.Accept, "打开")
    dialog.setLabelText(QFileDialog.DialogLabel.Reject, "取消")
    # Prefer the screen where the panel button was clicked on multi-display desks.
    screen = app.screenAt(QCursor.pos()) or app.primaryScreen()
    area = screen.availableGeometry()
    dialog.resize(min(820, area.width()), min(510, area.height()))
    dialog.move(area.center() - dialog.rect().center())

    def foreground():
        # Wait for the native window to be mapped before requesting focus.
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()
        if opened:
            opened()

    QTimer.singleShot(0, foreground)
    # Also close an orphaned chooser if Premiere was terminated.
    expiry = QTimer(dialog)
    expiry.setSingleShot(True)
    expiry.timeout.connect(dialog.reject)
    expiry.start(185_000)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    files = dialog.selectedFiles()
    return Path(files[0]) if files else None


_TIMING = re.compile(
    r"(?:[ \t]*\d+[ \t]*\n)?[ \t]*(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})"
    r"[ \t]*-->[ \t]*(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})[^\n]*\n"
)


def _ms(hh, mm, ss, ms):
    return ((int(hh) * 60 + int(mm)) * 60 + int(ss)) * 1000 + int(ms)


def read_cues(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("字幕超过 16 MB，请检查文件。")
    try:
        body = path.read_text("utf-8-sig").strip()
    except UnicodeError as exc:
        raise ValueError("请把字幕另存为 UTF-8 编码。") from exc
    if not body or "\x00" in body or "\ufffd" in body:
        raise ValueError("字幕为空或存在乱码，请检查 UTF-8 编码。")
    groups = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", body)
    end = 0
    rows = []
    for i, item in enumerate(groups, 1):
        m = _TIMING.match(item)
        if not m or not item[m.end() :].strip():
            raise ValueError(f"第 {i} 条字幕格式有误，请检查 SRT。")
        start, stop = _ms(*m.groups()[:4]), _ms(*m.groups()[4:])
        if start < end or stop <= start:
            raise ValueError(f"第 {i} 条时间重叠或无效，请先调轴。")
        rows.append((start / 1000, stop / 1000, item[m.end():].strip()))
        end = stop
    return rows


def inspect_srt(path):
    rows = read_cues(path)
    return {"event": "srt", "path": str(path), "count": len(rows), "end": rows[-1][1]}


def read_file(kind, path):
    if path.suffix.casefold() not in TYPES[kind][2] or not path.is_file():
        raise ValueError("文件类型不符或文件不可用。")
    if kind == "srt":
        return inspect_srt(path)
    if kind == "alignment":
        from .retime import read_draft

        draft = read_draft(path)
        return {"event": kind, "path": str(draft.path), "count": len(draft.lines), "digest": draft.digest}
    from .domestic.manuscript import read_document

    return {"event": "draft", "text": read_document(path)}


def send(item):
    print(json.dumps(item, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=tuple(TYPES))
    args = parser.parse_args()
    try:
        # An existing import or a drop can supply the path over stdin. Never send
        # the transcript back to the CEP process or put it on a command line.
        supplied = sys.stdin.read() if args.kind == "alignment" else ""
        path = Path(json.loads(supplied)["path"]) if supplied else choose(
            args.kind, opened=lambda: send({"event": "picker"})
        )
        if path is None:
            send({"event": "cancel"})
        else:
            send({"event": "reading"})
            send(read_file(args.kind, path))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ImportError) as exc:
        send(
            {
                "event": "error",
                "message": str(exc)
                if isinstance(exc, ValueError)
                else "文件无法打开，请检查权限或安装环境。",
            }
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
