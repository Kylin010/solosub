"""Relocate a detached word edge only with independent, continuous audio evidence."""

from __future__ import annotations

import itertools
import math
import re
import statistics
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import lru_cache

from pypinyin import lazy_pinyin

from .captions import letters, width


@dataclass(frozen=True)
class Sound:
    start: float
    phone: str
    spelling: str = ""


@dataclass(frozen=True)
class Repair:
    first: int
    last: int
    part: str
    old: float
    new: float
    sources: tuple[str, ...]
    term: str


@lru_cache(maxsize=8192)
def phones(text: str) -> tuple[str, ...]:
    return tuple(lazy_pinyin(letters(text), errors=lambda s: list(s)))


def timed_words(words):
    """Retain independently observed word onsets, never the display end of a held syllable."""
    result = []
    for w in words:
        s = letters(w["text"])
        a, b = float(w["start"]), float(w["end"])
        if not s or not math.isfinite(a) or not math.isfinite(b) or a < 0 or a >= b:
            continue
        for i, (ch, ph) in enumerate(zip(s, phones(s), strict=True)):
            result.append(Sound(a + (b - a) * i / len(s), ph, ch))
    return result


def speech_onsets(text, starts, ends, clocks, wav):
    """Recover a late first syllable only with a matching clock and a local attack.

    Unlike the presentation gap, this updates the original sound anchor. Ignore
    sustained background noise, single clicks, isolated words and conflicting
    references. Limit the correction to a quarter second after a genuine pause.
    """
    if not wav or not clocks:
        return []
    import wave
    import numpy as np

    body = letters(text)
    if len(body) != len(starts) or len(ends) != len(starts):
        return []
    references = []
    for lane in ("qwen", "sensevoice"):
        track = clocks.get(lane) or []
        if not track:
            continue
        points = [(float(w["start"]), letters(w["text"])) for w in track if w.get("text")]
        if any(b[0] < a[0] for a, b in itertools.pairwise(points)):
            continue
        references.append((lane, [p[0] for p in points], [p[1] for p in points]))
    if not references:
        return []
    fixes = []
    try:
        with wave.open(str(wav), "rb") as f:
            if f.getsampwidth()!=2 or f.getnchannels()!=1 or f.getframerate()!=16000:
                return []
            for i, old in enumerate(starts[:-2]):
                if not i or old - ends[i - 1] < .21:
                    continue
                matches = []
                for name, times, tokens in references:
                    for j in range(bisect_left(times, old-.25), bisect_right(times, old+.15)):
                        if "".join(tokens[j:j+3]).startswith(body[i:i+3]):
                            matches.append((name, times[j]))
                if not matches or max(x[1] for x in matches) - min(x[1] for x in matches) > .08:
                    continue
                ref = statistics.median(x[1] for x in matches)
                if not ends[i-1] + .09 <= ref <= old - .06:
                    continue
                # 10 ms frames composed of actual speech samples, no audio cache.
                left = round(max(0., ends[i-1], ref - .19) * 16000)
                if left >= f.getnframes():
                    continue
                f.setpos(left)
                length = (round((old+.06)*16000) - left) // 160
                raw = np.frombuffer(f.readframes(length*160), dtype="<i2")
                if raw.size != length*160:
                    continue
                frames = raw.reshape(length,160).astype(float)
                level = np.std(frames, axis=1)
                base = level[:max(4, round((ref-left/16000-.065)*100))]
                threshold = max(160, float(np.median(base))*2.7, float(level.max())*.13)
                active = level >= threshold
                # Reject transients and a noisy or already-speaking lead-in.
                onset = next((left/16000+j/100 for j in range(4, length-4)
                              if not active[j-4:j].any() and active[j:j+3].all()
                              and active[j:j+5].sum() >= 4), None)
                if onset is None or abs(onset-ref) > .065 or old-onset > .25 or old-onset < .05:
                    continue
                fixes.append({"index":i,"previous":old,"adjusted":round(onset,3),
                              "sources":[n for n,_ in matches]})
    except (OSError, EOFError, wave.Error):
        return []
    for item in fixes:
        starts[item["index"]] = item["adjusted"]
    return fixes


def restore_compressed_runs(text, starts, ends, clocks, duration):
    """A repeated sound with no CTC duration can steal the preceding syllable.

    Use the observed onset of every repeat only when both independent clocks
    mark that same run between the surrounding words. An interpolated run can
    appear monotonic even when the original CTC had zero-length syllables.
    """
    body = letters(text)
    windows = [
        m for m in re.finditer(r"([\u3400-\u9fff])\1+", body)
        if 1 <= m.start() and 2 <= len(m[0]) <= 12
    ]
    if not windows or not clocks or not all(clocks.get(k) for k in ("qwen", "sensevoice")):
        return []
    tracks = []
    for name in ("qwen", "sensevoice"):
        track = timed_words(clocks[name])
        if any(a.start > b.start for a, b in zip(track, track[1:])):
            return []
        tracks.append(track)
    fixes = []
    for match in windows:
        i, j = match.span()
        hi = starts[j] if j < len(starts) else duration
        lo = starts[i - 1]
        rows = []
        for track in tracks:
            evidence = [s for s in track if lo - 0.08 <= s.start < hi]
            span = [s for s in evidence if s.spelling == body[i]]
            if len(span) != j - i or span != evidence[-len(span):] or len(evidence) <= len(span):
                break
            previous = evidence[-len(span) - 1]
            if previous.spelling != body[i - 1] or abs(previous.start - lo) > 0.34:
                break
            spots = [s.start for s in span]
            if any(not 0.035 <= b - a <= 0.40 for a, b in zip(spots, spots[1:])):
                break
            rows.append(spots)
        if len(rows) != 2 or any(abs(a - b) > 0.21 for a, b in zip(*rows)):
            continue
        corrected = [round(statistics.mean(pair), 3) for pair in zip(*rows)]
        if not (starts[i] + 0.08 <= corrected[0] <= starts[i] + 0.85
                and ends[i - 1] - 0.04 <= corrected[0]
                and corrected[-1] + 0.04 <= hi):
            continue
        old = starts[i]
        ends[i - 1] = corrected[0]
        starts[i:j] = corrected
        ends[i:j] = [*corrected[1:], min(hi, corrected[-1] + 0.2)]
        fixes.append({"at": i, "length": j - i, "old": old, "new": corrected[0]})
    return fixes


