"""Project-local conversations. No audio, keys or unredacted platform state in the history."""

from __future__ import annotations

import json
import math
import os
import re
import threading
import uuid
from pathlib import Path

from . import dialogue
from .distribution import IS_MAC
from .live import clean


def preferences(raw=None):
    raw = raw if isinstance(raw, dict) else {}
    defaults = {
        "time": True,
        "tokens": True,
        "context": True,
        "compression": True,
        "compact": True,
        "stream": True,
    }
    out = {k: raw[k] if type(raw.get(k)) is bool else v for k, v in defaults.items()}
    for key, lo, hi, default in (
        ("refresh", 75, 2000, 125),
        ("limit", 4096, 2_000_000, 65536),
        ("threshold", 20, 95, 80),
        ("history", 256, 65536, 2048),
    ):
        v = raw.get(key)
        out[key] = v if type(v) is int and lo <= v <= hi else default
    return out


def tokens(text):
    """Approximate visible text only. Never estimate audio or hidden tokens."""
    if not text:
        return 0
    ascii_count = sum(len(s) for s in re.findall(r"[\x00-\x7f]+", text))
    return len(text) - ascii_count + math.ceil(ascii_count / 3.6)


def scope(route):
    # Vendor, model and account configuration are separate trust boundaries.
    return dialogue.signature([route.vendor, route.model, route.url])


