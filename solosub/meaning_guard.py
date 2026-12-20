"""Conservative checks before adopting word edits. No correction is applied by lookup."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from pypinyin import Style, lazy_pinyin
from rapidfuzz.distance import Levenshtein as LD

from .captions import letters
from .feedback import controls
from .speaker_choice import SpeakerCandidates, choose_speaker


@dataclass(frozen=True)
class Facts:
    names: tuple[str, ...]
    keys: tuple[str, ...]
    quantities: tuple[str, ...]
    actions: tuple[str, ...]
    polarity: tuple[str, ...]


@dataclass(frozen=True)
class TermHint:
    start: int
    end: int
    observed: str
    alternative: str
    source: str
    support: int


@dataclass(frozen=True)
class TermQuestion:
    start: int
    end: int
    original: str
    masked: str
    choices: tuple[str, ...]


@dataclass(frozen=True)
class MergeRisk:
    """A reason to keep the original reading or ask a human. Never a rewrite."""

    confirmed_losses: tuple[str, ...]
    confirmed_by: tuple[str, ...]
    unanimous_original: bool
    proposed_by: tuple[str, ...]


@dataclass(frozen=True)
class ReadingChoice:
    """A pre-checked candidate and the exact unmodified utterance it was heard against."""

    source: str
    text: str


def choose_once(
    source: str,
    main: ReadingChoice,
    name: ReadingChoice | None,
    terms,
    clear_readings: dict[str, str],
    *,
    speaker: SpeakerCandidates | None = None,
) -> tuple[str, str, MergeRisk]:
    """Select one whole reading, never patch an already revised sentence.

    Both candidates must have passed their own voice and context checks. A
    name-only candidate can replace a no-op main decision but cannot cause
    a second modification. A term that the clear native listeners agree on
    cannot be dropped just because a shorter reading got a higher score.
    """
    if (main.source != source or (name is not None and name.source != source)
            or (speaker is not None and speaker.source != source)):
        raise ValueError("候选来自不同版本，不能连改。")
    terms = tuple(terms)
    selected, route = main.text, "main"
    if name is not None and letters(selected) == letters(source):
        selected, route = name.text, "name"
    if not letters(selected) and letters(source):
        selected, route = source, "empty"
    if speaker is not None:
        picked, evidence = choose_speaker(
            source, selected, speaker.name, speaker.candidates, strength=speaker.strength,
            strong=speaker.strong, minimum=speaker.minimum, terms=terms,
        )
        if picked != selected:
            selected, route = picked, "speaker."+evidence
    risk = merge_risk(source, selected, terms, clear_readings)
    if risk.confirmed_losses:
        return source, "confirmed_term", risk
    return selected, route, risk


def merge_risk(before: str, proposed: str, terms, clear_readings: dict[str, str]) -> MergeRisk:
    """Compare the original and one proposal using clear, time-matched native re-listens.

    The caller supplies one answer per *independent audio model family*, never
    text votes, repeated prompts of the same recogniser or an acoustic ranking.
    Empty, failed and uncertain responses carry no vote. Check each registered
    term separately: different endings and punctuation are not a contradiction.
    """
    lex = tuple(terms)
    if any(not isinstance(k, str) or not k.strip() for k in clear_readings):
        raise ValueError("复听来源缺少模型名称。")
    if len({k.strip().casefold() for k in clear_readings}) != len(clear_readings):
        raise ValueError("同一模型只能提供一次复听。")
    prior, new = letters(before), letters(proposed)
    reads = {k: letters(s) for k, s in clear_readings.items() if s and letters(s)}
    original = tuple(sorted(k for k, s in reads.items() if s == prior))
    supported = tuple(sorted(k for k, s in reads.items() if s == new))
    confirmed, families = [], set()
    if new != prior:
        # Count repeated mentions. Longer lexicon entries can contain shorter ones.
        for term in sorted({letters(t) for t in lex if letters(t)}):
            count = new.count(term)
            if prior.count(term) <= count:
                continue
            keep = {k for k, s in reads.items() if s.count(term) > count}
            if len(keep) >= 2 and len(keep) == len(reads):
                confirmed.append(term)
                families.update(keep)
    return MergeRisk(tuple(confirmed), tuple(sorted(families)),
                     bool(new != prior and len(original) >= 2 and len(original) == len(reads)),
                     supported)


def group_questions(sentence: str, proposals: list[TermHint]) -> list[TermQuestion]:
    """Ask about every span and compare all rival spellings without anchoring on the draft."""
    text = letters(sentence)
    spans = defaultdict(set)
    for p in proposals:
        if (
            not 0 <= p.start < p.end <= len(text)
            or text[p.start:p.end] != letters(p.observed)
            or not letters(p.alternative)
        ):
            raise ValueError("专名候选与实际字幕位置不符。")
        spans[p.start, p.end].update([text[p.start:p.end], p.alternative])
    return [
        TermQuestion(
            start=a, end=b, original=text[a:b],
            masked=text[:a] + "【缺词】" + text[b:],
            choices=tuple(sorted(choices)),
        )
        for (a,b), choices in sorted(spans.items())
        if len(choices)>1
    ]


_KEY = r"(?:[LR]\s*[123一二三BT]|Z[LR]|[ABXY])"
_PLUS = re.compile(
    rf"(?<![a-zA-Z0-9])({_KEY})\s*\+\s*(?={_KEY}(?![a-zA-Z0-9]))", re.IGNORECASE
)
_NUMBER = re.compile(
    r"(?<![a-zA-Z0-9])(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)(?:%|次|层|个|格|秒|分钟|小时|天|年|块|元|步|米|级|点)?"
)
_ACTION = re.compile(
    r"长按|按住|按下|松开|连按|双击|单击|长摁|向左|向右|往左|往右|向上|向下|前进|后退|跳跃|起跳|翻滚|冲刺|打开|关闭|丢弃|捡起|放下|取消|返回|拿走|取回|锁定|切换|按"
)
# Parse lexical uses on the original text, before removing punctuation.
# "特别喜欢" and "独特，别动" must not produce the same polarity cues.
_NEG = re.compile(r"(?:特别|区别|分别|性别|级别|类别|判别|识别|个别|鉴别|告别|离别|道别|差别|辨别|组别|派别|别墅|别名|别人|别的)|(?P<negative>不用|不要|不能|没有|没法|不必|别|没|不|无|禁止|勿)")
_UNITS = "零一二三四五六七八九"
_INTS = re.compile(r"(?<![0-9A-Za-z.])([1-9][0-9]{1,3})(?![0-9A-Za-z.年])")


def spoken_keys(text):
    """Only render a literal plus between two distinct controller key tokens."""
    return _PLUS.sub(r"\1加", unicodedata.normalize("NFKC", text))


def number_forms(text):
    """Plausible ways to read a displayed count. No changes to years, identifiers or decimals."""
    text = spoken_keys(text)
    groups = list(_INTS.finditer(text))
    variants = {text}
    for m in reversed(groups[:4]):
        digits = m.group(1)
        units = "千百十个"[4 - len(digits) :]
        out = ""
        pending = False
        for i, (d, unit) in enumerate(zip(digits, units, strict=True)):
            if d == "0":
                pending = bool(out)
                continue
            if pending:
                out += "零"
                pending = False
            if not (i == 0 and d == "1" and unit == "十"):
                out += _UNITS[int(d)]
            if unit != "个":
                out += unit
        reads = {out}
        if len(digits) >= 3 and digits[1] != "0" and set(digits[2:]) == {"0"}:
            reads.add(out[:-1])
        if out.startswith(("二百", "二千")):
            reads.add("两" + out[1:])
        variants |= {t[: m.start()] + w + t[m.end() :] for t in variants for w in reads}
    return tuple(sorted(variants))


def facts(text, terms=()):
    s = spoken_keys(text)
    x = letters(s)
    keys = tuple(controls(s))
    lex = sorted({letters(t) for t in terms if letters(t)}, key=lambda s: (-len(s), s))
    names = tuple(re.findall("|".join(map(re.escape, lex)), x)) if lex else ()
    q = _NUMBER.findall(s)
    return Facts(
        names, keys, tuple(q), tuple(_ACTION.findall(x)),
        tuple(m["negative"] for m in _NEG.finditer(s) if m["negative"])
    )


def changes(before, after, terms=()):
    a, b = facts(before, terms), facts(after, terms)
    return tuple(
        k
        for k in ("names", "keys", "quantities", "actions", "polarity")
        if getattr(a, k) != getattr(b, k)
    )


@lru_cache(maxsize=4096)
def sounds(s):
    return tuple(lazy_pinyin(s, errors=lambda t: list(t)))


@lru_cache(maxsize=4096)
def tone_sounds(text):
    return tuple(
        lazy_pinyin(
            letters(text),
            style=Style.TONE3,
            neutral_tone_with_five=True,
            errors=lambda s: list(s),
        )
    )


def term_route(before, after, terms):
    """A true homophone needs context. A changed syllable also needs re-listening."""
    if letters(before) == letters(after):
        return "same"
    if "names" not in changes(before, after, terms):
        return "ordinary"
    if tone_sounds(before) == tone_sounds(after):
        return "name_context"
    return "name_audio_and_context"


def learn_confusions(rows, terms, *, exclude=()):
    """Count distinct older recordings supporting each possible mishearing.

    Rows contain source identifier, previous ASR, approved transcript.
    No original sentences or timestamps are retained in this map.
    """
    blocked = set(exclude)
    vocab = sorted({letters(t) for t in terms if 2 <= len(letters(t)) <= 14})
    history = defaultdict(set)
    for source, raw, label in rows:
        if not source or source in blocked:
            raise ValueError("训练录音与待测素材重复，或缺少来源。")
        a, b = letters(raw), letters(label)
        if not a or not b or len(a) > 200 or len(b) > 200:
            continue
        boundaries = {0: 0, len(b): len(a)}
        for op, i, j, u, v in LD.opcodes(b, a):
            if op == "equal":
                for n in range(j - i + 1):
                    boundaries[i + n] = u + n
            elif op == "replace":
                boundaries.setdefault(i, u)
                boundaries.setdefault(j, v)
        for term in vocab:
            if term not in b or term in a:
                continue
            for match in re.finditer(re.escape(term), b):
                l, r = match.span()
                if l not in boundaries or r not in boundaries:
                    continue
                rival = a[boundaries[l] : boundaries[r]]
                if (
                    not 2 <= len(rival) <= len(term) + 1
                    or abs(len(rival) - len(term)) > 1
                ):
                    continue
                if LD.distance(sounds(rival), sounds(term)) > max(1, len(term) - 1):
                    continue
                history[rival, term].add(source)
    return {(wrong, term): len(keys) for (wrong, term), keys in history.items()}


def propose(text, terms, confusions=None):
    """Find local names even if all raw transcribers agreed. Return hints only."""
    x = letters(text)
    found = {}
    if not x:
        return []
    candidates = {letters(t) for t in terms if 2 <= len(letters(t)) <= 14}
    for term in candidates:
        if not re.fullmatch("[一-龥]+", term):
            continue
        n = len(term)
        for i in range(len(x) - n + 1):
            v = x[i : i + n]
            if v == term or not re.fullmatch("[一-龥]+", v):
                continue
            if sounds(v) == sounds(term):
                reason = "homophone"
            elif n >= 3 and LD.distance(sounds(v), sounds(term)) == 1:
                reason = "near"
            else:
                continue
            found[i, i + n, term] = TermHint(i, i + n, v, term, reason, 0)
    for (old, term), n in (confusions or {}).items():
        if term not in candidates or not old or old == term or n <= 0:
            continue
        if n < 2 and sounds(old) != sounds(term):
            continue
        for m in re.finditer(re.escape(old), x):
            i, j = m.span()
            found[i, j, term] = TermHint(i, j, old, term, "history", n)
    return sorted(
        found.values(), key=lambda p: (p.start, -p.support, p.end, p.alternative)
    )


def may_apply(
    before,
    after,
    terms,
    *,
    decision,
    clear_audio,
    phonetic_support,
    independent_sources,
    context_verified=False,
    clear_readings=None,
):
    """Require affirmative reviewer judgment and evidence before an actual spelling change."""
    if (
        decision != "accept"
        or not clear_audio
        or not letters(before)
        or not letters(after)
    ):
        return False
    if independent_sources < 1:
        return False
    terms = tuple(terms)
    if clear_readings and merge_risk(before, after, terms, clear_readings).confirmed_losses:
        return False
    changed = set(changes(before, after, terms))
    if changed & {"keys", "quantities", "actions", "polarity"} and (
        independent_sources < 2 or not context_verified
    ):
        return False
    # A shared reading supplies no evidence for one spelling over another.
    if term_route(before, after, terms) == "name_context":
        return bool(context_verified)
    if not phonetic_support:
        return False
    if "names" in changed and not context_verified:
        return False
    if letters(before) != letters(after) and sounds(letters(before)) == sounds(
        letters(after)
    ):
        return bool(context_verified)
    return True
