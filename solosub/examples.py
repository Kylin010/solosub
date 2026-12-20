"""Make a fixed set of speaker examples without consulting the target transcript."""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from . import speaker, voicebank
from .captions import letters


def _features(row):
    s = letters(row.text)
    if not s:
        return ()
    tags = []
    if row.word:
        tags.append("term")
    if s.endswith(tuple("呢呀啊哦吧吗喵啦哇哟嘞")):
        tags.append("ending")
    if any(a == b for a, b in zip(s, s[1:])):
        tags.append("repetition")
    if len(s) <= 5:
        tags.append("short")
    if len(s) > 5.4 * (len(row.wav) - 44) / 32000:
        tags.append("fast")
    return tuple(tags or ["plain"])


def select_fixed(samples, *, count=16, per_source=3, exclude=(), quality=None):
    """Balance sources first, then favor clean words and varied delivery.

    Optional metadata contains only per-clip scores and categories from the
    enrollment set. Target labels and predictions are never inputs.
    """
    if count < 1 or per_source < 1:
        raise ValueError("示范数和每个来源的上限都要大于零。")
    blocked = {s.strip().casefold() for s in exclude}
    quality = {} if quality is None else quality
    if not isinstance(quality, dict):
        raise ValueError("质量记录应是按素材摘要索引的对象。")
    pool = {}
    for row in samples:
        name = row.source.strip().casefold()
        if not name or name in blocked or not letters(row.text):
            continue
        meta = quality.get(row.key, {})
        if not isinstance(meta, dict):
            raise ValueError("无法解析示范质量记录。")
        tags = meta.get("categories", _features(row))
        if not isinstance(tags, (tuple, list)) or not all(isinstance(v, str) for v in tags):
            raise ValueError("示范类别必须为字符串列表。")
        a = meta.get("listening_agreement", 1.)
        b = meta.get("timing_agreement", 1.)
        strict = meta.get("stable", False)
        if type(strict) is not bool or not all(
            type(n) in (int, float) and math.isfinite(n) and 0 <= n <= 1 for n in (a, b)
        ):
            raise ValueError("示范的一致性分数应在 0 和 1 之间。")
        duration = (len(row.wav) - 44) / 32000
        rating = .8*a + .55*b + .2*strict - .085*abs(duration - 2.65)
        pool[row.key] = (row, name, rating, tuple(dict.fromkeys(tags)))

    usage, seen = Counter(), Counter()
    result = []
    while pool and len(result) < count:
        def rank(item):
            key, (_, source, rating, tags) = item
            novelty = sum(1/(1+seen[t]) for t in tags)
            return -usage[source], rating + .35*novelty, key

        key, (row, name, _, tags) = max(pool.items(), key=rank)
        del pool[key]
        if usage[name] >= per_source:
            continue
        result.append(row)
        seen.update(tags)
        usage[name] += 1
        duplicate = letters(row.text)
        pool = {k:v for k,v in pool.items()
                if letters(v[0].text) != duplicate and usage[v[1]] < per_source}
    if not result:
        raise ValueError("没有可用的异源示范。请先检查素材库来源与排除范围。")
    return result


def export(library, path, *, text_only=False, **options):
    """Write a new self-contained manifest. Do not touch the source database."""
    dest = Path(path).resolve()
    if dest.suffix.casefold() != ".json" or dest.exists():
        raise ValueError("请为新的发音档案指定未使用的 JSON 文件名。")
    selected = select_fixed(library.samples, **options)
    dest.parent.mkdir(parents=True, exist_ok=True)
    entries = []
    for sample in selected:
        row = dict(text=sample.text, source=sample.source)
        if not text_only:
            clip = dest.with_name("voice-" + sample.key + ".wav")
            if clip.is_symlink() or (clip.exists() and clip.read_bytes() != sample.wav):
                raise ValueError("同名示范文件有差异，未覆盖。")
            if not clip.exists():
                speaker._write(clip, sample.wav)
            row.update(file=clip.name, sha256=sample.key)
        entries.append(row)
    p = library.profile
    data = dict(version=1, name=p.name, terms=p.terms, notes=p.notes, rate=p.rate, examples=entries)
    with dest.open("x", encoding="utf8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    return len(entries)


def main():
    parser = argparse.ArgumentParser(description="从本地发音库按来源均衡选样，离线导出发音档案。")
    parser.add_argument("library", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=16)
    parser.add_argument("--per-source", type=int, default=3)
    parser.add_argument("--exclude", action="append", default=[], help="排除来源编号，可重复指定。")
    parser.add_argument("--quality", type=Path, help="可选的示范质量记录，不能使用待测稿的评分。")
    parser.add_argument("--text-only", action="store_true", help="只导出文字，目标文件夹不写录音。")
    cfg = parser.parse_args()
    quality = json.loads(cfg.quality.read_text("utf-8-sig")) if cfg.quality else None
    size = export(voicebank.Library(cfg.library), cfg.output, text_only=cfg.text_only,
                  count=cfg.count, per_source=cfg.per_source, exclude=cfg.exclude,
                  quality=quality)
    print("导出示范", size, "条。已在本机完成，未调用云端。")


if __name__ == "__main__":
    main()