def fit(history, current, cfg):
    """Keep newest turns within a local text budget. Never shorten the current job."""
    size = sum(tokens(q) + tokens(a) for q, a in history)
    ceiling = max(0, cfg["limit"] - tokens(current))
    if cfg["compact"]:
        ceiling = min(
            ceiling,
            cfg["history"],
            max(0, cfg["limit"] * cfg["threshold"] // 100 - tokens(current)),
        )
    if size <= ceiling:
        return list(history), (size, size)
    used, chosen = 0, []
    for q, a in reversed(history):
        count = tokens(q) + tokens(a)
        if used + count <= ceiling:
            chosen.append((q, a))
            used += count
            continue
        # Keep a labelled excerpt of the most recent oversized exchange.
        spare = ceiling - used
        if spare >= 96:
            fragment = (
                "〔前文摘录〕" + q[: spare // 3 - 10],
                a[: spare * 2 // 3 - 10] + "…",
            )
            chosen.append(fragment)
            used += sum(tokens(t) for t in fragment)
        break
    return list(reversed(chosen)), (size, used)


class Project:
    """One name can change without changing the ID, output roots or model threads."""

    def __init__(self, name, uid=None, folder=None):
        self.uid = uid or uuid.uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", self.uid):
            raise ValueError("项目编号无效")
        self.name = name
        self.folder = Path(folder) if folder else None
        self.threads = {}
        self.parents = {}
        self.lock = threading.RLock()
        self.notice = ""
        self._history_locked = False
        if self.folder and self.path.is_file():
            self.load()

    @property
    def path(self):
        return self.folder / (self.uid + ".bin")

    def load(self):
        try:
            from .domestic.keys import protect

            file = self.path
            if file.resolve() != file or file.stat().st_size > 16_000_000:
                raise ValueError("项目对话文件无效")
            data = json.loads(protect(file.read_bytes(), False))
            if (data["id"] != self.uid or not isinstance(data["threads"], dict)
                    or not isinstance(data["parents"], dict)):
                raise ValueError("项目对话不匹配")
            self.threads = data["threads"]
            self.parents = data["parents"]
            self.notice = ""
            self._history_locked = False
        except (ValueError, TypeError, KeyError, OSError):
            self._history_locked = True
            self.notice = ("旧对话已保留。在使用向导点「迁移旧会话」。" if IS_MAC else
                           "无法读取本机的旧对话，已保留原文件。")

    def retry_history(self):
        """Refresh an open project after an import without discarding work in memory."""
        with self.lock:
            if not self._history_locked or not self.folder or not self.path.is_file():
                return
            pending, parents = self.threads, self.parents
            self.load()
            if not self.notice:
                for name, turns in pending.items():
                    self.threads[name] = (self.threads.get(name, []) + turns)[-80:]
                self.parents.update(parents)

    def _save(self):
        if not self.folder or self.notice:
            return
        from .domestic.keys import protect

        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if self.folder.resolve() != self.folder:
                raise ValueError("项目目录无效")
            raw = json.dumps(
                dict(id=self.uid, threads=self.threads, parents=self.parents),
                ensure_ascii=False,
            ).encode("utf8")
            if IS_MAC:
                if self.path.is_symlink():
                    raise ValueError("项目目录无效")
                previous = None
                if self.path.exists():
                    if not self.path.is_file() or self.path.stat().st_size > 16_000_000:
                        raise ValueError("项目对话文件无效")
                    previous = self.path.read_bytes()
                data = protect(raw, True, previous=previous)
            else:
                data = protect(raw, True)
            part = self.path.with_suffix(".tmp-" + uuid.uuid4().hex)
            part.write_bytes(data)
            os.replace(part, self.path)
        except (ValueError, OSError):
            self.notice = "本次对话仅保留到关闭软件。"

    def add_chat(self, route, question, answer):
        key = scope(route)
        with self.lock:
            turns = self.threads.setdefault(key, [])
            turns.append(["chat", clean(question)[:4000], clean(answer)[:5000]])
            self.threads[key] = turns[-80:]
            self._save()

    def commit(self, clip_key, plan, turns):
        """Add one bounded, authentic exchange per model, never the audio call itself."""
        last = {}
        for t in turns:
            route = plan.get(t.role)
            if (
                t.chat
                or t.cached
                or t.partial
                or not t.answer
                or not route
                or t.role in ("clock", "align", "local")
                or route.model != t.model
            ):
                continue
            key = scope(route)
            # Prefer a substantive dictation or editorial pass over a tiny review.
            if key in last and t.stage.startswith("judge-") and t.role != "text":
                continue
            last[key] = t
        with self.lock:
            for key, t in last.items():
                seq = [x for x in self.threads.get(key, []) if x[0] != clip_key]
                message = clean(t.prompt)[:280] or "上条素材的文字记录"
                answer = clean(t.answer)[:480]
                seq.append(
                    [
                        clip_key,
                        "上一条素材的任务摘录，仅作项目背景。\n" + message,
                        answer,
                    ]
                )
                self.threads[key] = seq[-80:]
            if last:
                self._save()

    def snapshot(self, clip_key, plan):
        with self.lock:
            out = {}
            for role, route in plan.items():
                if route.vendor in ("Local", "Neon") or role == "clock":
                    continue
                key = scope(route)
                out[key] = [
                    (q, a)
                    for ident, q, a in self.threads.get(key, [])
                    if ident != clip_key
                ]
            return out

    def chat_log(self, route):
        with self.lock:
            return [
                [q, a]
                for kind, q, a in self.threads.get(scope(route), [])
                if kind == "chat"
            ]

    def parent(self, route):
        with self.lock:
            return self.parents.get(scope(route))

    def set_parent(self, route, value):
        # Contains only the response id of the last prefix, never a media turn.
        with self.lock:
            if value:
                self.parents[scope(route)] = value
            else:
                self.parents.pop(scope(route), None)
            self._save()


def enrich(project, snapshot, role, route, body, cfg):
    """Carry a verified project history to the next clip, isolated by route."""
    from .live import prompt_text

    if (
        not project
        or role in ("local", "clock", "align")
        or route.vendor in ("Local", "Neon")
    ):
        return body, (0, 0)
    history = snapshot.get(scope(route), ())
    if not history or body.get("previous_response_id"):
        return body, (0, 0)
    selected, size = fit(history, prompt_text(body), cfg)
    if not selected:
        return body, size
    key = "messages" if route.chat else "input"
    messages = body.get(key)
    if not isinstance(messages, list):
        return body, (0, 0)
    context = []
    for q, a in selected:
        context.extend(
            [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        )
    note = "以下是同项目的新任务。历史仅作背景，不要复述。当前素材的原声、提示和输出格式优先。"
    idx = 0
    while idx < len(messages) and messages[idx].get("role") in ("system", "developer"):
        idx += 1
    if not route.chat:
        # Responses audio routes require a single contiguous user content array.
        from .dialogue import text

        history_text = "\n".join(f"{m['role']}  {m['content']}" for m in context)
        msg = messages[idx] if idx < len(messages) else {}
        if isinstance(msg.get("content"), list):
            head = {
                **msg,
                "content": [text(history_text + "\n" + note), *msg["content"]],
            }
            return {**body, key: [*messages[:idx], head, *messages[idx + 1 :]]}, size
    context.append({"role": "user", "content": note})
    return {**body, key: [*messages[:idx], *context, *messages[idx:]]}, size
