"""Native dialogs shared by the Premiere panel and desktop. Stdin carries no keys."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from . import premiere
from .domestic import launch, studio
from .domestic.handoff import ExportDialog
from .domestic.hoist import font, logo
from .domestic.media_control import edit_script
from .domestic.preferences import Preferences
from .domestic.preview import delivered_subtitle, doubts, open_web_preview
from .domestic.studio_widgets import button, label
from .domestic.workbench import Workbench
from .premiere_picker import inspect_srt

ACTIONS = {
    "welcome",
    "management",
    "lettering",
    "guide",
    "advanced",
    "options",
    "export",
    "details",
    "terms",
    "preview",
    "review",
    "timing",
    "script",
    "files",
    "record",
    "queue",
    "full",
}


def front(widget):
    def show():
        widget.raise_()
        widget.activateWindow()

    QTimer.singleShot(0, show)


def clip_from_result(data):
    """Reopen only a finished job and constrain derived paths to its output directory."""
    folder = Path(data["folder"]).resolve(strict=True)
    media = Path(data["media"]).resolve(strict=True)
    if (
        not media.is_file()
        or media.suffix.lower() not in (".mp4", ".wav")
        or media.parent != folder.parent
    ):
        raise ValueError("成稿和原始导出音频不匹配。")
    report = folder / "本片用量与验收.json"
    if report.resolve().parent != folder or report.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("无法读取复核记录。")
    stats = json.loads(report.read_text("utf-8-sig"))
    if stats.get("video") != media.name:
        raise ValueError("没有找到同一任务的字幕记录。")
    audio, description, _ = studio.media_info(media)
    title = data.get("title") or media.stem
    clip = studio.Clip(
        media, audio, description, stats.get("category", ""), "", "", 0, title
    )
    name = stats.get("subtitle_file")
    if not name or Path(name).name != name:
        raise ValueError("字幕路径不完整。")
    path = folder / name
    if data.get("lane") == "single":
        path = path.with_name(path.stem + " · 单行.srt")
    if (
        not path.is_file()
        or path.suffix.lower() != ".srt"
        or path.resolve().parent != folder
    ):
        raise ValueError("未找到选中的 SRT 文件。")
    clip.result = path
    clip.stats = stats
    clip.state = "字幕已完成"
    clip.checked = True
    clip.terms = stats.get("approved_terms", [])
    clip.cost = stats.get("current", {}).get("current_cny", 0)
    clip.usd = stats.get("current", {}).get("current_usd", 0)
    clip.unknown = stats.get("current", {}).get("unmetered", 0)
    return clip


def prefs(parent, mode, cfg, dest, payload):
    dialog = Preferences(parent, cfg, dest)
    dialog.profile_path = payload.get("settings", {}).get("profile_path") or None
    dialog.tab({"guide": 0, "advanced": 1, "options": 2}[mode])
    focus = {"layout": dialog.lengths, "folder": dialog.dest}.get(payload.get("focus"))
    if focus is not None:
        QTimer.singleShot(70, lambda: dialog.scroll.ensureWidgetVisible(focus, 0, 28))
    front(dialog)
    if dialog.exec():
        adjusted = dialog.applied_options()
        path = Path(dialog.dest.text()).resolve()
        return {
            "settings": premiere.export_options(adjusted, path, dialog.profile_path)
        }
    return {}


def queue_window(app, action, cfg, dest, payload):
    """A connected native queue. Only the user's selected result can return to CEP."""
    media = payload.get("sequence_media") if action == "full" else None
    if media and (
        not Path(media).is_file() or Path(media).suffix.lower() not in (".wav", ".mp4")
    ):
        raise ValueError("请重新导出序列。")
    paths = [media] if media else payload.get("files", []) if action == "files" else []
    if not isinstance(paths, list) or not all(
        isinstance(v, str) and Path(v).is_file() for v in paths
    ):
        raise ValueError("无法打开拖入的素材。")
    w = Workbench(
        [Path(p) for p in paths],
        cfg,
        Path(media).parent if media else dest,
        preferences=QSettings("SoloSub", "PremiereQueue" if media else "PremiereBatch"),
    )
    w.setWindowTitle("solosub · Premiere 工作台")
    if media and w.current:
        clip = w.current
        clip.title = cfg.title
        clip.kind = payload.get("kind") or "自动判断"
        clip.project = cfg.tags
        clip.prompt = cfg.prompt
        clip.manuscript = cfg.manuscript
        w.choose(w.tasks.index(clip))
    result = {}
    sent_tokens = set()

    def complete(event):
        token, action, outcome = event
        if (
            not media
            or action != "result"
            or outcome[0] != "ok"
            or token in sent_tokens
            or w.stop.is_set()
            or w.quitting
        ):
            return
        target = w.last_finished
        if target is None or target.path != Path(media).resolve():
            return
        sub = delivered_subtitle(target)
        if not sub:
            return
        try:
            srt = inspect_srt(sub)
        except (ValueError, OSError):
            w.set_note("成稿已保存，未能核验上轨文件。可以从 PR 手动导入。")
            return
        sent_tokens.add(token)
        premiere.send("sequence_ready", srt=srt)
        w.set_note("成稿已发回 PR。请在面板查看上轨结果。")

    w.bus.event.connect(complete, Qt.ConnectionType.QueuedConnection)
    if media:
        def aligned(path, info):
            if not info.get("issues") and path.resolve() == Path(media).resolve() and not w.quitting:
                premiere.send("sequence_ready", srt=info)

        w.retimed.connect(aligned)
    bar = QWidget(w)
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(14, 5, 14, 4)
    layout.addWidget(
        label(
            "Premiere · 当前序列生成后自动上轨"
            if media
            else "Premiere · 选择一份成稿，送回当前序列"
        )
    )
    layout.addStretch()
    go = button("送回 PR", "check", "primary")

    def deliver():
        if w.busy:
            w.set_note("请在完成当前任务后送回。")
            return
        sub = delivered_subtitle(w.current)
        if not sub:
            w.set_note("请先选择已完成字幕的素材。")
            return
        try:
            result["srt"] = inspect_srt(sub)
        except (OSError, ValueError):
            w.set_note("暂时无法读取选中的成稿。")
            return
        result["sequence_result"] = bool(
            media and Path(media).resolve() == w.current.path
        )
        w.close()

    go.clicked.connect(deliver)
    layout.addWidget(go)
    w.host.insertWidget(0, bar)
    w.show()
    front(w)
    if action == "record":
        QTimer.singleShot(120, w.record)
    elif action == "files" and not paths:
        QTimer.singleShot(120, w.pick)
    app.exec()
    return result


