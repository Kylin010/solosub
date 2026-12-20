"""Review a frozen transcript using a scoped, previously verified vocabulary.

The caller approves the spelling and evidence and marks ambiguous homophones
with local context requirements. No model-written sentence is ever spliced in.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlsplit

from .webcheck import BLOCKED, HOST, TERM, belongs


@dataclass(frozen=True)
class TermSlot:
    """A caller-selected span. The model can refer to the ID, never set offsets."""

    number: int
    cue: int
    offset: int
    original: str


@dataclass(frozen=True)
class TermDecision:
    slot: TermSlot
    action: str
    term: str
    note: str


@dataclass(frozen=True)
class TermConflict:
    slot: TermSlot
    # Each source identifies a draft or a recording-specific re-listening.
    evidence: tuple[tuple[str, str], ...]


def find_term_conflicts(cues, families, other_drafts):
    """Collect time-local alternative readings, including already valid words.

    A family groups possible mentions of the same entity. It has no preferred
    spelling. Never apply its members as unconditional search and replace.
    """
    alternatives = defaultdict(set)
    for family in families:
        group = {w for w in family if TERM.fullmatch(w)}
        for term in group:
            alternatives[term].update(group - {term})
    keys = sorted((t for t in alternatives if alternatives[t]), key=lambda t: (-len(t), t))
    if not keys:
        return []
    match = re.compile("|".join(re.escape(k) for k in keys))
    sources = {
        name: [(a, b, set(match.findall(t.replace("\n", "")))) for a, b, t in rows]
        for name, rows in other_drafts.items()
    }
    results = []
    for index, (a, b, text) in enumerate(cues):
        for m in match.finditer(text):
            original = m[0]
            evidence = set()
            for name, readings in sources.items():
                for lo, hi, terms in readings:
                    # Allow unequal segment lengths, but not merely adjacent speech.
                    if min(b, hi) - max(a, lo) <= 0.5 * min(hi - lo, b - a):
                        continue
                    for term in alternatives[original] & terms:
                        evidence.add((name, term))
            if evidence:
                slot = TermSlot(len(results) + 1, index, m.start(), original)
                results.append(TermConflict(slot, tuple(sorted(evidence))))
    return results


def apply_model_decisions(cues, slots, reply):
    """Apply a complete set of local decisions to the exact original spans.

    No pronunciation, majority vote or glossary preference overrides the judge.
    The 4 reply fields are ID, 改/留/疑, final term, and a short evidence note.
    Reject malformed responses atomically so the caller can keep the draft.
    """
    cues = list(cues)
    index = {}
    spans = defaultdict(list)
    for slot in slots:
        if slot.number < 1 or slot.number in index:
            raise ValueError("候选编号重复或无效")
        if not 0 <= slot.cue < len(cues) or slot.offset < 0:
            raise ValueError("候选位置越界")
        if not slot.original or "\n" in slot.original or not cues[slot.cue][2].startswith(
            slot.original, slot.offset
        ):
            raise ValueError("底稿已变化或候选跨行")
        spans[slot.cue].append(slot)
        index[slot.number] = slot
    decisions = {}
    for line in reply.splitlines():
        if not line.strip():
            continue
        fields = [s.strip() for s in re.split("[｜|]", line)]
        if len(fields) != 4 or not re.fullmatch("[1-9][0-9]{0,7}", fields[0]):
            raise ValueError("专名裁决格式无效")
        number = int(fields[0])
        if number not in index or number in decisions:
            raise ValueError("裁决编号重复或未授权")
        _, action, term, note = fields
        slot = index[number]
        if action not in {"改", "留", "疑"} or not note or len(note) > 160:
            raise ValueError("决策或说明无效")
        if (term != slot.original) != (action == "改"):
            raise ValueError("只有明确采纳的词可以替换")
        if action == "改" and (
            not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 ·'’-]{0,23}", term)
            or len(term) > len(slot.original) + 5
        ):
            raise ValueError("替换范围超出短词")
        decisions[number] = TermDecision(slot, action, term, note)
    if decisions.keys() != index.keys():
        raise ValueError("模型未返回全部裁决")
    result = [list(cue) for cue in cues]
    for i, batch in spans.items():
        text = cues[i][2]
        limit = len(text)
        for slot in sorted(batch, key=lambda s: -s.offset):
            end = slot.offset + len(slot.original)
            if end > limit:
                raise ValueError("专名候选相互重叠")
            text = text[:slot.offset] + decisions[slot.number].term + text[end:]
            limit = slot.offset
        result[i][2] = text
    return result, [decisions[k] for k in index]


@dataclass(frozen=True)
class Spelling:
    heard: str
    canonical: str
    source: str
    context: tuple[str, ...] = ()
    detail: str = ""
    require_relisten: bool = False


@dataclass(frozen=True)
class Finding:
    cue: int
    offset: int
    spelling: Spelling
    status: str


def _valid_source(url, verified_urls):
    if url not in verified_urls:
        return False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").rstrip(".")
    return (
        parsed.scheme == "https"
        and not parsed.username
        and not parsed.password
        and HOST.fullmatch(host)
        and not belongs(host, BLOCKED)
    )


def apply_spellings(
    cues, vocabulary, verified_urls, *, radius=14.0, confirmed_pairs=(), hearings=None,
):
    """Apply non-conflicting, literal spans in one pass. Keep all other text and times.

    Evidence must be independently collected. Explicit listener confirmations
    require an exact pair and an empty URL and stay separate from web sources.
    A longer match takes precedence. Never join lines to manufacture a match.
    For readings that depend on the speaker, at least two distinct provider
    families must repeat the proposed phrase in this part of the recording.
    If a listener also heard the original, keep the wording for review.
    """
    if radius < 0:
        raise ValueError("上下文距离不得为负。")
    cues = list(cues)
    approved = set(verified_urls)
    confirmed = set(confirmed_pairs)
    listeners = {name: tuple(rows) for name, rows in (hearings or {}).items()}
    rules = defaultdict(list)
    for item in vocabulary:
        if (
            not TERM.fullmatch(item.heard)
            or not TERM.fullmatch(item.canonical)
            or item.heard == item.canonical
            or any(not s or not s.strip() for s in item.context)
        ):
            raise ValueError("只允许短词和非空的上下文提示。")
        local = not item.source and (item.heard, item.canonical) in confirmed
        if not local and not _valid_source(item.source, approved):
            raise ValueError("拼写未关联到已核实的图文来源。")
        rules[item.heard].append(item)
    keys = sorted(rules, key=lambda k: (-len(k), k))
    pattern = re.compile("|".join(re.escape(k) for k in keys)) if keys else None
    report = []
    result = []
    left = right = 0
    for i, (a, b, text) in enumerate(cues):
        if a >= b or (i and a < cues[i - 1][1]):
            raise ValueError("输入的字幕时间必须递增且不重叠。")
        if not pattern:
            result.append([a, b, text])
            continue
        while left < i and cues[left][1] < a - radius:
            left += 1
        while right < len(cues) and cues[right][0] <= b + radius:
            right += 1
        original = "\n".join(row[2] for row in cues[left:right])

        def select(match):
            choices = rules[match[0]]
            candidates = [
                item for item in choices
                if not item.context or any(hint in original for hint in item.context)
            ]
            grounded = []
            disputed = False
            for item in candidates:
                if not item.require_relisten:
                    continue
                votes = 0
                old = False
                for rows in listeners.values():
                    local = [
                        transcript for lo, hi, transcript in rows
                        if lo <= (a + b) / 2 < hi
                    ]
                    votes += any(item.canonical in t for t in local)
                    old |= any(item.heard in t.replace(item.canonical, "") for t in local)
                if votes >= 2:
                    disputed |= old
                    grounded.append(item)
            eligible = grounded or [
                item for item in candidates if not item.require_relisten
            ]
            if not eligible:
                report.append(Finding(i, match.start(), choices[0], "context"))
                return match[0]
            if disputed or len({item.canonical for item in eligible}) != 1:
                report.append(Finding(i, match.start(), eligible[0], "conflict"))
                return match[0]
            item = eligible[0]
            report.append(Finding(i, match.start(), item, "accepted"))
            return item.canonical

        result.append([a, b, pattern.sub(select, text)])
    return result, report
