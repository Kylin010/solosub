"""Crash-safe desktop queues and per-request checkpoints, outside the installation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
import zlib
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, fields
from pathlib import Path

from .. import dialogue, speaker
from ..distribution import USER
from . import keys, models
from .intake import DEFAULT_LOCAL, Settings

INDEPENDENT = "independent"
PHASES = ("prepare", "hear", "align", "check", "export")
REVIEW = {"speech", "text_reason", "review_reason", "selective_review", "model_editor",
          "name_review", "semantic", "final_audit", "frame_reference", "frame_mask_bottom",
          "manuscript", "neon_audit", "extended_search", "local", "denoise_model"}
LAYOUT = {"caption_x", "caption_y", "caption_lengths", "single_line", "double_stops", "gap_ms"}


@dataclass
class Task:
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    source: str = ""
    fingerprint: dict = field(default_factory=dict)
    folder: str = ""
    phase: str = "prepare"
    percent: float = 0
    status: str = "idle"
    problem: str = ""
    mismatch: bool = False
    missing: bool = False
    pending_edits: list = field(default_factory=list, repr=False)
    frozen_terms: list | None = field(default=None, repr=False)

    @property
    def unfinished(self):
        return self.status in ("running", "paused", "waiting")


class MediaChanged(Exception):
    pass


class QueueChanged(ValueError):
    """A different workbench has published a newer copy of this project."""


def fingerprint(path, *, full=False, stopped=lambda: False):
    """A quick import stamp; before paid work or rebinding a known file, hash all bytes."""
    from concurrent.futures import CancelledError

    stamp = path.stat()
    h = hashlib.sha256()
    block = 128 * 1024
    whole = full or stamp.st_size <= 4 * block
    with path.open("rb") as stream:
        if whole:
            while data := stream.read(2 ** 20):
                if stopped():
                    raise CancelledError()
                h.update(data)
        else:
            for start in (0, (stamp.st_size - block) // 2, stamp.st_size - block):
                stream.seek(start)
                h.update(stream.read(block))
    after = path.stat()
    if (stamp.st_size, stamp.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("校验时素材有变化，请稍后重试。")
    return {"bytes": stamp.st_size, "digest": h.hexdigest(), "full": whole}


def encode_settings(opts):
    """Keep options, never a Credentials instance, API response or copy of a recording."""
    data = {f.name: getattr(opts, f.name) for f in fields(Settings)
            if f.name not in ("routes", "local", "profile", "denoise_model")}
    data["routes"] = models.export(opts.routes)
    data["local"] = ("default" if opts.local == DEFAULT_LOCAL else str(opts.local)) if opts.local else None
    data["denoise_model"] = str(opts.denoise_model) if opts.denoise_model else None
    profile = opts.profile
    data["profile"] = None
    if profile:
        data["profile"] = dict(
            path=str(profile.source) if profile.source else "",
            stamp=profile.stamp, audio=any(audio for _, audio in profile.examples),
            name=profile.name, terms=profile.terms, notes=profile.notes, rate=profile.rate,
            text=[text for text, _ in profile.examples],
        )
    return data


def decode_settings(data, fallback):
    """A changed or missing external voice profile must be explicitly reselected."""
    attrs = {f.name: data[f.name] for f in fields(Settings) if f.name in data}
    for key in ("terms", "strong", "examples", "domains"):
        attrs[key] = tuple(attrs.get(key, ()))
    attrs["routes"] = models.resolve(attrs.get("routes"))
    for key in ("local", "denoise_model"):
        path = attrs.get(key)
        attrs[key] = DEFAULT_LOCAL if key == "local" and path == "default" else Path(path) if path else None
    profile = attrs.pop("profile", None)
    lost = False
    if profile:
        try:
            if profile["audio"]:
                obj = speaker.load(Path(profile["path"]))
            else:
                obj = speaker.Profile(profile["name"], tuple(profile["terms"]), profile["notes"],
                                      profile["rate"], tuple((s, None) for s in profile["text"]),
                                      source=Path(profile["path"]) if profile["path"] else None)
            if obj.stamp != profile["stamp"]:
                raise ValueError()
            attrs["profile"] = obj
        except (ValueError, OSError, KeyError, TypeError):
            lost = True
    # A cached replay must not become a live job if it was opened from the CLI.
    attrs["cached_only"] = fallback.cached_only or attrs.get("cached_only", False)
    return Settings(**attrs), lost


def recipe(opts):
    """Bounded, content-free markers for the pre-run change notice."""
    fields = encode_settings(opts)
    for name in ("threads", "monitor", "cached_only"):
        fields.pop(name, None)
    if fields["profile"]:
        fields["profile"] = fields["profile"]["stamp"]
    return {key: dialogue.signature(value) for key, value in fields.items()}


def changed_fields(before, after):
    return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def changes(before, after):
    different = changed_fields(before, after)
    if not before or not different:
        return ""
    if different <= LAYOUT:
        return "排版或时间显示设置有变化，将重新排版和导出。"
    if different <= LAYOUT | REVIEW:
        return "复核或参考稿设置有变化，将重新检查受影响的对齐和复核步骤。"
    if "track" in different:
        return "切换了音轨，将使用该音轨专属的进度和输出。"
    return "提示词、模型或生成设置有变化，备词、听写或复核可能需要重新请求。"


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")


def _seal(obj):
    return keys.protect(_encode(obj), True)


def _open(value):
    obj = json.loads(keys.protect(value, False))
    if not isinstance(obj, dict):
        raise ValueError("任务清单格式异常。")
    return obj


class Workspace:
    """The queue snapshot is private. Recovery markers contain only IDs and fixed codes."""

    def __init__(self, folder):
        self.folder = Path(folder).absolute()
        self.file = self.folder / "tasks.sqlite3"
        self.versions = {}
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.folder.resolve() != self.folder or self.file.resolve() != self.file:
            raise ValueError("任务目录不允许重定向。")
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS queues(scope TEXT PRIMARY KEY, payload BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS active(slot INTEGER PRIMARY KEY, scope TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, scope TEXT NOT NULL, payload BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS pending(id TEXT, work TEXT, receipt TEXT,
                    phase TEXT, transport TEXT, PRIMARY KEY(id, work, receipt));
                CREATE TABLE IF NOT EXISTS events(id TEXT, phase TEXT, transport TEXT, kind TEXT, at INTEGER);
                CREATE TABLE IF NOT EXISTS revisions(seq INTEGER PRIMARY KEY, scope TEXT, id TEXT, payload BLOB);
            """)
        if os.name == "posix":
            self.file.chmod(0o600)

    @classmethod
    def for_window(cls, settings):
        if settings is None:
            return None
        from PySide6.QtCore import QSettings

        if not isinstance(settings, QSettings):
            return None
        if settings.format() == QSettings.Format.IniFormat:
            f = Path(settings.fileName()).resolve()
            return cls(f.parent / (f.name + ".tasks"))
        # A temporary single-sequence PR window must never import an unrelated desktop queue.
        name = settings.applicationName()
        if name not in ("Studio", "PremiereBatch"):
            return None
        return cls(USER / "tasks" / name)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.file, timeout=5)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            yield db

    def _compare(self, db, scope):
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM queues WHERE scope=?", (scope,)).fetchone()
        value = row[0] if row else None
        if self.versions.get(scope) != (hashlib.sha256(value).digest() if value else None):
            raise QueueChanged()
        return value

    def save(self, scope, obj):
        obj = dict(obj, scope=scope, format=1)
        with self.connect() as db:
            prior = self._compare(db, scope)
            raw = _encode(obj)
            if prior and keys.protect(prior, False) == raw:
                data = prior
            else:
                data = keys.protect(raw, True, previous=prior)
                db.execute("INSERT OR REPLACE INTO queues VALUES(?,?)", (scope, data))
            db.execute("INSERT OR REPLACE INTO active VALUES(1,?)", (scope,))
        self.versions[scope] = hashlib.sha256(data).digest()

    def read(self, scope):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM queues WHERE scope=?", (scope,)).fetchone()
        if not row:
            self.versions.pop(scope, None)
            return None
        data = _open(row[0])
        if data.get("scope") != scope or data.get("format") != 1:
            raise ValueError("项目记录不匹配。")
        self.versions[scope] = hashlib.sha256(row[0]).digest()
        return data

    def active(self):
        with self.connect() as db:
            row = db.execute("SELECT scope FROM active WHERE slot=1").fetchone()
        return row[0] if row else INDEPENDENT

    def projects(self):
        with self.connect() as db:
            return [row[0] for row in db.execute("SELECT scope FROM queues ORDER BY rowid")
                    if re.fullmatch("[a-f0-9]{32}", row[0])]

    def remember(self, scope, uid, obj):
        data = _seal(dict(obj, task=uid, scope=scope))
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?)", (uid, scope, data))

    def run(self, scope, uid):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=? AND scope=?", (uid, scope)).fetchone()
        if not row:
            return {}
        result = _open(row[0])
        if result.get("task") != uid or result.get("scope") != scope:
            raise ValueError("任务编号不匹配。")
        return result

    def issued(self, uid, work, receipt, phase, transport):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,?,?)",
                       (uid, work, receipt, phase, transport))

    def settled(self, uid, work, receipt):
        with self.connect() as db:
            db.execute("DELETE FROM pending WHERE id=? AND work=? AND receipt=?",
                       (uid, work, receipt))

    def unsettled(self, uid, work=None):
        """A crash between atomic receipt publication and marker removal is harmless."""
        with self.connect() as db:
            todo = db.execute("SELECT work,receipt FROM pending WHERE id=? AND (? IS NULL OR work=?)",
                              (uid, work and work.name, work and work.name)).fetchall()
        missing = len(todo)
        if not work or not todo:
            return missing
        for name, key in todo:
            if work.name != name or not re.fullmatch("[0-9a-f]{64}", key):
                continue
            for path in (work / "calls").glob("*-" + key[:18] + ".json"):
                try:
                    if path.resolve() != path or path.stat().st_size > 32_000_000:
                        continue
                    record = json.loads(path.read_text("utf8"))
                    if (record["key"] == key
                            and record["sha"] == dialogue.signature(record["result"])):
                        self.settled(uid, name, key)
                        missing -= 1
                        break
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        return missing

    def event(self, uid, phase, transport, kind):
        if phase not in PHASES or transport not in ("network", "subprocess", "local"):
            return
        if kind not in ("pipe", "connection", "failed", "stopped", "interrupted", "paused"):
            return
        with self.connect() as db:
            db.execute("INSERT INTO events VALUES(?,?,?,?,?)",
                       (uid, phase, transport, kind, int(time.time())))

    def delete(self, scope):
        # Only remove owned task records. No filesystem path comes from a DB row.
        with self.connect() as db:
            self._compare(db, scope)
            for table in ("pending", "events"):
                db.execute(f"DELETE FROM {table} WHERE id IN (SELECT id FROM runs WHERE scope=?)", (scope,))
            db.execute("DELETE FROM runs WHERE scope=?", (scope,))
            db.execute("DELETE FROM revisions WHERE scope=?", (scope,))
            db.execute("DELETE FROM queues WHERE scope=?", (scope,))
            db.execute("DELETE FROM active WHERE scope=?", (scope,))
        self.versions.pop(scope, None)

    def push_revision(self, scope, uid, record):
        raw = json.dumps(dict(record, scope=scope, uid=uid), ensure_ascii=False).encode("utf8")
        payload = keys.protect(zlib.compress(raw, 3), True)
        with self.connect() as db:
            self._compare(db, scope)
            seq = db.execute("INSERT INTO revisions(scope,id,payload) VALUES(?,?,?)",
                             (scope, uid, payload)).lastrowid
            db.execute("DELETE FROM revisions WHERE scope=? AND id=? AND seq NOT IN "
                       "(SELECT seq FROM revisions WHERE scope=? AND id=? ORDER BY seq DESC LIMIT 12)",
                       (scope, uid, scope, uid))
        return seq

    def check_version(self, scope):
        with self.connect() as db:
            self._compare(db, scope)

    def revision(self, scope, uid, *, peek=False):
        with self.connect() as db:
            row = db.execute(("SELECT seq" if peek else "SELECT seq,payload") +
                             " FROM revisions WHERE scope=? AND id=? "
                             "ORDER BY seq DESC LIMIT 1", (scope, uid)).fetchone()
        if not row or peek:
            return bool(row)
        data = json.loads(zlib.decompress(keys.protect(row[1], False)))
        if data.get("scope") != scope or data.get("uid") != uid:
            raise ValueError("这条历史不属于当前任务。")
        return row[0], data

    def pop_revision(self, scope, uid, seq):
        with self.connect() as db:
            db.execute("DELETE FROM revisions WHERE scope=? AND id=? AND seq=?", (scope, uid, seq))


