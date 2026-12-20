"""Propose localized variants of a timed utterance from other native hearings.

Nothing is changed automatically. Every candidate retains provenance and requires
a subsequent choice with acoustic and contextual evidence. The base text belongs
to one short, independently timed speech interval.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz.distance import Levenshtein

from .captions import letters


@dataclass(frozen=True, order=True)
class Edit:
    start: int
    stop: int
    replacement: str


@dataclass(frozen=True)
class Option:
    edit: Edit
    text: str
    witnesses: tuple[str, ...]
    families: tuple[str, ...]


_HAN = re.compile(r"[\u3400-\u9fff]*\Z")


def differences(base: str, candidate: str) -> tuple[Edit, ...]:
    """Merge consecutive replacements/deletions into one indivisible edit."""
    a = letters(base)
    b = letters(candidate)
    if not a or not b or a == b:
        return ()
    result = []
    i = j = 0
    for op, left, right, lo, hi in Levenshtein.opcodes(a, b):
        if op == "equal":
            if left > i or lo > j:
                result.append(Edit(i, left, b[j:lo]))
            i, j = right, hi
    if i < len(a) or j < len(b):
        result.append(Edit(i, len(a), b[j:]))
    return tuple(result)


def render(base: str, edit: Edit) -> str | None:
    """Patch one span, retaining all surrounding punctuation and key names.

    Do not remove punctuation inside a span, divide a Latin key/number, or
    insert into an ambiguous gap between sentences.
    """
    a = letters(base)
    if not 0 <= edit.start <= edit.stop <= len(a) or not a:
        return None
    if not _HAN.fullmatch(edit.replacement):
        return None
    if not _HAN.fullmatch(a[edit.start : edit.stop]):
        return None
    positions = [i for i, ch in enumerate(base) if letters(ch)]
    if len(positions) != len(a):
        return None
    if edit.start == edit.stop:
        if not edit.replacement:
            return None
        at = edit.start
        if 0 < at < len(a):
            if positions[at - 1] + 1 != positions[at]:
                return None
            if a[at - 1].isascii() and a[at].isascii():
                return None
        left = right = positions[at] if at < len(a) else positions[-1] + 1
    else:
        left, right = positions[edit.start], positions[edit.stop - 1] + 1
        if right - left != edit.stop - edit.start:
            return None
        if not edit.replacement and (
            left > 0
            and not letters(base[left - 1])
            or right < len(base)
            and not letters(base[right])
            and (not left or not letters(base[left - 1]))
        ):
            return None
    result = base[:left] + edit.replacement + base[right:]
    expected = a[: edit.start] + edit.replacement + a[edit.stop :]
    if not expected or letters(result) != expected:
        return None
    return result


def options(
    base: str,
    hypotheses: dict[str, str],
    families: dict[str, str],
    *,
    limit: int = 3,
    adjacent_support: bool = False,
) -> list[Option]:
    """Give alternatives for one changed run at a time.

    Two prompts of one model can be two witnesses but only one family.
    """
    if set(hypotheses) != set(families):
        raise ValueError("各听稿需注明模型来源。")
    if limit < 1 or limit > 12:
        raise ValueError("局部改动长度不合法。")
    a = letters(base)
    if not a:
        return []
    evidence: dict[Edit, set[str]] = {}
    aligned = {}
    for source, text in sorted(hypotheses.items()):
        b = letters(text)
        if not b or not families[source] or len(b) > len(a) + 5:
            continue
        if len(a) > 5 and Levenshtein.normalized_similarity(a, b) < 0.44:
            continue
        aligned[source] = differences(a, b)
        for edit in aligned[source]:
            if max(edit.stop - edit.start, len(edit.replacement)) > limit:
                continue
            evidence.setdefault(edit, set()).add(source)
    result = []
    for edit, support in sorted(evidence.items()):
        proposed = render(base, edit)
        if not proposed:
            continue
        if adjacent_support and edit.replacement and edit.stop > edit.start:
            # A longer adjacent correction may swallow the same term in the
            # edit script ("砖再" vs "砖然后"). Anchor on the unchanged side.
            left = a[max(0, edit.start - 3) : edit.start]
            right = a[edit.stop : edit.stop + 3]
            for source, changes in aligned.items():
                if source in support:
                    continue
                text = letters(hypotheses[source])
                for span in changes:
                    if (
                        span.start == edit.start
                        and span.stop > edit.stop
                        and span.replacement.startswith(edit.replacement)
                        and len(left) >= 2
                        and text.count(left + edit.replacement) == 1
                    ):
                        support.add(source)
                    if (
                        span.stop == edit.stop
                        and span.start < edit.start
                        and span.replacement.endswith(edit.replacement)
                        and len(right) >= 2
                        and text.count(edit.replacement + right) == 1
                    ):
                        support.add(source)
        families_present = {families[s] for s in support}
        result.append(
            Option(
                edit, proposed, tuple(sorted(support)), tuple(sorted(families_present))
            )
        )
    return result
