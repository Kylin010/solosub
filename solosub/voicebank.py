"""Local, single-speaker library for retrieving short, explicitly labelled examples.

The SQLite file contains private recordings. It is never a transcript source.
Selection uses the input audio and optional unverified ASR hints, never the reference text.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sqlite3
import wave
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .captions import letters
from .speaker import Profile, load

SCHEMA = 1
FORMAT = "solosub-voicebank-1"
ALGORITHM = "voice-retrieval-1"
SQL = """CREATE TABLE IF NOT EXISTS clips(
    id TEXT PRIMARY KEY, phrase TEXT NOT NULL, term TEXT NOT NULL,
    confusions TEXT NOT NULL, pcm_wav BLOB NOT NULL,
    provenance TEXT NOT NULL, updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);"""


def _pcm(data):
    with wave.open(io.BytesIO(data)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise ValueError("标注库只接收 16 kHz、单声道 PCM16 录音。")
        if f.getnframes() > 16000 * 150 or f.getnframes() < 320:
            raise ValueError("录音时长不适合短句检索。")
        x = f.readframes(f.getnframes())
        if len(x) != 2 * f.getnframes():
            raise ValueError("录音数据不完整。")
        return x


def _safe_clip(data):
    pcm = _pcm(data)
    if len(pcm) > 16 * 32000:
        raise ValueError("例句过长，请拆分为短句。")
    new = io.BytesIO()
    with wave.open(new, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return new.getvalue()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@lru_cache(maxsize=1)
def _filterbank():
    scaled = np.linspace(np.log1p(65 / 700), np.log1p(7700 / 700), 34)
    edges = 700 * np.expm1(scaled)
    hz = np.fft.rfftfreq(512, 1 / 16000)[None, :]
    rising = (hz - edges[:-2, None]) / np.diff(edges)[:-1, None]
    falling = (edges[2:, None] - hz) / np.diff(edges)[1:, None]
    weights = np.maximum(0.0, np.minimum(rising, falling))
    return np.asarray(
        weights / (weights.sum(1, keepdims=True) + 1.0e-6), dtype=np.float32
    )


def _frames(wav):
    # 30 ms spectral windows, 20 ms hop. Subtract stationary background and gain.
    x = np.frombuffer(_pcm(wav), dtype="<i2").astype("float32") / 32768
    x = np.pad(x, (240, 240))
    chunks = np.lib.stride_tricks.sliding_window_view(x, 480)[::320]
    windows = chunks * np.hanning(480).astype("float32")
    power = np.abs(np.fft.rfft(windows, n=512)) ** 2
    mel = np.log1p(5000 * (power.astype("float32") @ _filterbank().T))
    energy = mel.mean(1, keepdims=True)
    centered = mel - energy
    centered -= 0.7 * centered.mean(0, keepdims=True)
    rms = np.sqrt((centered**2).mean(1, keepdims=True))
    f = centered / np.maximum(1.3, rms)
    f *= np.clip(energy / 1.2, 0, 1)
    return np.asarray(
        (np.pad(f, ((1, 0), (0, 0)))[:-1] + 2 * f + np.pad(f, ((0, 1), (0, 0)))[1:])
        * 0.25,
        np.float32,
    )


def _focus(frames, phrase, term):
    # The glyph span estimates a region to compare. Always send the whole marked phrase.
    label = letters(phrase)
    target = letters(term)
    lo = label.find(target)
    if lo < 0 or not target:
        return frames
    start = round(lo * len(frames) / len(label))
    end = round((lo + len(target)) * len(frames) / len(label))
    return frames[max(0, start - 4) : min(len(frames), end + 4)]


def _compare(features, template):
    if (
        min(len(features), len(template)) < 5
        or not np.any(features)
        or not np.any(template)
    ):
        return 0.0
    # Sample monotone paths at five speaking speeds. Cosine is averaged over
    # the whole syllable pattern, with an extra term for changes between frames.
    count = min(12, len(template))
    idx = np.rint(np.linspace(0, len(template) - 1, count)).astype(int)
    t = template[idx]
    t = np.concatenate((t, 0.55 * np.diff(t, axis=0, prepend=t[:1])), axis=1).reshape(
        -1
    )
    t = t / max(1.0e-5, float(np.linalg.norm(t)))
    best = 0.0
    for ratio in (0.72, 0.86, 1.0, 1.15, 1.32):
        offsets = np.rint(idx * ratio).astype(int)
        centers = np.arange(0, len(features) - offsets[-1], 2)
        if not len(centers):
            continue
        part = features[centers[:, None] + offsets]
        d = np.diff(part, axis=1, prepend=part[:, :1])
        flat = np.concatenate((part, 0.55 * d), axis=2).reshape(len(centers), -1)
        norm = np.sqrt(np.einsum("ij,ij->i", flat, flat))
        sim = np.einsum("ij,j->i", flat, t) / np.maximum(1.0e-5, norm)
        best = max(best, float(np.max(sim)))
    return min(1.0, best)


@dataclass(frozen=True, repr=False)
class Sample:
    key: str
    text: str
    word: str
    aliases: tuple[str, ...]
    wav: bytes
    source: str


def _lookup(db):
    return {k: json.loads(v) for k, v in db.execute("SELECT key,value FROM settings")}


def ingest(path, profile, source, annotations=None):
    """Import only the example WAVs approved in a speaker manifest. Update by content hash."""
    path = Path(path).resolve()
    if path.suffix.lower() not in (".sqlite3", ".sqlite", ".db"):
        raise ValueError("请选择 SQLite 文件作为标注库。")
    if not profile.name.strip() or not profile.examples:
        raise ValueError("请先标注短句。")
    items = []
    annotations = annotations or {}
    for text, wav in profile.examples:
        if not text.strip() or not wav:
            raise ValueError("导入需要带声音的校正例句。")
        wav = _safe_clip(wav)
        key = _digest(wav)
        info = annotations.get(key, {})
        terms = [v for v in profile.terms if letters(v) and letters(v) in letters(text)]
        term = info.get("term", max(terms, key=lambda v: len(letters(v)), default=""))
        if term and (not letters(term) or letters(term) not in letters(text)):
            raise ValueError("标注的目标词必须在正确文字中出现。")
        aliases = info.get("confusions", [])
        if not isinstance(aliases, (tuple, list)) or not all(
            isinstance(t, str) for t in aliases
        ):
            raise ValueError("易混词应为字符串列表。")
        items.append(
            (key, text, term, _json(aliases), wav, str(info.get("source", source)))
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    prior = path.is_file() and path.stat().st_size
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        if prior:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'"
            ).fetchone():
                raise ValueError("已有文件不属于 SoloSub。")
            cfg = _lookup(db)
            if cfg.get("format") != FORMAT or cfg.get("name") != profile.name:
                raise ValueError("标注库版本或主讲人不一致。")
        else:
            cfg={}
            db.executescript(SQL)
        for key, v in {
            "format": FORMAT,
            "version": SCHEMA,
            "name": profile.name,
            "terms": list(dict.fromkeys([*cfg.get("terms",[]), *profile.terms])),
            "rate": profile.rate if profile.rate is not None else cfg.get("rate"),
            "notes": profile.notes or cfg.get("notes",""),
        }.items():
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, _json(v)))
        db.executemany(
            "INSERT OR REPLACE INTO clips(id,phrase,term,confusions,pcm_wav,provenance) VALUES(?,?,?,?,?,?)",
            items,
        )
        return db.execute("SELECT count(*) FROM clips").fetchone()[0]


class Library:
    def __init__(self, path):
        self.path = Path(path).resolve(strict=True)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            config = _lookup(db)
            if config.get("format") != FORMAT or config.get("version") != SCHEMA:
                raise ValueError("无法读取这版发音库。")
            self.profile = Profile(
                config["name"],
                tuple(config["terms"]),
                config["notes"],
                config["rate"],
                (),
            )
            self.samples = []
            for key, text, term, aka, wav, source in db.execute(
                "SELECT id,phrase,term,confusions,pcm_wav,provenance FROM clips ORDER BY id"
            ):
                if _digest(wav) != key or _safe_clip(wav) != wav:
                    raise ValueError("例句录音校验失败。")
                self.samples.append(
                    Sample(key, text, term, tuple(json.loads(aka)), wav, source)
                )
        if not self.samples:
            raise ValueError("标注库为空。")
        self.templates = {
            q.key: _focus(_frames(q.wav), q.text, q.word) for q in self.samples
        }
        self.stamp = _digest(
            _json(
                [
                    ALGORITHM,
                    self.profile.stamp,
                    [
                        (s.key, s.text, s.word, s.aliases, s.source)
                        for s in self.samples
                    ],
                ]
            ).encode()
        )

    def select(self, wav, drafts=(), *, limit=2, exclude=(), text_only=False):
        if not 1 <= limit <= 8:
            raise ValueError("一次使用 1 到 8 段发音示例。")
        sig = _frames(wav)
        keys = [letters(x) for x in drafts if isinstance(x, str)]
        pool = []
        for s in self.samples:
            if s.source in exclude or s.key == _digest(wav):
                continue
            sound = _compare(sig, self.templates[s.key])
            exists = sum(bool(s.word) and letters(s.word) in t for t in keys)
            rivals = sum(
                any(letters(u) and letters(u) in t for u in s.aliases) for t in keys
            )
            hint = 0.17 * min(exists, 1) + 0.12 * min(rivals, 1)
            hint += 0.035 * min(exists + rivals, 3)
            score = sound + hint - 0.025 * max(0.0, len(s.wav) / 32000 - 3.0)
            pool.append([s, score, sound, exists, rivals])
        selected = []
        evidence = []
        while pool and len(selected) < limit:

            def rank(record):
                candidate = record[0]
                duplicate = any(m.word == candidate.word for m in selected)
                similar = any(m.text == candidate.text for m in selected)
                return (
                    record[1] - 0.18 * duplicate - 0.4 * similar,
                    record[2],
                    candidate.key,
                )

            best = max(pool, key=rank)
            s, _, acoustic, match, rival = best
            selected.append(s)
            pool.remove(best)
            evidence.append(
                {
                    "id": s.key,
                    "similarity": round(acoustic, 5),
                    "matched": match,
                    "confusable": rival,
                }
            )
        if not selected:
            raise ValueError("没有可用的跨录音示例。")
        profile = Profile(
            self.profile.name,
            self.profile.terms,
            self.profile.notes,
            self.profile.rate,
            tuple((m.text, None if text_only else m.wav) for m in selected),
        )
        return profile, evidence

    def restore(self, evidence, *, text_only=False):
        data = {s.key: s for s in self.samples}
        if not 1 <= len(evidence) <= 8 or any(
            v.get("id") not in data for v in evidence
        ):
            raise ValueError("进度中保存的发音样例与档案不匹配。")
        picks = [data[v["id"]] for v in evidence]
        return Profile(
            self.profile.name,
            self.profile.terms,
            self.profile.notes,
            self.profile.rate,
            tuple((p.text, None if text_only else p.wav) for p in picks),
        )


def main():
    parser = argparse.ArgumentParser(description="离线创建或更新单人发音标注库。")
    parser.add_argument("library", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--source", help="来源录制代号，用于排除同一录制的示例")
    args = parser.parse_args()
    data = json.loads(args.manifest.read_text("utf-8-sig"))
    records = {r["sha256"]: r for r in data["examples"] if r.get("sha256")}
    count = ingest(
        args.library, load(args.manifest), args.source or args.manifest.stem, records
    )
    print("已入库", count, "条发音示例，均在本机保存。")


if __name__ == "__main__":
    main()
