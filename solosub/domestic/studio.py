"""solosub local studio. All inference is delegated to the same pipeline as the CLI."""

from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from concurrent.futures import CancelledError
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event, Thread

import av
from PySide6.QtCore import QObject, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QIcon,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QWidget,
)

from . import models, pipeline, notify
from ..usage_display import compact_count, elapsed_time
from .connection import NetworkPause
from .hoist import A, Hoist, PHASES, font, logo, icon
from .launch import DEST, error_message, health, installed_local, split_terms, suggested_output
from .intake import DEFAULT_LOCAL, PROMPT_LIMIT, prompt_warning
from .task_store import Task, MediaChanged, ResumeChanged, fingerprint
from .preferences import Preferences
from .studio_widgets import (
    STYLE,
    Combo,
    Switch,
    button,
    label,
    stack,
    trim,
)

TYPES = {
    "自动判断": ("auto", ""),
    "口播转文字": ("commentary", "口播转文字"),
    "游戏实况": ("commentary", "游戏实况"),
    "游戏解说": ("commentary", "游戏解说"),
    "游戏推荐与评测": ("commentary", "游戏推荐与评测"),
    "知识科普": ("commentary", "知识科普"),
    "数码科技": ("commentary", "数码科技"),
    "生活记录": ("commentary", "生活记录"),
    "影视与漫画解说": ("commentary", "影视与漫画解说"),
    "教学演示": ("commentary", "教学演示"),
    "单人讲解": ("commentary", "单人讲解"),
    "剧情对白 / PV": ("scripted", "剧情对白 / PV"),
}
FORMATS = "*.mp4 *.mkv *.mov *.webm *.m4a *.wav *.flac *.mp3 *.aac *.avi *.ogg *.ts *.m4v *.opus *.mxf"


