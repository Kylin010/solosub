"""Offline sanity checks for forced alignment. Never generate or rewrite transcript text."""

from __future__ import annotations

import re
import wave
from difflib import SequenceMatcher

import numpy as np

from . import align, paired, phonetic_evidence
from .meaning_guard import sounds

# 10 ms of mono 16 kHz audio. Only retain an energy envelope.
HOP = 160
_HAN = re.compile(r"[\u3400-\u9fff]")


def levels(wav, check):
    parts = []
    with wave.open(str(wav), "rb") as stream:
        if stream.getparams()[:3] != (1, 2, 16000):
            raise ValueError("请检查本地解码器的音频格式。")
        count = stream.getnframes()
        while block := stream.readframes(HOP * 1024):
            check()
            x = np.frombuffer(block, dtype="<i2").astype(np.float32)
            if x.size % HOP:
                x = np.pad(x, (0, -x.size % HOP))
            parts.append(np.sqrt(np.mean(x.reshape(-1, HOP) ** 2, axis=1)))
    if not parts or max(v.max() for v in parts) < 1:
        raise ValueError("所选音轨没有声音，请检查静音状态和入出点。")
    return np.concatenate(parts), count


def _trim(clocks, readings, energy, issues):
    """Only shrink a cue across sustained near-silence. Never bridge a quiet interval."""
    gaps = set()
    for i, (start, end) in enumerate(clocks):
        base = start // 10
        local = energy[base : (end + 9) // 10]
        if not len(local):
            raise ValueError(f"第 {i + 1} 条字幕超出音轨范围。")
        floor = min(40, max(2, float(local.max()) * 0.008))
        active = np.flatnonzero(local > floor)
        if not active.size:
            issues[i] = "这段几乎无声"
            continue
        left = (base + int(active[0])) * 10
        right = (base + int(active[-1]) + 1) * 10
        if left - start >= 280:
            start = left - 80
        if end - right >= 280:
            end = right + 90
        clocks[i] = start, end
        n = len(readings[i])
        if n >= 2 and end - start < n * 62:
            issues[i] = "字数与发声时长不符"
        if i:
            silence = energy[clocks[i - 1][1] // 10 : start // 10]
            if len(silence) >= 65 and np.count_nonzero(silence > max(6, floor)) >= 35:
                gaps.add(i)
    return gaps


def _peaks(worker, wav, root, samples, blank, groups, step, run, progress):
    """Score the entire track in bounded batches. Overlap only supplies context."""
    # Each CTC request accepts windows up to 15 seconds. Own 14 seconds
    # per window, retaining 500 ms of context on either side of the seam.
    hop, pad = 14 * 16000, 8000
    offsets = range(0, samples, hop)
    positions, labels = [], []
    for at in range(0, len(offsets), 5):
        span = offsets[at : at + 5]
        windows = [(max(0, x - pad), min(samples, x + hop + pad)) for x in span]
        scores = phonetic_evidence._request(
            worker, wav, root, windows, [[blank], *groups.values()], run=run
        )
        for offset, (lo, _), matrix in zip(span, windows, scores, strict=True):
            # Keep just the strongest syllable at a peak. No decoded text.
            best = matrix.argmax(axis=1)
            peaks = np.flatnonzero((best != 0) & (best != np.r_[-1, best[:-1]]))
            when = lo / 16 + (peaks + 0.5) * step
            keep = (when >= offset / 16) & (when < (offset + hop) / 16)
            positions.extend(when[keep])
            labels.extend(best[peaks][keep])
        progress((at + len(span)) / len(offsets))
    return np.asarray(positions), np.asarray(labels)


def _tail_end(peak, end, energy):
    """Shorten an unsupported hold, but keep a sustained audible ending."""
    # A CTC peak is close to syllable onset. Leave breathing room for the vowel.
    if end - peak < 540:
        return end
    spare = energy[end // 10 : end // 10 + 55]
    if len(spare) < 10:
        return end
    limit = peak + 350
    # The following pause is our local background reference, including music.
    floor = max(10, np.quantile(spare, 0.9) * 1.6)
    above = energy[limit // 10 : end // 10] > floor
    # A sustained vowel can outlive its peak. Ignore single transient beats.
    if above.size >= 6:
        audible = np.flatnonzero(
            np.convolve(above.astype(int), np.ones(6, dtype=int), mode="valid") >= 5
        )
        if len(audible):
            limit += int(audible[-1]) * 10 + 120
    return min(limit, end)


def _check_spoken(
    clocks, readings, gaps, issues, when, ids, energy, ends_in_han, listen_at
):
    measured = {}
    previous_peak = None
    for i, (a, b) in enumerate(clocks):
        target = readings[i]
        if i in gaps or i == 0:
            lower = (clocks[i - 1][1] if i else 0) + 90
            # A late cue end can graze the first sound of an omitted phrase.
            if previous_peak is not None:
                lower = max(previous_peak + 100, clocks[i - 1][1] - 200)
            before = when[when.searchsorted(lower) : when.searchsorted(a - 120)]
            if i not in issues and len(before) >= 3 and before[-1] - before[0] >= 210:
                issues[i] = "前面可能漏了一句"
                listen_at[i] = int(before[0])
        if i == len(clocks) - 1:
            after = when[when.searchsorted(b + 180) :]
            if i not in issues and len(after) >= 3 and after[-1] - after[0] >= 220:
                issues[i] = "稿件结束后可能还有人声"
                listen_at[i] = int(after[0])
        previous_peak = None
        if not target:
            continue
        mask = slice(
            when.searchsorted(a - 110), when.searchsorted(b + 60, side="right")
        )
        heard = ids[mask].tolist()
        blocks = SequenceMatcher(
            None, target, heard, autojunk=False
        ).get_matching_blocks()
        hits = sum(block.size for block in blocks)
        measured[i] = (hits, len(target))
        # Zero peaks in a checked window are evidence, including music-only tracks.
        if (len(target) >= 5 and hits * 2 < len(target)) or (
            not hits and len(target) >= 3
        ):
            issues.setdefault(i, "字音与原声差异较大")
        tail_gap = (clocks[i + 1][0] if i + 1 < len(clocks) else len(energy) * 10) - b
        if (
            tail_gap >= 300
            and ends_in_han[i]
            and len(blocks) > 1
            and hits >= len(target) * 0.75
            and blocks[-2].a + blocks[-2].size == len(target)
            and blocks[-2].size >= 2
        ):
            peak = int(when[mask][blocks[-2].b + blocks[-2].size - 1])
            previous_peak = peak
            b = _tail_end(peak, b, energy)
            clocks[i] = (a, b)
        # An omitted sentence may pull the following cue into the previous
        # speech. Move the start only when its own first syllables are anchored.
        first = blocks[0]
        if (
            i in gaps
            and first.a == 0
            and first.size >= 3
            and hits >= len(target) * 0.8
            and first.b >= 1
        ):
            onset = int(when[mask][first.b])
            if 450 <= onset - a <= 2800 and b - onset >= len(target) * 65:
                clocks[i] = (onset - 70, b)
    return measured


def check(wav, clocks, lines, energy, samples, run, *, progress=lambda _: None):
    """Return review flags and the number of cues checked against audio."""
    issues = {}
    readings = [_HAN.findall(line) for line in lines]
    gaps = _trim(clocks, readings, energy, issues)
    worker = phonetic_evidence.backend()
    checked = {}
    listen_at = {}
    if worker:
        root = align.one / "models" / paired.MODEL
        blank, step, groups = phonetic_evidence.lexicon(
            root,
            (root / "vocab.json").stat().st_mtime_ns,
            (root / "config.json").stat().st_mtime_ns,
        )
        ids = {code: j + 1 for j, code in enumerate(groups)}
        labels = []
        for raw, line in zip(readings, lines):
            phones = [ids[c] for c in sounds("".join(raw)) if c in ids]
            labels.append(
                phones
                if len(phones) >= 2
                and len(phones) >= 0.7 * sum(c.isalnum() for c in line)
                else []
            )
        if any(labels):
            when, phones = _peaks(
                worker, wav, root, samples, blank, groups, step * 1000, run, progress
            )
            ends_in_han = [bool(re.search(r"[\u3400-\u9fff][^\w]*$", s)) for s in lines]
            checked = _check_spoken(
                clocks,
                labels,
                gaps,
                issues,
                when,
                phones,
                energy,
                ends_in_han,
                listen_at,
            )
    total = sum(n for _, n in checked.values())
    matched = sum(n for n, _ in checked.values())
    if total and not matched and not issues:
        issues[min(checked)] = "无法确认稿件与人声匹配"
    if total >= 12 and matched * 4 <= total:
        if not matched:
            raise ValueError(
                "多处未找到与稿件对应的字音，请检查是否选到了伴奏或错误音轨。"
            )
        raise ValueError(
            "稿件与所选音轨明显不匹配，已停止导出。请确认音轨、范围和稿件版本。"
        )
    flags = [
        {"cue": i + 1, "start": listen_at.get(i, clocks[i][0]) / 1000, "reason": reason}
        for i, reason in sorted(issues.items())
    ]
    return flags, len(checked)
