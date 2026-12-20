"""UI controller: preserve one queue, progress object and edit state across all views."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QSizePolicy

from .studio import StudioController
from .studio_widgets import button, Combo
from .hoist import logo
from .task_queue import TaskQueue, show_result
from .task_store import Workspace
from .media_control import Recorder, edit_script
from .preview import ClipPicker, delivered_subtitle, open_web_preview, review_label, show_doubts

SURFACES = ("Opus 工作台", "简洁导入", "分步引导", "剪辑口播")
LAYOUT_KEY = "workspaceLayoutV2"
SLOTS = (
    "brand",
    "layout_choice",
    "sound_btn",
    "guide_btn",
    "settings_btn",
    "health",
    "add_btn",
    "record_btn",
    "manuscript_btn",
    "model_btn",
    "project_bar",
    "align_btn",
    "export_btn",
    "remove_btn",
    "folder_btn",
    "queue_choice",
    "preview_btn",
    "title_input",
    "kind",
    "project",
    "prompt",
    "prompt_count",
    "audio",
    "listen_btn",
    "online",
    "terms_btn",
    "meter",
    "status",
    "price",
    "start_btn",
    "stop_btn",
    "open_btn",
    "time_btn",
    "report_btn",
)


class Workbench(StudioController):
    retimed = Signal(object, object)

    def __init__(self, media, settings, dest, *, preferences=None, workspace=None):
        self.batch_window = None
        super().__init__([], settings, dest, preferences=preferences)
        try:
            db = workspace or Workspace.for_window(preferences)
        except (OSError, ValueError, sqlite3.Error):
            self.queue_state = TaskQueue(self, None)
            self.queue_state._error()
        else:
            self.queue_state = TaskQueue(self, db)
            self.queue_state.startup()
        self.project_bar.renamed.connect(self.queue_state.save)
        if media:
            self.add(media)
        self.sync()

    def _layout(self):
        self._create_controls()
        self.host = QVBoxLayout(self)
        self.host.setSpacing(0)
        self.host.setContentsMargins(0, 0, 0, 0)
        self.parking = QWidget(self)
        self.parking.hide()
        self.brand = QLabel()
        self.brand.setPixmap(logo(36))
        self.brand.setFixedSize(36, 36)
        self.layout_choice = Combo()
        self.layout_choice.setFixedSize(132, 35)
        self.layout_choice.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.layout_choice.addItems(SURFACES)
        self.layout_choice.setAccessibleName("切换工作台布局")
        self.layout_choice.setToolTip("切换布局，保留当前文件、输入与进度")
        self.queue_choice = ClipPicker()
        self.queue_choice.setMinimumWidth(110)
        self.queue_choice.setFixedHeight(35)
        self.queue_choice.setAccessibleName("当前素材")
        self.queue_choice.setPlaceholderText("点击添加或拖入文件")
        self.queue_choice.requested.connect(self.pick_or_preview)
        self.queue_choice.currentIndexChanged.connect(self.switch_clip)
        self.listen_btn = button("试听", tip="试听或切换用于生成字幕的音轨")
        self.listen_btn.clicked.connect(self.listen_track)
        self.record_btn = button(" 口播录音", "mic")
        self.guide_btn = button("使用向导", tip="随时按 F1，设置模型和密钥")
        self.guide_btn.clicked.connect(lambda: self.guide())
        self.record_btn.clicked.connect(self.record)
        from .project_bar import ProjectBar
        self.project_group = None
        self.project_bar = ProjectBar(self.store, lambda: [t.path for t in self.tasks])
        self.project_bar.switched.connect(self.switch_project)
        self.project_bar.batch.clicked.connect(self.show_batch)
        self.model_room = None
        self.model_btn = button("模型动态", tip="查看每个模型的实时输出、争议和对话")
        self.model_btn.clicked.connect(lambda: self.open_models())
        self.meter.model_clicked.connect(self.open_models)
        self.manuscript_btn = button("导入全文稿", tip="粘贴或导入本片的参考稿，口播优先")
        self.manuscript_btn.clicked.connect(self.edit_manuscript)
        self.align_btn = button("仅对轴", tip="用原声给 SRT 或 TXT 重新打时间码，保留原文，免 API")
        self.align_btn.clicked.connect(lambda: self.align_only())
        self.export_btn = button("导出字幕", tip="导出到剪辑软件，也可以直接转换本机 SRT")
        self.export_btn.clicked.connect(self.export_subtitles)
        self.preview_window = None
        self.last_finished = None
        self.preview_btn = button("预览视频", "file", tip="在网页中查看字幕效果")
        self.preview_btn.clicked.connect(self.show_preview)
        self.originals = {}
        self.brand_image = self.brand.pixmap()
        for key in SLOTS:
            w = getattr(self, key)
            self.originals[key] = (
                w.minimumSize(),
                w.maximumSize(),
                w.sizePolicy(),
                w.styleSheet(),
                w.objectName(),
                w.font(),
                w.text() if hasattr(w, "setIcon") else None,
                w.icon() if hasattr(w, "setIcon") else None,
                w.iconSize() if hasattr(w, "setIconSize") else None,
                w.placeholderText() if hasattr(w, "setPlaceholderText") else None,
            )
        self.front = None
        self.switching = False
        variant = self.store.value(LAYOUT_KEY, 0, type=int) if self.store else 0
        self.layout_choice.setCurrentIndex(
            variant if 0 <= variant < len(SURFACES) else 0
        )
        self.layout_choice.currentIndexChanged.connect(self.switch_view)
        self.switch_view(self.layout_choice.currentIndex(), persist=False)

    def switch_view(self, variant, persist=True):
        from . import neon_layout, opus_layout

        if self.switching or variant not in range(len(SURFACES)):
            return
        self.switching = True
        old = self.front
        try:
            if old:
                self.host.removeWidget(old)
                old.hide()
            for key in SLOTS:
                w = getattr(self, key)
                low, high, policy, style, name, face, txt, image, size, placeholder = (
                    self.originals[key]
                )
                w.setParent(self.parking)
                w.setMinimumSize(low)
                w.setMaximumSize(high)
                w.setSizePolicy(policy)
                w.setObjectName(name)
                w.setProperty("role", None)
                w.setStyleSheet(style)
                w.setFont(face)
                if txt is not None:
                    w.setText(txt)
                if image is not None:
                    w.setIcon(image)
                if size is not None:
                    w.setIconSize(size)
                if placeholder is not None:
                    w.setPlaceholderText(placeholder)
            self.brand.setPixmap(self.brand_image)
            self.meter.custom_paint = (
                getattr(opus_layout, "paint_meter", None) if variant == 0 else None
            )
            # Release the compact form's fixed constraints before the new layout sets its own.
            if variant == 0:
                self.prompt.setMaximumHeight(16777215)
                self.prompt.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
                )
                self.audio.setStyleSheet("")
                self.audio.setMaximumHeight(16777215)
                self.audio.setMinimumHeight(34)
            self.front = (
                opus_layout.build(self, 0)
                if variant == 0
                else neon_layout.build(self, variant - 1)
            )
            self.queue_choice.base_sheet = self.queue_choice.styleSheet()
            self.setMinimumSize(850, 510)
            if not self.isVisible():
                preferred = (
                    getattr(opus_layout, "DEFAULT_SIZE", (1000, 650))
                    if variant == 0
                    else (982, 554)
                )
                area = self.screen().availableGeometry()
                self.resize(
                    min(preferred[0], max(900, area.width() - 40)),
                    min(preferred[1], max(610, area.height() - 64)),
                )
            if not isinstance(self.front, QWidget):
                raise ValueError("前端布局不完整。")
            self.host.addWidget(self.front)
            for key in SLOTS:
                w = getattr(self, key)
                if w.parentWidget() is not self.parking:
                    w.show()
            self.front.show()
            self.audio.setVisible(bool(self.current and len(self.current.tracks) > 1))
            self.toggle_sound(self.sound_btn.isChecked(), save=False)
            if old:
                old.deleteLater()
            if self.store and persist:
                self.store.setValue(LAYOUT_KEY, variant)
                self.store.sync()
        finally:
            self.switching = False
        self.cards()
        self.sync()

    def switch_project(self, project, paths):
        if not self.busy and self.queue_state:
            self.queue_state.load(project, paths)

    def show_batch(self):
        from .batch_window import BatchDialog
        if not self.batch_window:
            self.batch_window = BatchDialog(self)
        self.batch_window.refresh()
        self.batch_window.show()
        self.batch_window.raise_()
        self.batch_window.activateWindow()

    def remove(self):
        if not self.busy and self.current:
            super().remove()
            self.queue_state.forget_removed()

    def open_models(self, model=None):
        from ..live import Feed
        from . import models, disputes
        from .chat_edits import Edits
        from .model_room import ModelRoom
        clip = self.current
        plan = models.resolve(self.opts.routes)
        if clip and clip.feed is None:
            prior = clip.stats.get("models") if clip.result else None
            if prior:
                try:
                    recorded = models.resolve(prior)
                except (TypeError, KeyError, ValueError):
                    recorded = {}
                # Project files are evidence, not authorization to use a new endpoint.
                if recorded and all(r.vendor not in models.CUSTOM or r==plan[k]
                                    for k,r in recorded.items()):
                    plan = recorded
            clip.feed = Feed(plan, self.opts.monitor, self.project_group)
            if clip.result:
                disputes.restore_calls(clip,clip.feed)
                clip.feed.result(disputes.restored(clip))
        feed = clip.feed if clip else Feed(plan,self.opts.monitor,self.project_group)
        feed.settings.update(self.opts.monitor)
        room = self.model_room
        if not room or room.feed is not feed:
            if room:
                room.hide()
                if not room.waiting:
                    room.deleteLater()
            def playback(issue):
                if clip and clip.result and clip.path.is_file():
                    open_web_preview(clip, issue)
            title = (clip.title or clip.path.stem) if clip else "选择素材后生成字幕"
            room = self.model_room = ModelRoom(
                self,feed,feed.plan or plan,title,store=self.store,
                playback=playback if clip else None,
                project=self.project_group.name if self.project_group else "",
                editor=Edits(self, clip) if clip else None,
            )
        room.tick()
        if model:
            key = model if model in room.tiles else next((key for key in room.tiles if key[1] == model),None)
            if key:room.select_model(key)
        elif feed.completed and feed.debates:
            room.show_page(2)
        else:
            room.show_page(0)
        room.show()
        room.raise_()
        room.activateWindow()

    def launch(self,t):
        showing = self.model_room and self.model_room.isVisible() and not self.model_room.waiting
        super().launch(t)
        if showing:
            self.open_models()

    def switch_clip(self, n):
        if not self.busy and 0 <= n < len(self.tasks):
            self.choose(n)
            if self.queue_state:
                self.queue_state.save()

    def cards(self):
        if not hasattr(self, "queue_choice"):
            return
        q = self.queue_choice
        q.blockSignals(True)
        q.clear()
        for i, t in enumerate(self.tasks):
            q.append_clip(
                f"{t.path.name}    ·    {t.state}    {i + 1}/{len(self.tasks)}",
                self.can_preview(t),
            )
            q.setItemData(i, t.info + "    " + str(t.path), Qt.ItemDataRole.ToolTipRole)
        q.setCurrentIndex(
            self.tasks.index(self.current) if self.current in self.tasks else -1
        )
        q.setToolTip(
            self.current.info + "    " + str(self.current.path)
            if self.current
            else "选择本地视频或音频"
        )
        q.blockSignals(False)

    def sync(self):
        super().sync()
        if not hasattr(self, "preview_btn") or self.switching:
            return
        t = self.current
        self.queue_choice.setEnabled(not self.busy)
        ready = self.can_preview(t)
        if ready and not self.busy:
            self.terms_btn.setVisible(True)
            self.terms_btn.setText(review_label(t))
            self.terms_btn.setToolTip("查看疑难词、本机改词和本片词表，点击词条复听原声")
        else:
            self.terms_btn.setText("查看词表")
            self.terms_btn.setToolTip("查看本片词表")
        self.queue_choice.show_state(ready)
        self.queue_choice.setToolTip(
            (
                "字幕已完成，双击预览。点击箭头切换素材。\n"
                if ready
                else "还没有可预览的成品字幕。\n"
            )
            + t.info
            + "    "
            + str(t.path)
            if t
            else "点击添加本地视频或音频，也可以拖入文件。"
        )
        target = self.preview_clip()
        self.preview_btn.setVisible(target is not None)
        if target:
            self.preview_btn.setText(
                " 预览上一条"
                if target is not t
                else (" 试听字幕" if target.kind == "口播转文字" else " 预览视频")
            )
            self.preview_btn.setToolTip("打开字幕复听网页 · " + target.path.name)
        self.record_btn.setEnabled(not self.busy)
        self.align_btn.setEnabled(not self.busy)
        self.manuscript_btn.setEnabled(not self.busy)
        bar = self.project_bar
        bar.pick.setEnabled(not self.busy)
        bar.create.setEnabled(not self.busy)
        bar.edit.setEnabled(bool(self.project_group and not self.busy))
        queue = self.queue_state
        bar.batch.setText("批量处理" + (f" · {queue.total()}%" if self.busy and queue and queue.batch else ""))
        if self.batch_window and self.batch_window.isVisible():
            self.batch_window.refresh()
        self.model_btn.setEnabled(True)
        self.model_btn.setText("模型动态" if not t or not t.result else "动态与争议")
        self.meter.feed = t.feed if t else None
        draft = t.manuscript if t else self.opts.manuscript
        self.manuscript_btn.setText(f"全文稿 · {len(draft):,} 字" if draft else "导入全文稿")
        self.manuscript_btn.setToolTip(
            f"已关联 {len(t.manuscript):,} 字，点击修改或清空"
            if t and t.manuscript
            else "粘贴或导入 TXT、MD、DOCX。未选视频时关联下一条素材。"
        )
        self.export_btn.setEnabled(not self.busy)
        multiple=bool(t and len(t.tracks)>1)
        self.audio.setVisible(multiple)
        self.listen_btn.setVisible(multiple)
        self.listen_btn.setEnabled(not self.busy)
        if t and not self.busy:
            if t.kind == "口播转文字":
                self.start_btn.setText(" 重新转文字" if t.result else " 转成文字")
                if t.result and (t.result.parent / "口播文稿.txt").is_file():
                    self.open_btn.setText(" 查看文稿")
            elif t.recording:
                self.start_btn.setText(" 生成字幕")
            else:
                count = sum(
                    1
                    for clip in self.tasks
                    if not clip.result
                    and not clip.recording
                    and clip.kind != "口播转文字"
                )
                self.start_btn.setText(
                    " 重新生成"
                    if t.result and not count
                    else " 生成字幕" + (f" · {count}" if count > 1 else "")
                )
        if t and not self.busy and t.resume_point is not None:
            self.start_btn.setText(" 继续生成")
            self.start_btn.setToolTip(
                "复用本片已保存的结果，只提交缺少回执的步骤。未确认的请求可能计费。"
            )
        else:
            self.start_btn.setToolTip("点击后才发起查词和识别请求")
        if queue and not self.busy:
            if queue.paused and queue.waiting():
                self.start_btn.setText(f" 继续批次 · {len(queue.waiting())}")
            elif t and t.task.missing:
                self.start_btn.setText(" 重新定位")
            if queue.problem:
                self.set_note(queue.problem)
        if not self.tasks:
            self.cards()
            self.last_finished = None
        elif (
            self.queue_choice.currentIndex() >= 0
            and bool(self.queue_choice.currentData()) != ready
        ):
            self.cards()

    def cfg(self, t):
        cfg = super().cfg(t)
        if self.queue_state:
            hints = self.queue_state.references(t)
            if hints:
                cfg = replace(cfg, terms=tuple(dict.fromkeys([*hints, *cfg.terms])))
        if t.kind == "口播转文字" and not t.project:
            cfg = replace(cfg, web=False, title="", use_title=True)
        return cfg

    def edit_manuscript(self):
        from .handoff import ManuscriptDialog

        clip = self.current
        if self.busy:
            return
        if clip is None:
            from types import SimpleNamespace
            pending = SimpleNamespace(path=Path("下一条导入的素材"), manuscript=self.opts.manuscript)
            dialog = ManuscriptDialog(self, pending)
            if dialog.exec():
                self.opts=replace(self.opts,manuscript=dialog.value)
                self.queue_state.save()
                self.set_note("下一条素材会使用这份参考稿。" if dialog.value else "已移除参考稿。")
                self.sync()
            dialog.deleteLater()
            return
        dialog = ManuscriptDialog(self, clip)
        if dialog.exec() and clip is self.current and dialog.value != clip.manuscript:
            clip.manuscript = dialog.value
            self.invalidate(clip)
            clip.note = (
                "已添加本片全文稿，生成时只向文字主审提供匹配片段。"
                if clip.manuscript
                else "已移除本片全文稿。"
            )
            self.meter.reset("准备就绪")
            self.queue_state.save()
            self.cards()
            self.sync()
        dialog.deleteLater()

    def listen_track(self):
        from .preview import ListenTrack
        clip=self.current
        if self.busy or not clip:return
        dialog=ListenTrack(self,clip)
        if dialog.exec() and clip is self.current:
            self.audio.setCurrentIndex(dialog.selector.currentIndex())
        dialog.deleteLater()

    def align_only(self, media=None, script=None):
        from .retime_dialog import RetimeDialog

        if self.busy or self.quitting:
            return
        clip = self.current
        if clip and (not media or media == clip.path):
            media, track = clip.path, clip.track
            script = script or delivered_subtitle(clip)
        else:
            track = 0
        dialog = RetimeDialog(self, media=media, track=track, script=script)
        dialog.aligned.connect(self.retimed)

        def completed(_media, info):
            self.set_note(f"本地对轴完成 · {info['count']} 条 · {info['path']}")
            self.notify_pending = True
            self.completed_sound()

        dialog.aligned.connect(completed)
        dialog.exec()
        dialog.deleteLater()

    def dropEvent(self, event):
        from .retime_dialog import DRAFT_TYPES

        files = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        scripts = [p for p in files if p.suffix.lower() in DRAFT_TYPES]
        if not scripts:
            return super().dropEvent(event)
        if self.busy:
            return
        if len(scripts) != 1 or len(files) > 2:
            self.set_note("仅对轴每次需要一个素材和一份 SRT 或 TXT。")
            return
        media = next((p for p in files if p != scripts[0]), None)
        event.acceptProposedAction()
        self.align_only(media, scripts[0])

    def export_subtitles(self):
        from .handoff import ExportDialog

        if self.busy:
            return
        clip = self.current
        source = delivered_subtitle(clip) if self.can_preview(clip) else None
        pos = clip.stats.get("caption_position", (50, 4)) if source else (50, 4)
        dialog = ExportDialog(self, source, clip.path.stem[:65] if source else "", pos,
                              gap_ms=self.opts.gap_ms,
                              page=clip.result if source and clip.result.suffix.lower()==".html" else None)
        dialog.exec()
        dialog.deleteLater()

    @staticmethod
    def can_preview(t):
        return bool(
            t
            and not t.task.missing
            and t.path.is_file()
            and t.result
            and t.result.is_file()
            and delivered_subtitle(t)
        )

    def preview_clip(self):
        t = self.last_finished if self.busy else self.current
        if t in self.tasks and self.can_preview(t):
            return t
        return None

    def view_terms(self):
        t = self.current
        if not self.busy and self.can_preview(t):

            def play(item):
                if self.current is not t:
                    return
                self.show_preview(item)

            show_doubts(self.terms_btn, t, play, super().view_terms)
        else:
            super().view_terms()

    def pick_or_preview(self):
        if not self.tasks:
            self.pick()
        elif self.can_preview(self.current):
            self.show_preview()
        else:
            self.set_note("这条素材还没有成品字幕。点击「生成字幕」后可预览。")

    def show_preview(self, item=None):
        clip = self.preview_clip()
        if not clip:
            return
        try:
            open_web_preview(clip, item)
        except (ValueError, OSError) as exc:
            self.set_note(str(exc) if isinstance(exc, ValueError) else "请检查原片与字幕文件的位置。")

    def add(self, files):
        prev = len(self.tasks)
        super().add(files)
        for t in self.tasks[prev:]:
            if not t.manuscript:
                show_result(t, self.queue_state.output(t))
        if len(self.tasks) > prev and not self.queue_state.restoring:
            self.queue_state.save()
            if self.project_group:
                self.project_bar.save([t.path for t in self.tasks])
        if self.current and self.current.result:
            self.choose(self.tasks.index(self.current))
        self.cards()

    def start(self):
        if self.busy or not self.current:
            return
        if self.current.task.missing and not (self.queue_state.paused and self.queue_state.waiting()):
            self.show_batch()
            self.batch_window.relocate(self.current)
            return
        self.last_finished = None
        super().start()

    def event_received(self, item):
        token, action, result = item
        if (
            token == self.token
            and self.busy
            and action == "result"
            and result[0] == "ok"
        ):
            self.last_finished = self.busy[0]
        super().event_received(item)

    def record(self):
        if self.busy:
            return
        dialog = Recorder(self, self.dest / "口播录音")
        dialog.exec()
        if not dialog.path:
            return
        self.add([dialog.path])
        if not self.current or self.current.path != dialog.path.resolve():
            return
        t = self.current
        t.recording = True
        self.kind.setCurrentText("口播转文字")
        self.title_input.clear()
        self.queue_state.save()
        t.note = "已保存原声，可先试听。点击「转成文字」会把这段录音发给所选听写模型。"
        self.sync()
        if dialog.transcribe:
            self.start()

    def open_current(self):
        t = self.current
        if t and t.kind == "口播转文字" and t.result:
            txt = t.result.parent / "口播文稿.txt"
            if txt.is_file():
                edit_script(self, txt)
                return
        super().open_current()

    def closeEvent(self, ev):
        guide = getattr(self, "onboarding", None)
        if guide and guide.busy == "models":
            guide.message("请先暂停模型下载。", True)
            ev.ignore()
            return
        if guide and guide.busy == "test":
            guide.stop_tests()
        super().closeEvent(ev)