def run(app, action, payload):
    if action not in ACTIONS or not isinstance(payload, dict):
        raise ValueError("工作台操作无效。")
    if action in ("welcome", "management"):
        from .setup_center import Guide
        dialog = Guide(management=action == "management", page=1 if action == "management" else 0)
        front(dialog)
        dialog.exec()
        return {}
    cfg = premiere.options(payload)
    dest = Path(payload["output_root"]).resolve()
    if action == "lettering":
        from .domestic.lettering_dialog import LetteringDialog
        from .lettering import Frame

        spec = payload.get("frame")
        dialog = LetteringDialog(
            source=payload.get("source") or None,
            dest=dest,
            frame=Frame.parse(spec) if spec else None,
            xy=(cfg.caption_x, cfg.caption_y),
        )
        front(dialog)
        dialog.exec()
        return dialog.reply
    if action in ("files", "record", "queue", "full"):
        return queue_window(app, action, cfg, dest, payload)
    if action in ("guide", "advanced", "options"):
        return prefs(None, action, cfg, dest, payload)
    data = payload.get("result")
    clip = clip_from_result(data) if data else None
    if action == "export":
        src = delivered_subtitle(clip) if clip else None
        if not src and payload.get("source"):
            src = Path(payload["source"]).resolve(strict=True)
            if src.suffix.lower() != ".srt":
                raise ValueError("请选择 SRT。")
        pos = (
            clip.stats.get("caption_position", (50, 4))
            if clip
            else (cfg.caption_x, cfg.caption_y)
        )
        dlg = ExportDialog(None, src, clip.title if clip else "", pos, gap_ms=cfg.gap_ms,
                            page=src.parent / "打开字幕复听.html" if clip and src else None,
                            selected=src if not clip or data.get("lane") else None)
        front(dlg)
        dlg.exec()
        return {"saved": str(dlg.last)} if getattr(dlg, "last", None) else {}
    if not clip:
        raise ValueError("请先生成字幕。")
    folder = clip.result.parent
    if action in ("review", "timing"):
        page = folder / "打开字幕复听.html"
        if not page.is_file() or page.resolve().parent != folder:
            raise ValueError("未生成对应复听页面。")
        url = QUrl.fromLocalFile(str(page))
        if action == "timing":
            url.setFragment("timing")
        if not QDesktopServices.openUrl(url):
            raise ValueError("未能打开本地复听页。")
        return {"opened": True}
    if action == "preview":
        index = payload.get("problem")
        items = doubts(clip)
        issue = items[index] if type(index) is int and 0 <= index < len(items) else None
        open_web_preview(clip, issue)
        return {"opened": True}
    owner = Workbench([], cfg, dest)
    owner.current = clip
    owner.tasks = [clip]
    if action == "details":
        owner.summary()
    elif action == "terms":
        studio.StudioController.view_terms(owner)
    elif action == "script":
        path = folder / "口播文稿.txt"
        if not path.is_file() or path.resolve().parent != folder:
            raise ValueError("当前成稿没有口播文稿。")
        edit_script(owner, path)
    return {}


def main():
    try:
        if len(sys.argv) != 2 or sys.argv[1] not in ACTIONS:
            raise ValueError("工作台操作无效。")
        payload = json.load(sys.stdin)
        from .corners import install

        app = QApplication.instance() or QApplication(["solosub"])
        install(app)
        app.setStyle("Fusion")
        app.setFont(font(14))
        app.setWindowIcon(QIcon(logo(64)))
        result = run(app, sys.argv[1], payload)
        premiere.send("tool", **result)
        return 0
    except Exception as exc:  # noqa: BLE001 - never show a command line or request content to CEP
        premiere.send("error", message=launch.error_message(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