def duration(seconds):
    n = max(0, int(seconds))
    return (
        str(n // 3600) + ":" if n >= 3600 else ""
    ) + f"{n // 60 % 60:02d}:{n % 60:02d}"


def options_for(opts, kind, project, prompt, track, online):
    if len(prompt) > PROMPT_LIMIT:
        raise ValueError(prompt_warning(len(prompt)))
    default = ("scripted" if opts.mode == "scripted" else "commentary", kind.strip())
    mode, category = TYPES.get(kind, default)
    names = []
    contextual = []
    for line in prompt.splitlines():
        s = line.strip()
        if not s:
            continue
        parts = split_terms(s)
        if parts and all(
            re.fullmatch(r"[\w.\-·+/ ]{1,26}", x) and (len(x) <= 10 or x.isascii())
            for x in parts
        ):
            names.extend(parts)
        else:
            contextual.append(s)
    return replace(
        opts,
        tags=project.strip(),
        terms=tuple(dict.fromkeys(names)),
        prompt="\n".join(contextual),
        mode=mode,
        category=category,
        track=track + 1,
        web=online,
    )


def media_title(path, tag):
    """Use only the local title field, never subtitles, tags or comments."""
    title = tag
    if not title:
        side = path.with_suffix(".info.json")
        try:
            if side.is_file() and side.stat().st_size < 4_000_000:
                title = json.loads(side.read_text("utf-8-sig")).get("title", "")
        except (OSError, ValueError, AttributeError):
            title = ""
    if not isinstance(title, str) or not title.strip():
        title = re.sub(
            r"(?i)(?:^|[ _-])(?:BV[0-9a-z]{10}|[0-9]{3,4}p|[0-9]+fps)(?=[ _-]|$)",
            "",
            path.stem,
        ).strip(" _-")
    return re.sub(r"\s+", " ", title).strip()[:200]


def media_info(path):
    with av.open(str(path)) as f:
        tracks = []
        for i, stream in enumerate(f.streams.audio,1):
            tags=stream.metadata
            name=" ".join((tags.get("title") or tags.get("handler_name") or "").split())
            if name in ("SoundHandler","Core Media Audio"):name=""
            language=(tags.get("language") or "").lower()
            language={"und":"","zho":"中文","chi":"中文","zh":"中文","eng":"英语","jpn":"日语","kor":"韩语"}.get(language,language)
            tracks.append("  ·  ".join(v for v in (
                f"音轨 {i}",name,language,stream.codec.name.upper(),f"{stream.channels} 声道"
            ) if v))
        if not tracks:
            raise ValueError("没有可用音轨。")
        desc = (
            duration((f.duration or 0) / av.time_base)
            + "   ·   "
            + path.suffix[1:].upper()
        )
        if f.streams.video:
            desc += f"   ·   {f.streams.video[0].height}p"
        return tracks, desc, media_title(path, f.metadata.get("title"))


@dataclass
class Clip:
    path: Path
    tracks: list
    info: str
    kind: str
    project: str
    prompt: str
    track: int
    title: str = ""
    state: str = "待处理"
    note: str = ""
    checked: bool = False
    result: Path | None = None
    terms: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    cost: float = 0.0
    usd: float = 0.0
    unknown: int = 0
    elapsed: int = 0
    recording: bool = False
    resume_point: tuple[int, float] | None = None
    manuscript: str = field(default="", repr=False)
    feed: object = field(default=None, repr=False, compare=False)
    task: Task = field(default_factory=Task, repr=False, compare=False)

    def amounts(self):
        return money(self.cost, self.usd, self.unknown)

    def cost_label(self):
        if self.unknown and not (self.cost or self.usd):
            return "待核算"
        latest = self.stats.get("current", {})
        if self.result and "current_cny" in latest and (
            abs(self.cost - latest["current_cny"]) > 0.0005 or
            abs(self.usd - latest.get("current_usd",0)) > 0.00005
        ):
            return "累计估算 " + self.amounts()
        return "估算 " + self.amounts()


def money(cny, usd=0, missing=0):
    values = []
    if cny:
        values.append(f"¥{cny:.3f}")
    if usd:
        values.append(f"${usd:.4f}")
    if missing:
        values.append("部分待核" if values else "待核算")
    return " + ".join(values) if values else "¥0.000"


class Bus(QObject):
    # One signal preserves order across messages from the same producer.
    event = Signal(object)


class Reporter:
    def __init__(self, bus, stop, token, feed=None, checkpoint=None):
        self.model_feed = feed
        self.checkpoint = checkpoint
        self.bus = bus
        self.stop = stop
        self.token = token

    def __call__(self, msg):
        pass  # CLI logging is separate from the GUI's typed progress events.

    def stopped(self):
        return self.stop.is_set()

    def model_activity(self, role, model, delta):
        self.bus.event.emit((self.token, "model", (role, model, delta)))

    def progress(self, phase, fraction, message, **extra):
        self.bus.event.emit((self.token, "progress", (phase, fraction, message, extra)))

    def network(self, offline):
        self.bus.event.emit((self.token, "network", offline))

    def finish(self, result):
        self.bus.event.emit((self.token, "result", result))


def process(clip, out, opts, reporter):
    checkpoint = getattr(reporter, "checkpoint", None)
    try:
        if checkpoint:
            checkpoint.verify_media(clip.path, reporter.stopped)
        answer = pipeline.run(clip.path, out, opts, report=reporter)
        if checkpoint:
            checkpoint.remember(completed=True)
        reporter.finish(("ok", answer))
    except Exception as e:
        transport = "local"
        event = "failed"
        if isinstance(e, CancelledError):
            state, message, event = "stop", error_message(e), "stopped"
        elif isinstance(e, ResumeChanged):
            state, message = "changed", "原进度和当前输入不一致，本次未重新提交。"
        elif isinstance(e, (MediaChanged, FileNotFoundError)) and (
            isinstance(e, MediaChanged) or not clip.path.is_file()
        ):
            state, message = "missing", "原素材已移动或内容有变，请在批量处理里重新定位。"
        elif isinstance(e, NetworkPause):
            state, message, event, transport = "paused", str(e), "paused", "network"
        elif isinstance(e, BrokenPipeError) or isinstance(e.__cause__, BrokenPipeError):
            event = "pipe"
            problem = e if isinstance(e, BrokenPipeError) else e.__cause__
            transport = getattr(problem, "solosub_transport", "subprocess")
            message = ("网络连接" if transport == "network" else "本地子进程管道") + "已断开。"
            state = "paused" if transport == "network" else "local-pipe"
        else:
            state, message = "error", error_message(e)
        if checkpoint:
            try:
                checkpoint.event(transport, event)
            except Exception:
                message += " 无法写入本地诊断记录。"
        reporter.finish((state, message))


class StudioController(QWidget):
    def __init__(self, media, settings, dest, *, preferences=None):
        super().__init__()
        self.opts = replace(settings)
        self.store = preferences
        from ..project_session import preferences as monitor_settings
        try:
            stored = json.loads(self.store.value("monitor", "{}")) if self.store else {}
        except (ValueError, TypeError):
            stored = {}
        self.opts.monitor = monitor_settings(self.opts.monitor or stored)
        if self.store:
            from ..typeset import profile

            try:
                saved = json.loads(self.store.value("caption_lengths", "{}"))
                self.opts.caption_lengths = profile(saved or settings.caption_lengths)
            except (TypeError, ValueError):
                self.opts.caption_lengths = profile(settings.caption_lengths)
        if self.store:
            from ..interchange import DEFAULT_GAP_MS, checked_gap
            if settings.gap_ms == DEFAULT_GAP_MS:
                try:
                    self.opts.gap_ms = checked_gap(int(self.store.value("gap_ms", DEFAULT_GAP_MS)))
                except (ValueError, TypeError, OverflowError):
                    self.opts.gap_ms = DEFAULT_GAP_MS
        if self.store and not settings.double_stops:
            self.opts.double_stops = str(self.store.value("double_stops", False)).lower() in ("1", "true")
        if self.store and not settings.single_line:
            self.opts.single_line = str(self.store.value("single_line", False)).lower() in (
                "1",
                "true",
            )
        if self.store and (settings.caption_x, settings.caption_y) == (50, 4):
            for key in ("caption_x", "caption_y"):
                value = self.store.value(key, getattr(settings, key))
                if str(value).isdigit() and 0 <= int(value) <= 100:
                    setattr(self.opts, key, int(value))
        self.dest = Path(dest)
        if (
            self.store
            and self.store.value("folder")
            and self.dest.resolve() == DEST.resolve()
        ):
            self.dest = Path(self.store.value("folder"))
        self.setWindowTitle("solosub · 字幕工作台")
        self.setWindowIcon(QIcon(logo(64)))
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Window)
        self.setMinimumSize(820, 590)
        self.resize(1030, 750)
        self.setObjectName("paper")
        self.setStyleSheet(STYLE)
        self.bus = Bus(self)
        self.bus.event.connect(self.event_received)
        self.loading = False
        self.tasks = []
        self.current = None
        self.busy = None
        self.todo = deque()
        self.stop = Event()
        self.waiting_for_network = False
        self.token = 0
        self.quitting = False
        self.notify_pending = False
        self.batch_ok = True
        self.stamp = 0.0
        self.extra_cost = 0.0
        self.extra_usd = 0.0
        self.extra_missing = 0
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.queue_state = None
        self._layout()
        self.setAcceptDrops(True)
        self.update_health()
        self.add(media)
        if not self.tasks:
            self.meter.reset()
        self.sync()
        self.open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        self.open_shortcut.activated.connect(self.pick)
        self.guide_shortcut = QShortcut(QKeySequence("F1"), self)
        self.guide_shortcut.activated.connect(self.guide)

    def _create_controls(self):
        """Construct only the controls used by the active workspace."""
        self.health = label("", "ready")
        self.sound_btn = button("", style="quiet")
        self.sound_btn.setCheckable(True)
        self.sound_btn.setFixedSize(37, 36)
        self.sound_btn.setChecked(
            self.store.value("completionSound", True, type=bool) if self.store else True
        )
        self.sound_btn.setIconSize(QSize(22, 22))
        self.sound_btn.toggled.connect(self.toggle_sound)
        self.toggle_sound(self.sound_btn.isChecked(), save=False)
        self.settings_btn = button(" 设置", "settings")
        self.add_btn = button(" 添加", "plus")
        self.folder_btn = button(" 输出目录", "folder", "quiet")
        self.remove_btn = button(" 移出队列", "close", "quiet")
        self.remove_btn.setToolTip("保留原始素材、调用缓存和导出的字幕")
        self.title_input = QLineEdit()
        self.project = QLineEdit()
        for editor, name, example, limit in (
            (self.title_input, "视频标题", "视频标题（可选）", 200),
            (self.project, "具体项目", "游戏名、作品名或视频主题", 140),
        ):
            editor.setAccessibleName(name)
            editor.setClearButtonEnabled(True)
            editor.setPlaceholderText(example)
            editor.setMaxLength(limit)
            editor.textChanged.connect(self.edited)
        self.project.setFixedHeight(42)
        self.online = Switch("联网核词")
        self.online.setChecked(self.opts.web)
        self.online.setToolTip("允许所选联网模型搜索公开资料。关闭后仍会使用云端听写。")
        self.online.toggled.connect(self.online_changed)
        self.kind = Combo()
        self.kind.addItems(TYPES)
        self.audio = Combo()
        self.audio.setAccessibleName("选择要识别的音轨")
        self.audio.setMinimumWidth(198)
        self.audio.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.audio.setMaximumWidth(244)
        self.audio.setFixedHeight(32)
        self.audio.setStyleSheet("padding:3px 26px 3px 9px;font-size:12px;")
        self.audio.hide()
        for selector in (self.kind, self.audio):
            selector.currentIndexChanged.connect(self.edited)
        self.prompt = QPlainTextEdit()
        self.prompt_count = QLabel()
        self.prompt_count.setAccessibleName("提示词字符数")
        self.prompt_count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.prompt.setFixedHeight(78)
        self.prompt.setTabChangesFocus(True)
        self.prompt.setAccessibleName("提示词")
        self.prompt.setPlaceholderText(
            "填写主播名、角色名，或用一句话描述内容。多个词可用逗号分隔。"
        )
        self.prompt.textChanged.connect(self.edited)
        self.terms_btn = button("查看词表", style="link")
        self.meter = Hoist()
        self.meter.arrived.connect(self.completed_sound)
        self.status = trim(label(""))
        self.price = label("")
        self.open_btn = button(" 打开复听", "open")
        self.time_btn = button(
            "调轴与导出", tip="选中字幕、同步原声并导出 SRT、ASS、TTML 或 WebVTT"
        )
        self.open_btn.setMinimumHeight(42)
        self.time_btn.setMinimumHeight(42)
        self.report_btn = button(" 明细", "arrow", "quiet")
        self.stop_btn = button(" 停止", "stop", "quiet")
        self.start_btn = button(" 生成字幕", "play", "primary")
        self.start_btn.setMinimumWidth(146)
        for control, slot in (
            (self.settings_btn, self.settings_dialog),
            (self.add_btn, self.pick),
            (self.folder_btn, self.browse),
            (self.remove_btn, self.remove),
            (self.terms_btn, self.view_terms),
            (self.open_btn, self.open_current),
            (self.time_btn, self.timeline),
            (self.report_btn, self.summary),
            (self.stop_btn, self.cancel),
            (self.start_btn, self.start),
        ):
            control.clicked.connect(slot)

    def toggle_sound(self, enabled, save=True):
        self.sound_btn.setIcon(
            icon(
                "bell" if enabled else "silent", "#057b68" if enabled else "#778885", 22
            )
        )
        state = (
            "完成提示音已开启，点击关闭" if enabled else "完成提示音已关闭，点击开启"
        )
        self.sound_btn.setToolTip(state)
        self.sound_btn.setAccessibleName(state)
        if self.store and save:
            self.store.setValue("completionSound", bool(enabled))
            self.store.sync()

    def completed_sound(self):
        if self.notify_pending and not self.busy:
            self.notify_pending = False
            if self.sound_btn.isChecked() and not self.quitting:
                notify.chime()

    def update_health(self):
        plan = models.resolve(self.opts.routes)
        status = health(
            self.opts.local,
            plan,
            web=self.online.isChecked(),
            auto=self.opts.auto_terms,
        )
        self.missing = (
            [k for k, v in status.items() if not v] if not self.opts.cached_only else []
        )
        self.health.setText(
            "●   需要配置"
            if self.missing
            else "●   "
            + ("本地回放" if self.opts.cached_only else models.plan_name(plan))
        )
        self.health.setToolTip(
            "需要配置  " + "、".join(self.missing)
            if self.missing
            else "本机配置检查通过，调用时才会验证权限与余额。"
        )
        self.health.setStyleSheet("color:#aa6825" if self.missing else "color:#118269")

    def missing_message(self):
        """Describe the actual services in this plan, not preset recommendations."""
        plan=models.resolve(self.opts.routes)
        owners={r.secret:r.name for r in plan.values() if r.secret}
        missing=list(dict.fromkeys(owners.get(k, k) for k in self.missing if k not in ("本地时间轴","SenseVoice","Neon CLI")))
        fields=[]
        if missing: fields.append("缺少 API 密钥（"+"、".join(missing)+"）")
        if "本地时间轴" in self.missing:fields.append("本地对轴模型或工具未就绪")
        if "SenseVoice" in self.missing:fields.append("未找到已选择的 SenseVoice")
        if "Neon CLI" in self.missing:fields.append("未找到 agy CLI")
        return "，".join(fields)

    def cfg(self, t):
        return replace(
            options_for(
                self.opts, t.kind, t.project, t.prompt, t.track, self.online.isChecked()
            ),
            title=t.title,
            use_title=True,
            manuscript=t.manuscript,
        )

    def pick(self):
        if self.busy:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "导入本地视频或音频", "", f"视频和音频 ({FORMATS});;所有文件 (*)"
        )
        self.add(files)

    def dragEnterEvent(self, e):
        if (
            not self.busy
            and e.mimeData().hasUrls()
            and any(x.isLocalFile() for x in e.mimeData().urls())
        ):
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.busy:
            return
        self.add([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()

    def _track_key(self,path):
        from ..dialogue import signature
        st=path.stat()
        group=getattr(self,"project_group",None)
        return "clipTrack/"+signature([group.uid if group else "",str(path),st.st_size,st.st_mtime_ns])

    def _initial_track(self,path,tracks):
        index=min(len(tracks),max(1,self.opts.track))-1
        if self.store and len(tracks)>1 and self.opts.track==1:
            try:
                saved=int(self.store.value(self._track_key(path),index))
                if 0<=saved<len(tracks):index=saved
            except (OSError,TypeError,ValueError):
                pass
        return index

    def add(self, files):
        if self.busy:
            return
        first = len(self.tasks)
        bad = []
        for f in files:
            p = Path(f).resolve()
            if any(t.path == p for t in self.tasks):
                continue
            try:
                if not p.is_file():
                    raise ValueError()
                tracks, info, embedded_title = media_info(p)
            except Exception:
                bad.append(p.name)
                continue
            kind = next(
                (
                    k
                    for k, (m, c) in TYPES.items()
                    if self.opts.mode == m and self.opts.category == c
                ),
                None,
            )
            kind = (
                kind
                or self.opts.category
                or {
                    "auto": "自动判断",
                    "commentary": "单人讲解",
                    "scripted": "剧情对白 / PV",
                }[self.opts.mode]
            )
            title = self.opts.tags
            hints = "\n".join(
                x for x in ("，".join(self.opts.terms), self.opts.prompt) if x
            )
            if not self.tasks:
                kind = self.kind.currentText() if self.kind.currentIndex() > 0 else kind
                title = self.project.text() or title
                hints = self.prompt.toPlainText() or hints
            item = Clip(
                p,
                tracks,
                info,
                kind,
                title,
                hints,
                self._initial_track(p,tracks),
            )
            try:
                item.task.source = str(p)
                item.task.fingerprint = fingerprint(p)
            except (OSError, ValueError):
                bad.append(p.name)
                continue
            item.title = self.opts.title or embedded_title
            if self.opts.manuscript and not self.tasks:
                item.manuscript=self.opts.manuscript
                self.opts=replace(self.opts,manuscript="")
            self.tasks.append(item)
        if len(self.tasks) > first:
            self.choose(first)
        if bad:
            QMessageBox.warning(
                self,
                "无法导入",
                "以下文件没有可用音轨或无法读取。\n" + "\n".join(bad[:6]),
            )
        self.sync()

    def choose(self, n):
        if n < 0 or n >= len(self.tasks) or self.busy:
            return
        self.loading = True
        t = self.tasks[n]
        self.current = t
        if self.kind.findText(t.kind) < 0:
            self.kind.addItem(t.kind)
        self.kind.setCurrentText(t.kind)
        self.project.setText(t.project)
        self.prompt.setPlainText(t.prompt)
        self.title_input.setText(t.title)
        self.title_input.setToolTip(t.title)
        self.title_input.setCursorPosition(0)
        self.audio.clear()
        self.audio.addItems(t.tracks)
        self.audio.setCurrentIndex(t.track)
        self.audio.setToolTip(self.audio.currentText())
        self.audio.setVisible(len(t.tracks) > 1)
        self.loading = False
        self.meter.reset("已导入素材，等待开始")
        if t.result:
            self.meter.value = 100.0
            self.meter.hold(t.state, ready=True)
        elif t.resume_point is not None:
            self.meter.index, self.meter.target = t.resume_point
            self.meter.value = self.meter.target
            self.meter.hold(t.state, failed=t.state == "对齐待重试")
        elif t.checked:
            self.meter.value = self.meter.target = 20.0
            self.meter.index = 0
            self.meter.hold(t.state)
        self.meter.detail = (
            f"{elapsed_time(t.elapsed)}  ·  {t.cost_label()}"
            if t.elapsed or t.cost or t.usd or t.unknown
            else ""
        )
        self.cards()
        self.sync()

    def remove(self):
        if self.busy or not self.current:
            return
        n = self.tasks.index(self.current)
        self.tasks.pop(n)
        self.current = None
        if self.tasks:
            self.choose(min(n, len(self.tasks) - 1))
        else:
            self.loading = True
            self.project.clear()
            self.title_input.clear()
            self.prompt.clear()
            self.audio.hide()
            self.kind.setCurrentIndex(0)
            self.loading = False
            self.meter.reset()
            self.sync()

    def guide(self, page=0, first=False):
        from ..setup_center import Guide
        from ..welcome import present

        active = getattr(self, "onboarding", None)
        if active is not None:
            active.go(page)
            return

        dialog = Guide(self, page=page, first=first)
        present(self, dialog, self.guide_done)

    def guide_done(self, first):
        if first and self.store is not None:
            self.store.setValue("setupGuideSeen", True)
            self.store.sync()
        if self.opts.local is None and installed_local():
            self.opts.local = DEFAULT_LOCAL
        self.update_health()
        self.sync()
        if self.missing:self.set_note(self.missing_message())

    def settings_dialog(self):
        if self.busy:
            return
        dlg = Preferences(self, self.opts, self.dest)
        if not dlg.exec():
            if self.opts.local is None and installed_local():
                self.opts.local=DEFAULT_LOCAL
            self.update_health()
            self.sync()
            return
        cfg = dlg.applied_options()
        if cfg.local is None and installed_local():
            cfg=replace(cfg,local=DEFAULT_LOCAL)
        dest = Path(dlg.dest.text())
        changed = (
            cfg
            != replace(
                self.opts,
                caption_x=cfg.caption_x,
                caption_y=cfg.caption_y,
                caption_lengths=cfg.caption_lengths,
                single_line=cfg.single_line,
                double_stops=cfg.double_stops,
                gap_ms=cfg.gap_ms,
                monitor=cfg.monitor,
                routes=models.resolve(self.opts.routes),
            )
            or dest != self.dest
        )
        self.dest = dest
        self.opts = cfg
        if self.store:
            self.store.setValue("folder", str(self.dest))
            self.store.setValue("caption_x", cfg.caption_x)
            self.store.setValue("caption_y", cfg.caption_y)
            self.store.setValue("single_line", cfg.single_line)
            self.store.setValue("double_stops", cfg.double_stops)
            self.store.setValue("gap_ms", cfg.gap_ms)
            self.store.setValue("monitor",json.dumps(cfg.monitor))
            self.store.setValue("caption_lengths", json.dumps(cfg.caption_lengths))
        self.update_health()
        if changed:
            self.invalidate_all()
        self.sync()
        if self.queue_state:
            self.queue_state.save()

    def set_note(self, s):
        self.status.setText(s)
        self.status.setToolTip(s)

    def sync(self):
        t = self.current
        busy = self.busy is not None
        self.title_input.setEnabled(not busy)
        self.remove_btn.setVisible(bool(self.tasks))
        self.folder_btn.setToolTip(str(self.dest))
        for w in [
            self.kind,
            self.project,
            self.prompt,
            self.audio,
            self.online,
            self.remove_btn,
            self.add_btn,
            self.settings_btn,
        ]:
            w.setEnabled(not busy)
        self.stop_btn.setVisible(busy)
        self.stop_btn.setEnabled(not self.stop.is_set())
        self.terms_btn.setVisible(bool(t and (t.terms or t.checked)))
        target = t and t.result
        self.open_btn.setVisible(bool(target and target.is_file()))
        self.time_btn.setVisible(
            bool(target and target.is_file() and target.suffix == ".html")
        )
        self.open_btn.setText(" 打开复听")
        self.report_btn.setVisible(bool(t and t.stats and not busy))
        self.price.setText(
            t.cost_label()
            if t and (t.cost or t.usd or t.unknown)
            else ("本地回放" if self.opts.cached_only else "")
        )
        self.price.setToolTip(
            "按服务商和模型的内置费率估算。未收录的费率标为待核算，实际扣款以平台账单为准。"
        )
        chars = len(self.prompt.toPlainText())
        warning = prompt_warning(chars)
        self.prompt_count.setText(f"{chars:,} / {PROMPT_LIMIT:,}")
        self.prompt_count.setToolTip(warning or "按字符计数，含空格、标点和换行。")
        self.prompt.setAccessibleDescription(warning or self.prompt_count.text())
        color = "#B42335" if warning else "#536477"
        style = f"color:{color};font-size:12px;font-weight:600;background:transparent;"
        if self.prompt_count.styleSheet() != style:
            self.prompt_count.setStyleSheet(style)
        self.start_btn.setEnabled(bool(t and not busy and not warning))
        count = len(self.tasks)
        if busy:
            self.start_btn.setText(" 生成中…")
        elif t and t.result and count == 1:
            self.start_btn.setText(" 重新生成")
        else:
            self.start_btn.setText(" 生成字幕" + (f"  ·  {count}" if count > 1 else ""))
        if not busy:
            plan = models.resolve(self.opts.routes)
            who = "、".join(
                dict.fromkeys(
                    r.name
                    for key, r in plan.items()
                    if key in ("seed", "omni", "clock") and r.vendor != "Local"
                )
            )
            privacy = (
                "已允许参考疑点处的视频画面"
                if self.opts.frame_reference
                else "不发送画面"
            )
            self.set_note(warning or (t.note if t and t.note else ""))
            self.start_btn.setAccessibleDescription(f"生成时使用{who}，{privacy}。")

    def invalidate(self, t):
        t.task.status = "idle"
        t.task.frozen_terms = None
        t.task.percent = 0
        t.task.phase = "prepare"
        t.task.problem = ""
        t.resume_point = None
        t.checked = False
        t.terms = []
        t.note = ""
        t.state = "待处理"
        t.result = None
        t.stats = {}
        t.feed = None
        t.elapsed = 0
        t.cost = 0
        t.usd = 0
        t.unknown = 0

    def invalidate_all(self):
        for t in self.tasks:
            self.invalidate(t)
        self.meter.reset("等待开始" if self.tasks else "等待导入素材")
        self.cards()

    def online_changed(self):
        if self.loading or self.busy:
            return
        self.update_health()
        self.invalidate_all()
        self.edited()

    def edited(self, *_):
        if self.loading or self.busy:
            return
        s = self.prompt.toPlainText()
        t = self.current
        if t:
            prev = t.state
            t.project = self.project.text().strip()
            t.prompt = s
            t.title = self.title_input.text().strip()
            self.title_input.setToolTip(t.title)
            t.kind = self.kind.currentText()
            before_track = t.track
            t.track = max(0, self.audio.currentIndex())
            self.invalidate(t)
            if before_track != t.track:
                self.audio.setToolTip(self.audio.currentText())
                t.note=f"已选择音轨 {t.track+1}，只处理这一路声音。"
                if self.store:
                    try:
                        self.store.setValue(self._track_key(t.path),t.track)
                    except OSError:
                        t.note="素材位置已变更，请重新添加。"
            if prev != t.state:
                self.cards()
            self.meter.reset("准备就绪")
        self.sync()
        if self.queue_state and t:
            self.queue_state.save()

    def pending_clips(self):
        if self.current and (
            self.current.recording
            or self.current.kind == "口播转文字"
            or self.current.resume_point is not None
        ):
            return [self.current]
        pending = [
            t for t in self.tasks
            if not t.result and not t.recording and t.kind != "口播转文字"
        ]
        return pending or ([self.current] if self.current else [])

    def start(self):
        if not self.tasks or self.busy or self.quitting:
            return
        if self.queue_state and self.queue_state.paused and self.queue_state.waiting():
            self.start_items(self.queue_state.waiting(), continuing=True)
        else:
            self.start_items(self.pending_clips())

    def start_items(self, pending, *, continuing=False):
        # Check the whole planned batch before starting the first paid request.
        if not pending or self.busy or self.quitting:
            return
        for clip in pending:
            warning = prompt_warning(len(clip.prompt))
            if warning:
                self.choose(self.tasks.index(clip))
                self.prompt.setFocus()
                self.set_note(warning)
                return
        self.update_health()
        if self.missing:
            message=self.missing_message()
            self.set_note(message)
            if any(k in self.missing for k in ("本地时间轴","SenseVoice")):
                self.guide(page=1)
                dialog = getattr(self,"onboarding",None)
                if dialog:
                    dialog.message(message+"。请先下载或导入本地模型。",True)
            else:
                self.settings_dialog()
            self.set_note(self.missing_message() if self.missing else "准备就绪。点击生成开始处理。")
            return
        if self.queue_state and not self.queue_state.begin(pending, continuing):
            return
        self.todo = deque(pending)
        self.notify_pending = False
        self.batch_ok = True
        self.next_task()

    def next_task(self):
        if not self.todo or self.quitting:
            return
        t = self.todo.popleft()
        if t is not self.current:
            self.choose(self.tasks.index(t))
        self.launch(t)

    def job_folder(self):
        project = getattr(self, "project_group", None)
        return self.dest / "项目" / project.uid[:16] if project else self.dest

    def launch(self, t):
        if self.busy:
            return
        self.token += 1
        self.stop = Event()
        self.waiting_for_network = False
        from ..live import Feed
        from ..dialogue import signature
        project = getattr(self,"project_group",None)
        plan = models.resolve(self.opts.routes)
        out = self.queue_state.output(t) if self.queue_state else suggested_output(
            t.path, self.job_folder(), track=t.track+1)
        t.feed = Feed(plan, self.opts.monitor, project, signature([t.task.source or str(t.path),t.track]))
        if self.queue_state:
            t.task.frozen_terms = self.queue_state.references(t)
        cfg = self.cfg(t)
        self.busy = (t, out)
        self.stamp = time.monotonic()
        t.elapsed = 0
        self.extra_cost = t.cost if t.checked and not t.result else 0.0
        self.extra_usd = t.usd if t.checked and not t.result else 0.0
        self.extra_missing = t.unknown if t.checked and not t.result else 0
        t.state = "处理中"
        t.task.status = "running"
        t.task.phase = "prepare"
        t.task.folder = str(out)
        t.task.problem = ""
        t.resume_point = None
        t.note = ""
        t.result = None
        self.meter.reset()
        self.meter.track_activity()
        self.meter.set_progress("prepare", 0.01, "正在读取素材")
        self.tick()
        self.timer.start()
        self.cards()
        self.sync()
        self.set_note("完成的步骤会在本机保存，已查过的词表按配置复用。")
        checkpoint = None
        if self.queue_state:
            try:
                checkpoint = self.queue_state.prepare(t, out, cfg, t.feed)
                if not self.queue_state.save():
                    raise ValueError()
            except Exception:
                self.todo.clear()
                self.event_received((self.token, "result", ("error", "未能保存任务，未发送请求。")))
                return
            if t.task.missing or not t.path.is_file():
                self.bus.event.emit((self.token, "result", ("missing", "请重新定位原素材。")))
                return
        worker = Thread(
            target=process,
            args=(
                t,
                out,
                cfg,
                Reporter(self.bus, self.stop, self.token, t.feed, checkpoint),
            ),
            daemon=True,
        )
        worker.start()

    def tick(self):
        if not self.busy:
            return
        t = self.busy[0]
        t.elapsed = int(time.monotonic() - self.stamp)
        self.meter.detail = f"{elapsed_time(t.elapsed)}  ·  {t.cost_label()}"

    def event_received(self, item):
        token, action, value = item
        if not self.busy or token != self.token:
            return
        t, out = self.busy
        if action == "network":
            if self.stop.is_set():
                return
            self.waiting_for_network = value
            if value:
                self.meter.hold("网络中断，等待自动重连")
                self.set_note(
                    "已保存进度。网络恢复后自动继续，也可以点「停止」稍后再继续。"
                )
            else:
                self.meter.message = "网络已恢复，继续生成"
                self.meter.setAccessibleName(self.meter.message)
                self.meter.live = True
                self.meter.animate()
                self.set_note("网络已恢复，沿用已完成的结果。")
            return
        if action == "model":
            self.meter.model_activity(*value)
            return
        if action == "progress":
            stage, part, message, extra = value
            if self.stop.is_set():
                return
            self.meter.set_progress(stage, part, message, **extra)
            if self.waiting_for_network:
                self.meter.hold("网络中断，等待自动重连")
            t.cost = self.extra_cost + extra.get("cost", 0)
            t.usd = self.extra_usd + extra.get("usd", 0)
            t.unknown = self.extra_missing + extra.get("unmetered", 0)
            if "terms" in extra:
                t.terms = list(extra["terms"])
                t.checked = True
            if self.queue_state:
                self.queue_state.progress(t, stage, self.meter.target)
            self.sync()
            return
        state, result = value
        self.waiting_for_network = False
        self.tick()
        self.timer.stop()
        self.busy = None
        if state == "ok":
            t.cost = result["price"]["total_cny"]
            t.usd = result["price"].get("total_usd", 0)
            t.unknown = result["price"].get("unmetered", 0)
            t.terms = result.get("terms", t.terms)
            t.checked = True
            t.stats = result
            if t.feed is not None:
                t.feed.result(result.get("disputes", []))
                if t.feed.project:
                    t.feed.project.commit(t.feed.clip_key,t.feed.plan,t.feed.snapshot())
            page = out / "打开字幕复听.html"
            title = models.plan_name(models.resolve(self.opts.routes))
            t.result = (
                page if page.is_file() else next(out.glob(title + "稿*.srt"), None)
            )
            t.state = f"已完成 · {result['cues']} 条"
            t.note = (
                "文稿已完成，点击「查看文稿」或「试听字幕」。"
                if t.kind == "口播转文字"
                else "字幕已完成。点击「预览视频」或双击文件名查看。"
            )
            if result.get("alerts"):
                t.note += f" 有 {len(result['alerts'])} 项提醒，详见明细。"
            if t.result and t.task.pending_edits and self.queue_state:
                from .chat_edits import Edits
                from .chat_review import ERRORS
                try:
                    count, left = Edits(self, t).apply_pending()
                    if count:
                        t.note += f" 已应用 {count} 处对话改稿。"
                    if left:
                        t.note += f" {left} 项未找到唯一匹配，请在模型对话里核对。"
                except ERRORS:
                    t.note += " 对话改稿未完成，请在模型对话里核对。"
                room = getattr(self, "model_room", None)
                if room and room.feed is t.feed:
                    room.edit_status()
                    room.edit_receipt(t.note)
            self.notify_pending = bool(
                t.result and not self.todo and self.batch_ok and not self.stop.is_set()
            )
            self.meter.hold(t.state, ready=True)
        else:
            self.batch_ok = False
            self.notify_pending = False
            stage = self.meter.index
            if state in ("paused", "stop", "changed", "local-pipe"):
                t.resume_point = (stage, self.meter.target)
                t.state = "可续跑"
                t.note = result + " 已保存进度，点「继续生成」可续跑。"
                self.meter.hold(t.state + "，已保留进度")
            elif (
                state == "error"
                and 0 <= stage < len(PHASES)
                and PHASES[stage][0] == "align"
            ):
                t.resume_point = (stage, self.meter.target)
                t.state = "对齐待重试"
                t.note = result + " 保持设置不变，点「继续生成」可复用听稿。"
                self.meter.hold("听写已保存，等待重新对齐", failed=True)
            else:
                t.state = "素材待定位" if state == "missing" else "失败"
                t.note = result
                t.resume_point = (stage, self.meter.target)
                self.meter.hold(t.state + "，已保留进度", failed=state == "error")
            if state in ("stop", "paused"):
                self.todo.clear()
        if self.queue_state:
            self.queue_state.finish(t, state)
        self.meter.detail = f"{elapsed_time(t.elapsed)}  ·  {t.cost_label()}"
        self.cards()
        self.sync()
        if self.quitting:
            self.close()
        elif self.todo and not self.stop.is_set():
            self.next_task()

    def cancel(self):
        self.stop.set()
        self.todo.clear()
        if self.queue_state:
            self.queue_state.paused = True
            self.queue_state.save()
        self.sync()
        self.set_note("停止发送新请求。已发出的请求仍可能计费，等待当前步骤返回。")

    def browse(self):
        t = self.current
        path = t.result.parent if t and t.result else self.job_folder()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
                raise OSError("目录打开失败")
        except OSError:
            QMessageBox.warning(self, "无法打开", "请在设置中确认输出目录。")

    def open_current(self):
        t = self.current
        target = t and t.result
        if target:
            try:
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve()))):
                    raise OSError("文件打开失败")
            except OSError:
                QMessageBox.warning(self, "无法打开", "找不到该文件或默认打开方式。")

    def timeline(self):
        t = self.current
        target = t and t.result
        if target and target.is_file():
            url = QUrl.fromLocalFile(str(target))
            url.setFragment("timing")
            if not QDesktopServices.openUrl(url):
                self.open_current()

    def details(self, heading, text):
        dlg = QDialog(self)
        dlg.setStyleSheet(STYLE)
        dlg.setWindowTitle(heading)
        dlg.resize(520, 365)
        layout = stack(dlg, (22, 20, 22, 20), 16)
        layout.addWidget(label(heading, "h2"))
        display = QPlainTextEdit()
        display.setReadOnly(True)
        display.setPlainText(text)
        layout.addWidget(display, 1)
        ok = button("关闭")
        ok.clicked.connect(dlg.accept)
        layout.addWidget(ok, 0, A.AlignRight)
        dlg.exec()

    def view_terms(self):
        if not self.current:
            return
        t = self.current
        prep = t.stats.get("preparation") or t.stats.get("auto", {})
        headings = prep.get("topics", [])
        lines = [
            "检索方向",
            "、".join(headings) or "未使用自动检索",
            "",
            "本片提示词",
            "、".join(t.terms) or "暂无",
        ]
        usage = t.stats.get("vocabulary_usage", {})
        if usage:
            lines += ["", "成稿中出现的关键词",
                      "、".join(usage.get("present", [])) or "暂无明确匹配"]
            if usage.get("unused"):
                lines += ["", "已取回但未写入的候选（不一定说过）",
                          "、".join(usage["unused"])]
        scan = t.stats.get("terminology_audit", {})
        words = list(dict.fromkeys(word for _, word in scan.get("suspects", [])))
        if words:
            lines += ["", "初听时核查的专名（不一定有误）", "、".join(words)]
        if scan.get("extra"):
            lines += ["", "核查后新增的候选词", "、".join(scan["extra"])]
        checks = t.stats.get("quality", {}).get("editor", {}).get("name_review")
        if checks:
            edits = checks["applied"]
            extra = checks.get("localized", {})
            for term in extra.get("aliases", ()):
                lines.append(f"专名核对   {term['original']} → {term['zh']}    {term['host']}")
            for item in (*extra.get("restored", ()), *extra.get("applied", ())):
                lines.append(f"语境复核   {item['old']} → {item['new']}")
            lines += ["", f"片内专名复核 · 发现 {checks['candidates']} 处，"
                      f"比对原声 {checks['checked']} 处，修改 {len(edits)} 处"]
            if checks.get("unavailable"):
                lines.append("本机读音比对不可用，已记录分歧并保留主审稿。")
            elif checks["tied"]:
                lines.append(f"有 {checks['tied']} 处无法单凭读音定字，已保留主审写法。")
            if checks.get("protected"):
                lines.append(f"有 {checks['protected']} 处近音或多音字分歧，沿用主审判断。")
            for change in edits[:8]:
                m, s = divmod(int(change["start"]), 60)
                lines.append(f"{m:02}:{s:02}   {change['old']} → {change['new']}")
            for pair in checks.get("unresolved", []):
                lines.append(f"仍有两种写法   {pair['raw']} / {pair['guess']}")
            if checks["candidates"]:
                lines.append("完整记录见进度目录中的片内专名复核.json。")
        enhanced = t.stats.get("quality", {}).get("extended_search", {})
        if enhanced:
            edits = enhanced.get("applied", [])
            lines += [
                "",
                f"增强检索 · 查证 {len(enhanced.get('checks', []))} 组，采用 {len(edits)} 处",
            ]
            lines.extend(f"{item['old']} → {item['new']}" for item in edits[:8])
            if len(edits) > 8:
                lines.append("完整结果见进度目录的增强核验记录。")
        sites = dict(prep.get("sources", {}))
        sites.update(scan.get("evidence", {}))
        if t.stats.get("game_library", {}).get("references", {}).get("cards"):
            sites["library"] = "prts.wiki"
        if sites:
            lines += ["", "资料来源", *dict.fromkeys(sites.values())]
        lines += ["", "词表只辅助辨音，字幕内容以录音为准。"]
        self.details("本片词表", "\n".join(lines))

    def summary(self):
        if not self.current or not self.current.stats:
            return
        s = self.current.stats
        p = s["price"]
        latest = s["current"]
        incurred = money(
            latest["current_cny"],
            latest.get("current_usd", 0),
            latest.get("unmetered", 0),
        )
        parts = [
            self.current.path.name,
            "",
            f"累计估算   {self.current.amounts()}   ·   {p['requests']} 次请求",
            f"本次估算   {incurred}   ·   累计联网检索 {p['web_requests']} 次",
            "根据内置费率和实际用量估算，未计入账户优惠和抵扣。",
            "",
        ]
        by_stage = p.get("by_stage", {})
        script=s.get("quality",{}).get("editor",{}).get("manuscript")
        if script:
            parts.append(f"参考全文稿 {script['characters']} 字 · 匹配 {script['matched']}/{script['total']} 段")
        if s.get("model_editor"):
            parts.append(
                f"文字主审 {s.get('editor_intervals',0)} 段 · 语音复听 {s.get('listening_checks',0)} 段"
            )
            parts.append(
                f"本次推理 {compact_count(latest.get('reasoning_tokens',0))} tokens · 本次检索 {latest.get('web_requests',0)} 次"
            )
            if s.get("frame_reference"):
                frames = s.get("final_audit", {}).get("frames", [])
                parts.append(f"画面参考 {len(frames)} 处 · 取得佐证 {sum(bool(f.get('observed')) for f in frames)} 处")
        extended = s.get("quality", {}).get("extended_search", {})
        if extended:
            parts.append(
                f"增强检索已计入合计 · 检索 {extended.get('searches', 0)} 次 · 采用 {len(extended.get('applied', []))} 处"
            )
        if (
            by_stage
            and not p.get("by_model_usd")
            and not p.get("unpriced_models")
            and "other" not in by_stage
        ):
            subtotals = [
                ("备词", ("prep-", "glossary")),
                ("初听与定时", ("seed", "omni", "clock")),
                ("全文核查", ("audit-",)),
                ("复听与裁决", ("judge-",)),
                ("终审与断句", ("final-", "layout")),
            ]
            parts.append(
                "   ".join(
                    f"{label} ¥{sum(amount for k, amount in by_stage.items() if k.startswith(prefix)):.2f}"
                    for label, prefix in subtotals
                )
            )
            from .. import dialogue, runs

            if (
                p.get("web_requests")
                and s.get("models", {}).get("web", {}).get("vendor") == "Qwen"
                and s.get("models", {}).get("web", {}).get("model")
                == dialogue.QWEN_MODEL
            ):
                fee = p["web_requests"] * runs.QWEN_SEARCH_CNY
                parts.append(f"其中联网搜索约 ¥{fee:.3f}，已包含在千问费用中。")
            parts.append("")
        review = s.get("final_audit") or {}
        if review.get("model"):
            parts.append(
                f"终审  {review['model']} · 已检查 {review.get('reviewed', 0)} 个发言区间"
            )
            if s.get("frame_reference"):
                frames = review.get("frames", [])
                checked = sum(
                    v.get("status") in ("confirmed", "corrected", "uncertain")
                    for v in frames
                )
                parts.append(f"画面参考  {checked} 处完成 / {len(frames)} 处请求")
        if s.get("models"):
            parts.extend(
                models.ROLES[k][0] + "    " + r["model"] for k, r in s["models"].items()
            )
            parts.append("")
        parts.extend(f"{m}    ¥ {v:.4f}" for m, v in p.get("by_model", {}).items())
        parts.extend(
            f"{m}    USD {v:.4f}" for m, v in p.get("by_model_usd", {}).items()
        )
        for model, count in p.get("unpriced_models", {}).items():
            parts.append(f"{model}    待核算（{count} 次，无对应费率）")
        missing = p.get("unmetered", 0) - sum(p.get("unpriced_models", {}).values())
        if missing > 0:
            parts += [
                "",
                f"有 {missing} 次请求没有计费回执，实际费用以平台账单为准。",
            ]
        if s.get("alerts"):
            parts += ["", "提醒", *s["alerts"]]
        self.details("用量与处理明细", "\n".join(parts))

    def closeEvent(self, ev):
        if self.busy and not self.quitting:
            if (
                QMessageBox.question(
                    self,
                    "停止并退出",
                    "将停止后续请求。已发出的调用可能仍计费，已保存的回执会保留。确定退出？",
                )
                != QMessageBox.StandardButton.Yes
            ):
                ev.ignore()
                return
            self.quitting = True
            self.cancel()
        if self.queue_state:
            self.queue_state.save()
        ev.accept()