def _term(left, right, terms):
    for word in terms:
        for n in range(1, len(word)):
            if left.endswith(word[:n]) and right.startswith(word[n:]):
                return word
    return ""


def _evidence(sources, sequence, edge, lo, hi, old_a, old_b, edge_is_first):
    """Find a continuous run across both sides and reject alternatives at the old position."""
    groups = []
    for key, (frames, clock) in sources.items():
        cut = 0 if edge_is_first else len(sequence) - edge
        detached = sequence[cut : cut + edge]
        before = bisect_left(clock, old_a - 0.12)
        after = bisect_right(clock, old_b + 0.08)
        old = [v.phone for v in frames[before:after]]
        if any(tuple(old[i : i + edge]) == detached for i in range(len(old))):
            return None
        candidates = []
        first = bisect_left(clock, lo - 0.02)
        last = bisect_right(clock, hi + 0.02)
        for i in range(first, last):
            j = i - cut
            if j < 0 or j + len(sequence) > len(frames):
                continue
            part = frames[j : j + len(sequence)]
            if tuple(t.phone for t in part) != sequence:
                continue
            if not all(
                0.024 <= b.start - a.start <= 0.47 for a, b in itertools.pairwise(part)
            ):
                continue
            candidates.append(
                (frames[i].start, part[-1].start, "".join(t.spelling for t in part))
            )
        if len(candidates) > 1:
            return None
        if candidates:
            groups.append((key, *candidates[0]))
    if len(groups) < 2:
        return None
    times = [t[1] for t in groups]
    if max(times) - min(times) > 0.21:
        return None
    return groups


def repair_detached(cues, streams, terms=(), *, duration):
    """Return a copy and an edit log. Each stream key must identify an independent recognizer.

    Never call with OCR or a reference subtitle stream. No words are added or deleted.
    Equal pronunciations alone cannot override an actual pause.
    """
    valid = {}
    for key, stream in streams.items():
        ordered = sorted(
            (s for s in stream if math.isfinite(s.start) and s.start >= 0 and s.phone),
            key=lambda v: v.start,
        )
        if ordered:
            valid[key] = (ordered, [s.start for s in ordered])
    vocabulary = sorted(
        {letters(v) for v in terms if 2 <= len(letters(v)) <= 18},
        key=lambda v: (-len(v), v),
    )
    result = []
    log = []
    i = 0
    while i < len(cues):
        a, b, left = cues[i]
        if i + 1 >= len(cues):
            result.append([a, b, left])
            break
        c, d, right = cues[i + 1]
        l, r = letters(left), letters(right)
        anchor = _term(l, r, vocabulary)
        merged = left.rstrip() + right.lstrip()
        if (
            len(valid) < 2
            or not l
            or not r
            or not 0.32 <= c - b <= 4.5
            or len(l) + len(r) < 3
            or min(len(l), len(r)) > 2
            or re.search(r"[。？！!?…，,：:；;、]$", left.strip())
            or not re.fullmatch("[一-龥]+", l + r)
            or not anchor
            and (min(len(l), len(r)) > 1 or len(l) + len(r) < 4)
            or len(merged.splitlines()) > 2
            or any(width(row) > 18 for row in merged.splitlines())
        ):
            result.append([a, b, left])
            i += 1
            continue
        prefix = len(l) <= len(r)
        if prefix:
            sample = l + r[: min(3, len(r))]
            obs = _evidence(
                valid,
                phones(sample),
                len(l),
                max(b + 0.15, c - 0.82),
                c + 0.12,
                a,
                b,
                True,
            )
        else:
            sample = l[-min(3, len(l)) :] + r
            obs = _evidence(
                valid,
                phones(sample),
                len(r),
                max(a, b - 0.42),
                min(b + 0.33, c - 0.2),
                c,
                d,
                False,
            )
        # For non-lexicon words require exact spelling evidence from two sources.
        if not obs or sum(item[3] == sample for item in obs) < (1 if anchor else 2):
            result.append([a, b, left])
            i += 1
            continue
        point = statistics.median(v[1] for v in obs)
        start = round(max(0.0, point - 0.025), 3) if prefix else a
        end = (
            d
            if prefix
            else round(min(duration, statistics.median(v[2] for v in obs) + 0.25), 3)
        )
        if (
            not 0 <= start < end <= duration + 0.001
            or not 0.55 <= end - start <= 5.6
            or width(merged) > 10.5 * (end - start)
            or (prefix and not b < start < c)
            or (not prefix and not a < end < c)
        ):
            result.append([a, b, left])
            i += 1
            continue
        log.append(
            Repair(
                i,
                i + 1,
                "start" if prefix else "end",
                a if prefix else c,
                round(point, 3),
                tuple(sorted(t[0] for t in obs)),
                anchor,
            )
        )
        result.append([start, end, merged])
        i += 2
    if letters("".join(t[2] for t in result)) != letters("".join(t[2] for t in cues)):
        raise ValueError("时序校正改变了文字。")
    return result, log
