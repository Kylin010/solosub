"""Combine aligned punctuation hints with the original speech transcript.

Display marks and timing signals need not agree. A comma can help readers
without creating a reason to restart the subtitle layout.
"""
from __future__ import annotations

from collections import Counter
import re

from .captions import atoms


_MARK = re.compile(r"[，。；、：？！…,.!?:;]+$")
_SLOT = re.compile(r"[^\W_][，。；、：？！…,.!?:;]*")
_PARTICLES = frozenset("呢嘛哦啊吧呀啦哈呐")


def _spoken(text):
    return "".join(c for c in text if c.isalnum())


def _slots(text):
    """Map exact character positions to (normalized clock index, mark).

    Only whole tokens are editable, so decimals and Latin words stay intact.
    The display index and the clock index can differ after normalization.
    """
    clock = index = 0
    result = {}
    for raw, body in atoms(text):
        clock += len(body)
        index += len(_spoken(raw))
        stem = _MARK.sub("", raw)
        if stem and stem[-1].isalnum():
            result[index] = (clock, raw[len(stem):])
    return result, clock


def _apply(script, changes):
    if not changes:
        return script
    # Edit punctuation spans in place, preserving source spacing and quotes.
    slots = enumerate(_SLOT.finditer(script), 1)
    out, last = [], 0
    for pos, match in slots:
        if pos in changes:
            out.extend((script[last:match.start() + 1], changes[pos]))
            last = match.end()
    return "".join(out) + script[last:]


def choose(script, starts, ends, punctuated, proposed_flow):
    """Return display text, timing text and an auditable selection reason."""
    source, size = _slots(script)
    if size != len(starts) or size != len(ends):
        raise ValueError("正文和时间轴的字数不同")
    words = _spoken(script)
    if not words or any(_spoken(s) != words for s in (punctuated, proposed_flow)):
        return script, script, "unchanged"
    hints, _ = _slots(punctuated)
    flow, _ = _slots(proposed_flow)
    marked = {i for i, (_, mark) in source.items() if mark}
    additions = {i for i, (_, mark) in hints.items() if mark and i in source and i not in marked}
    ordinary = sum(words[i - 1] not in _PARTICLES for i in additions)
    # Rebuild genuinely under-punctuated speech. A surge almost entirely
    # confined to particles can also be a model inserting commas mechanically.
    sparse = len(marked) * 20 < size
    broad = (
        len(additions) >= 4
        and 4 * len(additions) >= len(marked)
        and 4 * ordinary >= len(additions)
    )
    restore = sparse or broad
    skipped = Counter(words[i - 1] for i in source if i not in marked and i not in additions)
    added = Counter(words[i - 1] for i in additions)
    display, timing = {}, {}
    for i, (clock, old) in source.items():
        new = hints.get(i, (0, ""))[1]
        if not new or old == new or "？" in old or "?" in old:
            continue
        gap = starts[clock] - ends[clock - 1] if 0 < clock < size else 0
        right = words[i:i + 2]
        repeated = len(right) == 2 and right in words[max(0, i - 4):i]
        particle = words[i - 1]
        # If most currently unmarked particles acquire a comma, the model
        # isn't distinguishing the tight and the parenthetical readings.
        selective = particle in _PARTICLES and 4 * skipped[particle] >= added[particle]
        comma = not old and new == "，" and (repeated or selective)
        if restore or "？" in new or comma:
            display[i] = new
            if restore or (not old and "？" in new and gap >= .28):
                if flow.get(i, (0, ""))[1] == new:
                    timing[i] = new
    strategy = "restore" if restore else "selective" if display else "unchanged"
    return _apply(script, display), _apply(script, timing), strategy