def Studio(media, settings, dest, *, preferences=None):
    """Keep the old constructor on the same live workbench as the launcher."""
    from .workbench import Workbench

    return Workbench(media, settings, dest, preferences=preferences)


def should_show_guide(store, choice=None):
    """An explicit installer choice takes priority over the normal first-run default."""
    if choice == "0":
        store.setValue("setupGuideSeen", True)
        store.sync()
        return False
    return choice == "1" or not store.value("setupGuideSeen", False, type=bool)


def show(paths, settings, dest):
    from ..corners import install
    from .workbench import Workbench

    app = QApplication.instance() or QApplication([])
    install(app)
    app.setApplicationName("solosub")
    app.setStyle("Fusion")
    app.setFont(font(14))
    self_check = os.environ.get("SOLOSUB_STUDIO_SELF_CHECK") == "1"
    store = None if self_check else QSettings("SoloSub", "Studio")
    win = Workbench(paths, settings, dest, preferences=store)
    if hasattr(app,"pending_files"):
        app.workspace=win
        if app.pending_files:
            win.add(app.pending_files)
            app.pending_files.clear()
    if self_check:
        # Exercise the installed pythonw.exe and native Qt platform, including first paint.
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)

        def verify():
            from ..dialogue import save

            save(
                DEST.parent / "desktop-qa" / "verified-launch.json",
                {
                    "pid": os.getpid(),
                    "platform": app.platformName(),
                    "painted": not win.grab().isNull(),
                    "window": [win.width(), win.height()],
                    "files": len(win.tasks),
                    "ready": not win.missing,
                    "auto": win.opts.auto_terms,
                    "production": win.opts.production,
                    "final_audit": win.opts.final_audit,
                    "frame_reference": win.opts.frame_reference,
                    "semantic": win.opts.semantic,
                    "caption_position": [win.opts.caption_x, win.opts.caption_y],
                    "voice_reason": win.opts.audio_reason,
                    "layout": win.layout_choice.currentIndex(),
                    "player_created": win.preview_window is not None,
                    "preview_available": win.preview_btn.isVisible(),
                    "queue_ready": win.queue_choice.playable,
                },
            )
            win.close()

        QTimer.singleShot(550, verify)
    else:
        from ..panel_sync import follow_on_launch

        follow_on_launch(app, win)
        if should_show_guide(store, os.environ.pop("SOLOSUB_OPEN_GUIDE", None)):
            win.guide(first=True)
    win.show()
    app.exec()
