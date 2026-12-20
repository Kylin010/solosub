"""Learn conservative display preferences from other, approved captions.

This is a presentation-only transform. It never updates a recognizer, edits
the original dialogue, or needs the reference subtitles of the target film.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz.distance import Levenshtein

from . import sidecar
from .captions import dump, letters, parse_srt

VERSION = 2
# Exclude grammatical markers, names, negation, quantities and character catchphrases.
PARTICLES = frozenset("呢啊呃嗯诶呀哦唔欸")
# These combinations are lexical items or interjections in their own right.
_PROTECTED = (
    "呢绒",
    "呢子",
    "呢喃",
    "呢料",
    "啊哈",
    "啊呀",
    "啊哟",
    "啊唷",
    "嗯哼",
    "哦豁",
    "哎呀",
    "哎哟",
    "哎唷",
    "呃逆",
    "吟哦",
    "唔该",
    "毛呢",
    "花呢",
    "粗呢",
)
_STOP = frozenset("。！？!?；;…：:.“”‘’「」『』《》（）()【】[]、—~～")
_TRIVIAL = frozenset("，, \t")
_KIND = "solosub-editor-style"
_MIN_OBSERVATIONS = 16
_MIN_RECORDINGS = 2
_MIN_FRACTION = 0.9
_MIN_LOWER = 0.75


def _tag(label):
    if not isinstance(label, str) or not label.strip():
        raise ValueError("请填写创作者、栏目和独立录制编号。")
    return hashlib.sha256(label.strip().casefold().encode()).hexdigest()


def _lower(drops, total):
    if total < 1:
        return 0.0
    z = 1.96
    p = drops / total
    return (
        p
        + z * z / (2 * total)
        - z * math.sqrt(p * (1 - p) / total + z * z / (4 * total**2))
    ) / (1 + z * z / total)


def _decision(values):
    drops = sum(v[0] for v in values)
    total = sum(sum(v) for v in values)
    return (
        len([v for v in values if v[0] >= 3]) >= _MIN_RECORDINGS
        and total >= _MIN_OBSERVATIONS
        and drops / total >= _MIN_FRACTION
        and _lower(drops, total) >= _MIN_LOWER
        and all(a / (a + b) >= 0.75 for a, b in values if a + b >= 4)
    )


def _isolated(text, pos):
    char = text[pos]
    if char not in PARTICLES or not (0 < pos < len(text) - 1):
        return False
    if text[pos - 1] in PARTICLES or text[pos + 1] in PARTICLES:
        return False
    return not any(word in text[pos - 1 : pos + 2] for word in _PROTECTED)


def observe(heard, displayed):
    """Count kept/dropped interior sounds only when both immediate neighbors align."""
    a, b = letters(heard), letters(displayed)
    edits = Levenshtein.opcodes(a, b)
    mapping = {}
    missing = set()
    for kind, i, j, u, v in edits:
        if kind == "equal":
            mapping.update((p, u + p - i) for p in range(i, j))
        elif kind == "delete" and j - i == 1:
            missing.add(i)
    for i in range(1, len(a) - 1):
        if not _isolated(a, i) or i - 1 not in mapping or i + 1 not in mapping:
            continue
        span = mapping[i + 1] - mapping[i - 1]
        if i in missing and span == 1:
            yield a[i], True
        elif i in mapping and span == 2:
            yield a[i], False


def learn(author, examples, *, series):
    """Build a profile without keeping speech text, audio, dates or paths.

    Each item is (source_id, unique_phrase_id, heard_text, desired_display).
    The source_id must distinguish independent recordings.
    """
    counts = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    seen = set()
    recordings = set()
    for source, phrase, heard, displayed in examples:
        tag = _tag(source)
        if not all(isinstance(t, str) for t in (heard, displayed)):
            raise ValueError("每条样本都需要原声听稿和已核准的上屏文字。")
        if not isinstance(phrase, (int, str)) or not str(phrase).strip():
            raise ValueError("需要来源内唯一的句子编号。")
        key = tag, str(phrase)
        if key in seen:
            continue
        seen.add(key)
        recordings.add(tag)
        for c, drop in observe(heard, displayed):
            counts[c][tag][0 if drop else 1] += 1
    return {
        "kind": _KIND,
        "version": VERSION,
        "author": _tag(author),
        "series": _tag(series),
        "sources": sorted(recordings),
        "phrases": len(seen),
        "counts": {c: dict(values) for c, values in sorted(counts.items())},
    }


def selected(profile):
    if (
        not isinstance(profile, dict)
        or profile.get("kind") != _KIND
        or profile.get("version") != VERSION
    ):
        raise ValueError("上屏习惯档案版本不匹配。")
    keys = profile.get("sources")
    counts = profile.get("counts")
    if (
        not isinstance(keys, list)
        or not all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in keys)
        or len(set(keys)) != len(keys)
        or not isinstance(counts, dict)
    ):
        raise ValueError("上屏习惯档案的来源或统计无效。")
    good = []
    for c, by_file in counts.items():
        if c not in PARTICLES or not isinstance(by_file, dict):
            raise ValueError("不支持的上屏规则。")
        for source, pair in by_file.items():
            if (
                source not in keys
                or not isinstance(pair, list)
                or len(pair) != 2
                or any(type(v) is not int or v < 0 for v in pair)
                or sum(pair) == 0
            ):
                raise ValueError("无效的样本计数。")
        if _decision(list(by_file.values())):
            good.append(c)
    return tuple(sorted(good))


def _positions(text, allowed):
    # Exact, one-codepoint edits only. Never move a word across a screen or
    # remove a standalone sound, end particle, quoted passage or self-correction.
    if not allowed or len(letters(text)) < 5:
        return
    if any(q in text for q in '“”「」『』"‘’《》'):
        return
    for p, c in enumerate(text):
        if c not in allowed or not _isolated(text, p):
            continue
        before = text[:p].rstrip(" \t")
        after = text[p + 1 :].lstrip("，, \t")
        if (
            not before
            or not after
            or not before[-1].isalnum()
            or not after[0].isalnum()
        ):
            continue
        if before[-1] in PARTICLES or after[0] in PARTICLES or before[-1] == after[0]:
            continue
        if (
            len(letters(before.split("\n")[-1])) < 2
            or len(letters(after.split("\n")[0])) < 2
        ):
            continue
        if re.search(r"[?？][^。！!？?；;]*$", before) or re.match(
            r"^[^。！!？?；;]*[?？]", after
        ):
            continue
        if text[p - 1].isspace() or text[p - 1] in _STOP:
            continue
        if text[p + 1] in _STOP or (
            text[p + 1] not in _TRIVIAL and not text[p + 1].isalnum()
        ):
            continue
        yield p


@dataclass(frozen=True)
class DisplayEdit:
    cue: int
    position: int
    particle: str


def apply(cues, profile, *, author, series, source):
    allowed = selected(profile)
    if _tag(author) != profile.get("author"):
        raise ValueError("不能跨创作者使用上屏习惯。")
    if _tag(series) != profile.get("series"):
        raise ValueError("栏目不一致，请保留逐字稿。")
    if _tag(source) in profile["sources"]:
        raise ValueError("目标录制参与过本次选样，请用其他录制学习后再应用。")
    out = []
    edits = []
    for i, (a, b, text) in enumerate(cues):
        indices = set(_positions(text, allowed))
        changed = "".join(c for j, c in enumerate(text) if j not in indices)
        edits.extend(DisplayEdit(i, j, text[j]) for j in sorted(indices))
        out.append([a, b, changed])
    return out, edits


def main():
    parser = argparse.ArgumentParser(
        description="从创作者已确认的上屏修改中学习句中语气词偏好。仅输出独立副本。"
    )
    verbs = parser.add_subparsers(dest="action", required=True)
    trial = verbs.add_parser("learn")
    trial.add_argument("examples", type=Path)
    trial.add_argument("output", type=Path)
    view = verbs.add_parser("render")
    view.add_argument("srt", type=Path)
    view.add_argument("profile", type=Path)
    view.add_argument("output", type=Path)
    view.add_argument("--author", required=True)
    view.add_argument("--series", required=True, help="同一作者的不同栏目要分开学习。")
    view.add_argument("--source", required=True)
    a = parser.parse_args()
    if a.action == "learn":
        doc = json.loads(a.examples.read_text("utf-8-sig"))
        if doc.get("kind") != "solosub-display-pairs" or doc.get("version") != 1:
            raise ValueError("请输入上屏偏好样本。")
        items = [
            (v["source"], v["id"], v["heard"], v["display"])
            for v in doc["entries"]
            if v.get("approved") is True
        ]
        if not items:
            raise ValueError("没有经过确认的上屏偏好。")
        if any(
            entry.get("approved") is True
            and (
                entry.get("author", doc["author"]) != doc["author"]
                or entry.get("series", doc["series"]) != doc["series"]
            )
            for entry in doc["entries"]
        ):
            raise ValueError("样本中包含不同作者或栏目。")
        profile = learn(doc["author"], items, series=doc["series"])
        targets = [(a.output, json.dumps(profile, ensure_ascii=False, indent=2))]
        print("满足跨录制一致性条件的句中语气词", "、".join(selected(profile)) or "无")
    else:
        if a.output.suffix.lower() != ".srt":
            raise ValueError("请指定新的 SRT 输出文件。")
        profile = json.loads(a.profile.read_text("utf-8-sig"))
        src = parse_srt(a.srt.read_text("utf-8-sig"))
        out, trace = apply(
            src, profile, author=a.author, series=a.series, source=a.source
        )
        targets = [
            (a.output, dump(out)),
            (a.output.with_suffix(".ass"), sidecar.render(out)),
            (
                a.output.with_suffix(".changes.json"),
                json.dumps([vars(t) for t in trace], ensure_ascii=False, indent=2),
            ),
        ]
        print("上屏副本调整", len(trace), "处。原始字幕和时间轴保持不变。")
    if any(p.exists() for p, _ in targets):
        raise ValueError("输出文件已存在，请使用新文件名。")
    for p, body in targets:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("x", encoding="utf-8-sig") as f:
            f.write(body)


if __name__ == "__main__":
    main()
