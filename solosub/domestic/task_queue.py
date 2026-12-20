"""Desktop lifecycle. Only an explicit generation action can leave this local queue."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QMessageBox

from .launch import suggested_output
from .task_store import (
    INDEPENDENT, LAYOUT, PHASES, Checkpoint, QueueChanged, Task, changed_fields, changes, decode_settings,
    encode_settings, fingerprint, recipe,
)

_LOCAL_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error)
_FIELDS = ("tracks", "info", "kind", "project", "prompt", "track", "title", "recording",
           "manuscript", "cost", "usd", "unknown", "elapsed")
_STATES = {"idle": "待处理", "running": "处理中", "waiting": "等待", "paused": "可续跑",
           "failed": "失败", "done": "已完成"}


def matches(clip):
    try:
        return clip.path.is_file() and fingerprint(clip.path) == clip.task.fingerprint
    except (OSError, ValueError):
        return False


def show_result(clip, folder, *, restored=False):
    """Only restore a completed export, never treat an intermediate SRT as final."""
    page = folder / "打开字幕复听.html"
    receipt = folder / "本片用量与验收.json"
    if page.resolve() != page or receipt.resolve() != receipt:
        return False
    try:
        if not restored and receipt.stat().st_mtime < clip.path.stat().st_mtime:
            return False
        st = json.loads(receipt.read_text("utf-8-sig"))
        if (st.get("video") not in (clip.path.name, Path(clip.task.source).name)
                or st.get("track") != clip.track + 1):
            return False
        if not page.is_file():
            name = st.get("subtitle_file")
            if (not isinstance(name, str) or Path(name).name != name or not name.endswith(".srt")
                    or not (folder / name).is_file() or (folder / name).resolve() != folder / name):
                return False
            page = folder / name
        price = st["price"]
        clip.cost = price["total_cny"]
        clip.usd = price.get("total_usd", 0)
        clip.unknown = price.get("unmetered", 0)
        clip.terms = st.get("approved_terms", [])
        clip.checked = True
        clip.stats = st
    except _LOCAL_ERRORS:
        return False
    clip.result = page
    clip.state = "字幕已完成"
    clip.note = "字幕已完成。点击「预览视频」或双击文件名查看。"
    clip.task.status, clip.task.percent, clip.task.folder = "done", 100, str(folder)
    return True


def _snapshot(clip):
    return dict(path=str(clip.path), task=asdict(clip.task),
                result=clip.result.name if clip.result else "",
                **{k: getattr(clip, k) for k in _FIELDS})


class TaskQueue:
    def __init__(self, window, db):
        self.w = window
        self.db = db
        self.restoring = False
        self.lock = None
        self.batch = []
        self.paused = False
        self.memory = {}
        self.terms = {}
        self.revisions = {}
        self.approved = set()
        self.last_progress = None
        self.problem = ""
        self.initial = (window.opts, window.dest, window.online.isChecked())
        self.previous = {}

    @property
    def scope(self):
        return self.w.project_group.uid if self.w.project_group else INDEPENDENT

    def _error(self, description=""):
        self.problem = description or "任务清单无法安全读写，原记录已保留。请检查用户目录权限和磁盘空间。"
        self.w.set_note(self.problem)

    def save(self):
        w = self.w
        if self.restoring:
            return True
        if self.problem:
            w.set_note(self.problem)
            return False
        if not self.db:
            return True
        own_lock = self.lock is None
        if own_lock and not self.acquire():
            self._error("另一个窗口正在处理这个项目。请在原窗口操作，避免覆盖进度。")
            return False
        try:
            self.db.save(self.scope, dict(
                name=w.project_group.name if w.project_group else "",
                selected=w.current.task.uid if w.current else "",
                dest=str(w.dest), web=w.online.isChecked(), settings=encode_settings(w.opts),
                clips=[_snapshot(t) for t in w.tasks], batch=self.batch, paused=self.paused,
                terms=self.terms,
            ))
        except QueueChanged:
            self._error("另一个窗口已更新本项目。为保护最新进度，请关闭此窗口并重新打开。")
            return False
        except _LOCAL_ERRORS:
            self._error()
            return False
        finally:
            if own_lock:
                self.release()
        return True

    def startup(self):
        if not self.db:
            return
        w = self.w
        bar = w.project_bar
        self.restoring = True
        try:
            for uid in self.db.projects():
                if uid not in bar.catalog:
                    name = self.db.read(uid)["name"]
                    bar.catalog[uid] = dict(name=name, media=[])
                    bar.pick.addItem(name, uid)
            active = self.db.active()
            index = bar.pick.findData(active)
            if index > 0:
                bar.pick.setCurrentIndex(index)
            else:
                self.load(None, [])
        except _LOCAL_ERRORS:
            self._error()
        finally:
            self.restoring = False
        w.sync()

    def restore_clip(self, data):
        from .studio import Clip

        task = Task(**data["task"])
        if not re.fullmatch("[0-9a-f]{32}", task.uid) or task.status not in _STATES:
            raise ValueError("任务清单无效")
        path = Path(data["path"])
        if not path.is_absolute() or not Path(task.source).is_absolute():
            raise ValueError("素材路径无效")
        clip = Clip(path=path, task=task, **{k: data[k] for k in _FIELDS})
        if not 0 <= clip.track < len(clip.tracks):
            raise ValueError("音轨无效")
        task.missing = not matches(clip)
        record = self.db.run(self.scope, task.uid)
        if task.status == "running":
            task.status = "paused"
            task.phase = record.get("phase", task.phase)
            if not self.problem:
                self.db.event(task.uid, task.phase, "local", "interrupted")
        folder = Path(task.folder)
        result = data.get("result")
        if task.status == "done" or (
                task.status == "paused" and record.get("completed")
                and record.get("out") == str(folder)):
            if not folder.is_absolute() or not show_result(clip, folder, restored=True):
                if (result and Path(result).name == result and result.endswith((".html", ".srt"))
                        and folder.is_absolute() and (folder / result).is_file()
                        and (folder / result).resolve() == folder / result
                        and not (folder / "本片用量与验收.json").exists()):
                    clip.result = folder / result
                    task.status = "done"
                else:
                    task.status = "paused"
                    task.problem = "成品文件已移动，可复用有效回执重新导出。"
        if task.status in ("paused", "failed"):
            i = PHASES.index(task.phase) if task.phase in PHASES else 0
            clip.resume_point = (i, min(99, max(task.percent, (0, 20, 60, 73, 96)[i])))
            clip.note = task.problem or "上次处理已中断，点击「继续生成」接回进度。"
            if self.pending_count(clip, record):
                clip.note += " 有请求未保存回执，再次请求可能计费。"
        clip.state = _STATES[task.status]
        if task.missing:
            clip.note = "找不到匹配的素材，请在「批量处理」中重新定位。"
        return clip

    def load(self, project, paths):
        w = self.w
        key = self.scope
        included = {clip.path: clip for clip in w.tasks} if w.project_bar.copy_queue else {}
        if not self.restoring:
            self.save()
            self.memory[key] = (w.tasks, w.current, w.opts, w.dest, w.online.isChecked(),
                                self.batch, self.paused, self.terms)
        prior = self.restoring
        self.restoring = True
        w.project_group = project
        if self.db and not self.lock:
            if not self.acquire():
                self._error("另一个窗口正在处理这个项目。请在原窗口操作，避免覆盖进度。")
            else:
                self.release()
        w.last_finished = None
        if w.model_room:
            w.model_room.hide()
        w.tasks, w.current = [], None
        self.batch, self.paused = [], False
        self.terms = {}
        w.loading = True
        try:
            w.project.clear()
            w.prompt.clear()
            w.title_input.clear()
            w.kind.setCurrentIndex(0)
            w.audio.clear()
            w.audio.hide()
            w.meter.reset()
            cached = self.memory.get(self.scope)
            data = self.db.read(self.scope) if self.db and not cached else None
            if cached:
                w.tasks, w.current, w.opts, w.dest, web, self.batch, self.paused, self.terms = cached
            elif data is not None:
                w.opts, lost = decode_settings(data["settings"], self.initial[0])
                w.dest, web = Path(data["dest"]), bool(data["web"])
                if not w.dest.is_absolute():
                    raise ValueError("输出位置无效")
                w.tasks = [self.restore_clip(row) for row in data["clips"]]
                w.current = next((t for t in w.tasks if t.task.uid == data["selected"]), None)
                self.batch = list(data["batch"])
                self.terms = dict(data.get("terms", {}))
                self.paused = any(t.task.unfinished for t in self.members())
                if lost:
                    for clip in w.tasks:
                        if not clip.result:
                            clip.task.mismatch = True
                            clip.note = "发音档案已移动或变化，生成前请重新选择。"
            else:
                if not prior:
                    w.opts = replace(w.opts, manuscript="")
                web = w.online.isChecked()
            w.online.setChecked(web)
            w.loading = False
            if not cached and not data and paths:
                # Old versions only saved named-project paths.
                w.add([path for path in paths if path.is_file()])
                for clip in w.tasks:
                    original = included.get(clip.path)
                    if original and clip.task.fingerprint == original.task.fingerprint:
                        for field in ("title", "track", "project", "prompt", "kind", "manuscript", "recording"):
                            setattr(clip, field, getattr(original, field))
            if w.tasks:
                w.choose(w.tasks.index(w.current) if w.current else 0)
            w.update_health()
        except _LOCAL_ERRORS:
            self._error()
        finally:
            w.loading = False
            self.restoring = prior
        w.cards()
        w.sync()
        if self.problem:
            w.set_note(self.problem)
        elif self.paused:
            w.set_note("已恢复上次队列。点击「继续批次」后才会发出请求。")
        elif not w.tasks:
            w.set_note("同一项目的同一模型沿用对话，每个视频分别保存字幕。" if project else "视频之间不共享对话。")
        if not prior:
            self.save()

    def members(self):
        ids = set(self.batch)
        return [t for t in self.w.tasks if t.task.uid in ids]

    def total(self):
        group = self.members() or self.w.tasks
        if not group:
            return 0
        return int(sum(100 if t.result else min(99, t.task.percent) for t in group) / len(group))

    def pause_next(self):
        if self.w.busy and self.w.todo:
            self.w.todo.clear()
            self.paused = True
            self.save()
            self.w.sync()
            self.w.set_note("当前素材会继续完成，后续任务已暂停。")

    def waiting(self):
        return [t for t in self.members() if t.task.unfinished and not t.result]

    def forget_removed(self):
        ids = {t.task.uid for t in self.w.tasks}
        self.batch = [i for i in self.batch if i in ids]
        if not self.waiting():
            self.paused = False
        if self.w.project_group:
            self.w.project_bar.save([t.path for t in self.w.tasks])
        self.save()

    def output(self, clip):
        return suggested_output(clip.task.source or clip.path, self.w.job_folder(), track=clip.track+1)

    def references(self, clip):
        if clip.task.frozen_terms is not None and not clip.result:
            return clip.task.frozen_terms
        names = list(self.terms.values()) if self.w.project_group else []
        names.extend(item["after"] for item in clip.task.pending_edits if len(item["after"]) <= 32)
        return list(dict.fromkeys(names))

    def pending_count(self, clip, previous):
        if not self.db or not previous:
            return 0
        return self.db.unsettled(clip.task.uid, Path(previous["work"]) if previous.get("work") else None)

    def confirm(self, clips):
        if self.problem:
            self.w.set_note(self.problem)
            return False
        if not self.db:
            return True
        warned, notes = set(), []
        self.previous = {}
        try:
            for t in clips:
                uid = t.task.uid
                old = self.db.run(self.scope, uid)
                self.previous[uid] = old
                reasons = []
                if t.task.mismatch:
                    reasons.append("上次进度与当前环境不匹配，需要重新检查备词、听写和复核。")
                if old:
                    reason = changes(old.get("recipe", {}), recipe(self.w.cfg(t)))
                    if reason and not t.task.mismatch:
                        reasons.append(reason)
                    if old.get("out") != str(self.output(t)):
                        reasons.append("输出位置有变化，原目录的回执可能无法复用。")
                    missing = self.pending_count(t, old)
                    if missing:
                        reasons.append(f"{missing} 项请求没有有效回执，重发可能重复计费。")
                if reasons:
                    notes.append(f"{t.path.name}  " + " ".join(reasons))
                    warned.add(uid)
        except _LOCAL_ERRORS:
            self._error()
            return False
        if notes:
            body = "\n\n".join(notes[:5])
            if len(notes) > 5:
                body += f"\n\n另有 {len(notes)-5} 条素材需要重新核对。"
            if QMessageBox.question(
                self.w, "确认继续生成", body + "\n\n仅复用校验通过的步骤。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return False
        self.approved = warned
        return True

    def acquire(self):
        if not self.db:
            return True
        if self.lock is not None:
            return False
        lock = QLockFile(str(self.db.folder / (self.scope + ".lock")))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            self.w.set_note("另一个窗口正在处理这个项目，请稍后继续。")
            return False
        self.lock = lock
        return True

    def release(self):
        if self.lock:
            self.lock.unlock()
            self.lock = None
        self.previous.clear()
        self.approved.clear()

    def begin(self, clips, continuing=False):
        if self.problem:
            self.w.set_note(self.problem)
            return False
        if not self.acquire():
            return False
        if not self.confirm(clips):
            self.release()
            return False
        if not continuing:
            self.batch = [t.task.uid for t in clips] if len(clips) > 1 else []
        self.paused = False
        for t in clips:
            if t.task.status not in ("paused", "failed"):
                t.task.status = "waiting"
                t.state = "等待"
        if not self.save():
            self.release()
            return False
        return True

    def prepare(self, t, out, cfg, feed):
        uid = t.task.uid
        previous = self.previous.get(uid, {})
        if not self.db:
            return None
        stamp = recipe(cfg)
        changed = changed_fields(previous.get("recipe", {}), stamp)
        resume = bool(
            previous.get("basis") and not previous.get("completed") and not t.task.mismatch
            and previous["out"] == str(out) and changed <= LAYOUT
        )
        cp = Checkpoint(self.db, self.scope, uid, previous if resume else {})
        cp.authorized = uid in self.approved
        cp.resuming = resume
        if resume and feed.project:
            feed.context = previous["context"]
        cp.remember(
            source=t.task.source, out=str(out), track=t.track, recipe=stamp,
            settings=encode_settings(cfg), context=feed.context, phase="prepare",
            completed=False, full=previous.get("full"), fingerprint=t.task.fingerprint,
        )
        return cp

    def progress(self, clip, stage, percent):
        clip.task.phase = stage
        clip.task.percent = percent
        token = (clip.task.uid, stage, int(percent // 5))
        if self.last_progress != token:
            self.last_progress = token
            self.save()

    def finish(self, t, state):
        task = t.task
        task.status = {"ok": "done", "stop": "paused", "paused": "paused",
                       "changed": "paused", "local-pipe": "paused"}.get(state, "failed")
        task.mismatch = state == "changed"
        task.missing = state == "missing"
        if state == "ok":
            task.percent = 100
            task.problem = ""
        else:
            task.problem = {
                "missing": "请重新定位原素材。",
                "changed": "原进度不能直接复用，请确认后再生成。",
                "local-pipe": "本地子进程管道已断开，可复用现有回执继续。",
                "paused": "网络请求中断，已完成的请求会先核对回执。",
                "stop": "已暂停，可继续生成。",
            }.get(state, "上次处理失败，请复核设置并重试。")
        last = not self.w.todo or self.w.stop.is_set() or self.w.quitting
        if last:
            self.paused = bool(self.waiting())
        self.save()
        if last:
            self.release()
