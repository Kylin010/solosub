"""Cue-local layout shared by the desktop preview, export, and the offline player.

All time values handed to the player are integral milliseconds. A layout is
a view of immutable cues; it must never become the input to another reflow.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from functools import lru_cache

from .captions import _word_joins, atoms, boundaries, jieba, letters, phrase_joins
from .single_line import measure

# [line count, single-line target, two-line target] for the solo, A and B views.
DEFAULTS = {"solo": [1, 14, 18], "a": [2, 14, 16], "b": [1, 18, 18]}
SAMPLE = "让我们从这段视频的开头说起，看看字幕在画面中的位置。"


def profile(values=None):
    """Validate persistent input by field so one broken preference loses no other setting."""
    result = {}
    for key, defaults in DEFAULTS.items():
        saved = values.get(key) if isinstance(values, dict) else None
        saved = (
            saved if isinstance(saved, (list, tuple)) and len(saved) == 3 else defaults
        )
        fields = list(defaults)
        for i, v in enumerate(saved):
            low, high = limits(key, i)
            if type(v) is int and low <= v <= high:
                fields[i] = v
        result[key] = fields
    return result


def limits(key, i):
    if i == 0:
        return 1, 2
    return (10 if i == 1 or key in ("a","b") else 12), (24 if key == "b" else 22)


def flat(t):
    return (
        re.sub(r"(?<=[A-Za-z0-9])\n(?=[A-Za-z0-9])", " ", t).replace("\n", "").strip()
    )


def number_groups(script):
    """Learn recurring number + head forms from this script, solely to keep them together.

    Does not normalise, substitute, or adjudicate the word or the number.
    """
    forms = defaultdict(set)
    units = list(jieba.cut(script, HMM=False))
    for n, word in itertools.pairwise(units):
        if n.isnumeric() and word.isalnum() and len(word) > 1 and not word[0].isnumeric():
            forms[word].add(n)
    pairs = {
        n + head for head, numbers in forms.items() if len(numbers) > 1 for n in numbers
    }
    for m in re.finditer(
        r"[0-9]+(?:\.[0-9]+)?(?:[万亿兆]+|[余多][\u3400-\u9fff]|[%％])", script
    ):
        pairs.add(m.group())
    return sorted(pairs)


@lru_cache(maxsize=1024)
def _points(body, terms):
    """Candidate line breaks, indexed by Unicode code point, never UTF-16 units."""
    w = atoms(body)
    if not w:
        return ()
    raw = "".join(t for t, _ in w)
    protected = _word_joins(raw, terms) | phrase_joins(raw)
    timing = [0.0] * len(w)
    score = boundaries(w, timing, timing, terms, inside=protected)
    glyph_offsets = [i for i, c in enumerate(body) for _ in letters(c)]
    at = norm = 0
    points = []
    for i, (t, token) in enumerate(w[:-1], 1):
        at += len(t)
        norm += len(token)
        if at in protected or norm >= len(glyph_offsets):
            continue
        j = glyph_offsets[norm]
        while j > 0 and body[j - 1] in "“‘《【「『（":
            j -= 1
        if not j or not body[j:].strip():
            continue
        penalty = round(max(-5, min(36, score[i] * 0.72)), 2)
        points.append((j, norm, penalty))
    return tuple(points)


def compile_rows(cues, *, terms=(), clock=None):
    """Encode legal split points once. Suppress estimated anchors when true ones exist."""
    timings = []
    if clock:
        script, times = clock
        if len(times) == len(letters(script)) and letters(script) == "".join(
            letters(t) for _, _, t in cues
        ):
            timings = times
    result, offset = [], 0
    terms = tuple(
        dict.fromkeys([*terms, *number_groups("。".join(flat(t) for _, _, t in cues))])
    )
    for a, b, original in cues:
        text = flat(original)
        n = len(letters(text))
        duration = round(b * 1000) - round(a * 1000)
        points = [[0, 0, round(a * 1000), 0]]
        words = tuple(t for t in terms if t and t in text)
        for j, norm, cost in _points(text, words):
            anchor = (
                round(timings[offset + norm] * 1000)
                if timings
                else round(a * 1000) + round(duration * norm / max(n, 1))
            )
            anchor = max(round(a * 1000), min(round(b * 1000), anchor))
            points.append([j, round(measure(text[:j]) * 100), anchor, cost])
        points.append([len(text), round(measure(text) * 100), round(b * 1000), 0])
        result.append(points)
        offset += n
    return {"points": result, "aligned": bool(timings)}


def _paginate(points, lines, target):
    """Shortest path through legal breaks. See also player/typeset.js."""
    size = len(points)
    best = [None] * size
    best[0] = (0, 0, 0)
    for j in range(1, size):
        for i in range(j - 1, -1, -1):
            width = (points[j][1] - points[i][1]) / 100
            if i < j - 1 and width > lines * (target + 5) and best[j]:
                break
            if not best[i]:
                continue
            ms = points[j][2] - points[i][2]
            if (i > 0 or j < size - 1) and ms < 600:
                continue
            line_score = (
                max(0, width - target) ** 2 * 4
                + max(0, target * 0.46 - width) ** 2 * 0.5
            )
            split = 0
            if lines == 2 and width > target:
                for k in range(i + 1, j):
                    upper = (points[k][1] - points[i][1]) / 100
                    lower = width - upper
                    cost = (
                        2.5
                        + points[k][3]
                        + (upper - lower) ** 2 * 0.09
                        + max(0, max(upper, lower) - target) ** 2 * 4
                        + max(0, 4 - min(upper, lower)) ** 2 * 2
                    )
                    if cost < line_score:
                        line_score, split = cost, k
            value = (
                best[i][0]
                + 16
                + line_score
                + points[j][3]
                + max(0, 1000 - ms) ** 2 / 18000
            )
            if best[j] is None or value < best[j][0]:
                best[j] = (value, i, split)
    path, j = [], size - 1
    while j:
        _, i, split = best[j]
        path.append((i, split, j))
        j = i
    return reversed(path)


def typeset(cues, plan, config):
    """Never move a cue boundary past a neighbour. Never clip a long word."""
    lines = config[0]
    target = config[lines]
    output = []
    for (_, _, original), points in zip(cues, plan["points"], strict=True):
        text = flat(original)
        for i, k, j in _paginate(points, lines, target):
            a, b = points[i][0], points[j][0]
            value = text[a:b].strip()
            if k:
                cut = points[k][0]
                value = text[a:cut].strip() + "\n" + text[cut:b].strip()
            if b < len(text):
                value = value.rstrip("，,、")
            output.append([points[i][2] / 1000, points[j][2] / 1000, value])
    return output
