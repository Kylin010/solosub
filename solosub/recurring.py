"""Find repeated competing readings without seeing captions or learning from the test set.

A recording can contain several consecutive instances of the same unusual phrase.
An ordinary majority vote hides the dissenting recogniser, especially when multiple
prompts share a model. These functions only nominate and check local alternatives.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re
from statistics import median

from .captions import letters
from .word_evidence import Edit, differences, render

_HAN = re.compile(r"[\u3400-\u9fff]{2,5}\Z")
_FILL = frozenset("呀哦哟哎啊欸呃喵呐哇啦嗯呢诶唔哈喔嘿嘛哼唉儿噢咯喽吧")


@dataclass(frozen=True)
class Reading:
    start: float
    stop: float
    line: str
    heard: dict[str, str]  # recogniser family -> a transcript of this same span


@dataclass(frozen=True)
class Occurrence:
    index: int
    offset: int
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class Contrast:
    original: str
    alternative: str
    members: tuple[Occurrence, ...]


def _candidates(a, b):
    if not a or not b or abs(len(a) - len(b)) > 4:
        return
    for op in differences(a, b):
        x, y, z = op.start, op.stop, op.replacement
        if x == y or not z or max(y - x, len(z)) > 4:
            continue
        if set(z + a[x:y]).issubset(_FILL):
            continue
        spans = [(x, y, z)]
        if min(y - x, len(z)) == 1:
            spans = []
            if x > 0:
                spans.append((x - 1, y, a[x - 1] + z))
            if y < len(a):
                spans.append((x, y + 1, z + a[y]))
        for lo, hi, new in spans:
            old = a[lo:hi]
            if (_HAN.fullmatch(old) and _HAN.fullmatch(new) and old != new
                    and not set(old) <= _FILL and not set(new) <= _FILL
                    and new in b and old not in b and new not in a):
                yield old, new, lo


def mask_context(text: str, variants: set[str]) -> str:
    """Hide every possible answer in context, including across punctuation.

    Aligned offsets retain the surrounding punctuation and other words. We
    also hide overlapping alternatives so that a repeated answer cannot be
    inferred from a visible suffix. One opaque marker leaks no token length.
    """
    a = letters(text)
    slots = [i for i, c in enumerate(text) if letters(c)]
    if len(slots) != len(a):
        raise ValueError("Unsupported transcript normalization")
    intervals = []
    for item in variants:
        candidate = letters(item)
        if not candidate:
            raise ValueError("Empty alternative")
        i = a.find(candidate)
        while i != -1:
            intervals.append((slots[i], slots[i+len(candidate)-1]+1))
            i = a.find(candidate, i+1)
    parts = []
    end = 0
    for start, stop in sorted(intervals):
        if start >= end:
            parts.extend((text[end:start], "□"))
        end = max(end, stop)
    return "".join([*parts, text[end:]])


def repeated(readings: list[Reading], *, max_gap=35., margin=5.) -> list[Contrast]:
    """Return local contrasts observed in at least two distinct speech intervals.

    Uncorroborated neighbours are listed with empty evidence, never counted as
    a second witness. Repetition within a single ASR response isn't evidence.
    """
    if not math.isfinite(max_gap) or not math.isfinite(margin) or max_gap <= 0 or margin < 0:
        raise ValueError("Invalid neighbourhood")
    evidence = defaultdict(lambda: defaultdict(set))
    forms = []
    for idx, item in enumerate(readings):
        if (not 0 <= item.start < item.stop or not math.isfinite(item.stop)
                or idx and item.start < readings[idx-1].stop):
            raise ValueError("Use chronologically ordered non-overlapping audio intervals")
        a = letters(item.line)
        forms.append(a)
        for family, heard in sorted(item.heard.items()):
            if not family:
                raise ValueError("Missing source family")
            for old, new, pos in _candidates(a, letters(heard)):
                if a.find(old) == a.rfind(old) == pos:
                    evidence[old, new][idx].add(family)
    result = []
    for (old, new), words in sorted(evidence.items()):
        runs = []
        for i in sorted(words):
            if not runs or readings[i].start - readings[runs[-1][-1]].stop > max_gap:
                runs.append([])
            runs[-1].append(i)
        for ids in runs:
            if len(ids) < 2:
                continue
            first, last = readings[ids[0]].start, readings[ids[-1]].stop
            found = []
            for j, base in enumerate(forms):
                if readings[j].stop < first - margin or readings[j].start > last + margin:
                    continue
                pos = base.find(old)
                if pos < 0 or pos != base.rfind(old) or new in base:
                    continue
                patch = render(readings[j].line, Edit(pos, pos + len(old), new))
                if patch is None:
                    continue
                found.append(Occurrence(j, pos, tuple(sorted(words.get(j, ())))))
            if sum(bool(q.evidence) for q in found) >= 2:
                result.append(Contrast(old, new, tuple(found)))
    return result


def supported(
    cluster: Contrast, scores: dict[int, float], votes: dict[int, tuple[str, str]],
    *, minimum: float = .45,
) -> tuple[int, ...]:
    """Require acoustic agreement across events AND two consistent semantic decisions.

    Decisions are per utterance, with swapped presentation order. Strong contrary
    acoustic evidence or an unresolved meaning blocks that occurrence even if every
    neighbouring instance supports the alternative. Never overwrite a transcript.
    """
    if not math.isfinite(minimum) or minimum < 0:
        raise ValueError("Invalid evidence threshold")
    ok = (cluster.alternative, cluster.alternative)
    candidates = [m for m in cluster.members if votes.get(m.index) == ok
                  and math.isfinite(scores.get(m.index, math.nan))]
    seen = [m.index for m in candidates if m.evidence]
    if len(set(seen)) < 2 or median(scores[i] for i in seen) < minimum:
        return ()
    if sum(scores[i] >= minimum for i in seen) < 2:
        return ()
    return tuple(m.index for m in candidates if scores[m.index] >= 0
                 or (len(seen) >= 3 and scores[m.index] >= -.35))