class Checkpoint:
    """A single generation attempt. The network worker never writes Qt objects."""

    def __init__(self, store, scope, uid, prior):
        self.store, self.scope, self.uid = store, scope, uid
        self.record = dict(prior)
        self.phase = "prepare"
        self.work = None
        self.resuming = False
        self.authorized = False

    def remember(self, **data):
        self.record.update(data)
        self.store.remember(self.scope, self.uid, self.record)

    def verify_media(self, path, stopped):
        quick = self.record.get("fingerprint")
        if quick and fingerprint(path, stopped=stopped) != quick:
            raise MediaChanged()
        stamp = quick if quick and quick["full"] else fingerprint(path, full=True, stopped=stopped)
        expected = self.record.get("full")
        if expected and stamp != expected:
            raise MediaChanged()
        self.remember(full=stamp)

    def advanced(self, phase):
        if phase in PHASES and phase != self.phase:
            self.phase = phase
            self.remember(phase=phase)

    def issue(self, key, transport):
        if self.work:
            self.store.issued(self.uid, self.work.name, key, self.phase, transport)

    def settled(self, key):
        if self.work:
            self.store.settled(self.uid, self.work.name, key)

    def event(self, transport, kind):
        self.store.event(self.uid, self.phase, transport, kind)

    def vocabulary(self, basis):
        if not self.resuming or not self.record.get("basis"):
            return None
        if basis != self.record["basis"]:
            raise ResumeChanged()
        return self.record["vocabulary"].copy()

    def bind(self, job, basis):
        work = job.work
        if work.resolve() != work or (work / "calls").resolve() != work / "calls":
            raise ValueError("进度目录已重定向，不能安全续跑。")
        if self.resuming and self.record.get("identity"):
            if (job.identity != self.record["identity"] or str(work) != self.record["work"]
                    or not work.is_dir()):
                raise ResumeChanged()
        elif not self.authorized and not work.is_dir():
            # Older versions did not keep a queue. Never attach a different
            # job's receipts based on a matching audio hash alone.
            for previous in job.root.glob("进度-*/初听完成.json"):
                try:
                    if (previous.resolve() == previous and previous.stat().st_size < 8_000_000
                            and json.loads(previous.read_bytes()).get("audio") == job.audio_hash):
                        raise ResumeChanged()
                except (OSError, ValueError, AttributeError):
                    continue
        self.work = work
        work.mkdir(parents=True, exist_ok=True)
        library = {**job.vocabulary, "names": job.character_names}
        self.remember(basis=basis, identity=job.identity, audio=job.audio_hash,
                      work=str(work), vocabulary=library)


class ResumeChanged(Exception):
    """A previous stage cannot be trusted under the newly derived inputs."""
