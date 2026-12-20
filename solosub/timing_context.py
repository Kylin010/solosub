"""Let an aligner account for clearly audible passages omitted from display.

If several transcripts include the same long speech between two foreground
anchors, align those sounds too. Only the timestamps of the original script
are returned. A visible character is never added, dropped, or rewritten.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from difflib import SequenceMatcher

from .captions import align_chars, letters


@dataclass(frozen=True)
class TimingText:
    text: str
    visible: tuple[int, ...] | None = None

    def extract(self, original, words, seconds):
        if self.visible is None:
            return align_chars(original, words, seconds)
        normalized = letters(self.text)
        if "".join(normalized[i] for i in self.visible) != letters(original):
            raise ValueError("对齐草稿与显示文字不一致。")
        starts, ends, info = align_chars(self.text, words, seconds)
        return (
            [starts[i] for i in self.visible],
            [ends[i] for i in self.visible],
            info,
        )


def _gaps(target, reference):
    spans = SequenceMatcher(
        None, target, reference, autojunk=False
    ).get_matching_blocks()
    for left, right in itertools.pairwise(spans):
        if not right.size or left.size < 3:
            continue
        # Allow one differently written syllable immediately before the gap.
        # Its original timestamp belongs to the visible line.
        gap = right.a - (left.a + left.size)
        if gap not in (0, 1):
            continue
        extra = reference[left.b + left.size + gap : right.b]
        if len(extra) < 6 or extra in target or len(set(extra)) < 6:
            continue
        if not 3 <= right.a < len(target) - 2:
            continue
        yield right.a, extra, left.size, right.size, gap


def prepare(script, drafts):
    """Require corroboration for short anchors. Do not insert leading or trailing speech."""
    target = letters(script)
    if len(target) < 8:
        return TimingText(script)
    inputs = list(dict.fromkeys(letters(v) for v in drafts if isinstance(v, str)))
    longer = [s for s in inputs if len(s) >= len(target) + 6]
    proposals = {}
    for line in longer:
        for offset, extra, left, right, gap in _gaps(target, line):
            # A consecutive substring corroborates both the speech and its order.
            support = sum(extra in second for second in inputs if second != line)
            if len(extra) < 10 and (not support or min(left, right) < 3 or gap):
                continue
            if not support and (min(left, right) < 4 or gap or len(extra) < 14):
                continue
            if not right or (right < 2 and left < 4):
                continue
            strength = (support, not gap, left + right, len(extra))
            if offset not in proposals or strength > proposals[offset][0]:
                proposals[offset] = (strength, extra)
    picked = {}
    for offset, (strength, extra) in sorted(
        proposals.items(), key=lambda item: item[1][0], reverse=True
    ):
        if any(
            abs(offset - p) < 3 or text in extra or extra in text
            for p, text in picked.items()
        ):
            continue
        picked[offset] = extra
    if (
        not picked
        or len(target) + sum(len(extra) for extra in picked.values())
        > max(map(len, inputs)) + 3
    ):
        return TimingText(script)
    aligned = []
    mapping = []
    for pos, char in enumerate(target):
        if pos in picked:
            aligned.extend(picked[pos])
        mapping.append(len(aligned))
        aligned.append(char)
    return TimingText("".join(aligned), tuple(mapping))
