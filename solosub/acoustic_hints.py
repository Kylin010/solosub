"""Filter a trusted, work-specific vocabulary with a rough timed audio draft.

No reference transcript, OCR, or automatic text substitution. A word with an
acoustic hint can still be wrong; only a listener may decide to use it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

from .captions import letters


@dataclass(frozen=True)
class CueHint:
    term: str
    second: float
    evidence: str


@lru_cache(maxsize=3072)
def _sounds(value):
    from pypinyin import lazy_pinyin

    # Separate adjacent Latin letters and digits before comparing spans.
    tokens = lazy_pinyin(value, errors=lambda segment: list(segment))
    return tuple(tokens) if len(tokens) == len(value) else tuple(value)


def _windows(words, pause):
    seq = []
    last = None
    for w in words:
        clean = letters(w.get("text", ""))
        current = float(w["start"])
        end = float(w["end"])
        if not clean or not (
            math.isfinite(current) and math.isfinite(end) and 0 <= current < end
        ):
            continue
        if last is not None and (current - last > pause or current < last - 0.3):
            if seq:
                yield seq
            seq = []
        seconds = (end - current) / len(clean)
        seq.extend((c, current + seconds * i) for i, c in enumerate(clean))
        last = end
    if seq:
        yield seq


def retrieve(words, terms, *, limit=8, pause=0.65):
    """Require local evidence. Never force a fixed number of vocabulary hints."""
    if limit < 0 or not math.isfinite(pause) or pause < 0:
        raise ValueError("词表上限和语音间隔应为非负数。")
    if not limit:
        return []
    vocabulary = {}
    for raw in terms:
        if not isinstance(raw, str):
            raise TypeError("词条须为文字。")
        term = raw.strip()
        if not re.fullmatch(r"[\w· .+\-]{2,36}", term):
            continue
        key = letters(term)
        if 2 <= len(key) <= 20:
            vocabulary.setdefault(key, term)
    matches = {}
    for block in _windows(words, pause):
        text = "".join(c for c, _ in block)
        phones = _sounds(text)
        for key, term in vocabulary.items():
            n = len(key)
            is_han = bool(re.fullmatch(r"[\u3400-\u9fff]+", key))
            pron = _sounds(key)
            for i in range(len(text) - n + 1):
                chunk = text[i : i + n]
                if chunk == key:
                    if key.isascii() and (
                        i > 0
                        and text[i - 1].isascii()
                        or i + n < len(text)
                        and text[i + n].isascii()
                    ):
                        continue
                    strength = 3
                elif is_han and re.fullmatch(r"[\u3400-\u9fff]+", chunk):
                    sequence = phones[i : i + n]
                    if sequence == pron:
                        strength = 2
                    elif n >= 4 and sum(x != y for x, y in zip(sequence, pron)) == 1:
                        strength = 1
                    else:
                        continue
                else:
                    continue
                ts = block[i][1]
                quality = (strength, n, -ts)
                if key not in matches or quality > matches[key][0]:
                    hints = {3: "同字", 2: "同音候选", 1: "局部近音候选"}
                    matches[key] = (
                        quality,
                        CueHint(term, round(ts, 2), hints[strength]),
                    )
                if strength == 3:
                    break
    # Prefer a longer nested name when both matches belong to the same utterance.
    full = sorted(matches.items(), key=lambda p: p[1][0], reverse=True)
    out = []
    for key, (_, hit) in full:
        if any(
            key in letters(row.term) and abs(row.second - hit.second) < 1.8
            for row in out
        ):
            continue
        out.append(hit)
        if len(out) == limit:
            break
    return sorted(out, key=lambda v: v.second)
