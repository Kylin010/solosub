"""Reusable editorial checks for new transcripts. No clip IDs, time overrides or reference subtitles."""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from . import feedback
from .captions import Lev, letters

BOOK = Path(__file__).with_name("series_terms.json")
VERSION = "editorial-v3"
HAN = re.compile(r"[\u3400-\u9fff]+")
ENDING = feedback.PARTICLES
LEADING = "嗯呃唔啊哦哎"
ISOLATED_ONSET = re.compile(r"^[\s“‘「『（(]*([哈呵嘿哼嗨呀啊])[，,。！!？?、…\s]+")
ONSET_REVIEW = "句首孤立发声"
KEY_REVIEW = "按键读音有分歧"


@dataclass(frozen=True)
class Term:
    word: str
    variants: tuple[str, ...] = ()
    check: tuple[str, ...] = ()


@dataclass(frozen=True)
class Policy:
    guide: str
    terms: tuple[Term, ...]
    series: tuple[str, ...]

    @property
    def stamp(self):
        content = [VERSION, self.guide, self.series, [vars(t) for t in self.terms]]
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    def apply(self, data):
        # Keep trusted editorial instructions separate from untrusted user metadata.
        data["editor_guide"] = self.guide
        data["keywords"] = list(
            dict.fromkeys([*data.get("keywords", []), *(t.word for t in self.terms)])
        )
        return data


def creator_spelling(text, hints, *, book=BOOK):
    """Apply only explicit spelling aliases scoped to one creator in the local book."""
    if not text or not hints:
        return text
    partial = isinstance(hints, str)
    fields = [hints.casefold()] if partial else [s.casefold() for s in hints if isinstance(s, str)]
    people = json.loads(Path(book).read_text("utf-8-sig")).get("creators", [])
    selected = []
    for person in people:
        aliases = person.get("spellings", {})
        if not aliases:
            continue
        names = (*person.get("match", ()), *person.get("exact", ()))
        if any(
            name and (name.casefold() in f if partial else name.casefold() == f)
            for name in names for f in fields
        ):
            selected.append(aliases)
    if len(selected) == 1:
        for old, new in selected[0].items():
            if old and isinstance(new, str) and new:
                text = re.sub(re.escape(old), lambda _m, value=new: value, text, flags=re.I)
    return text


def make_policy(title, tags, topic, explicit=(), learned=None, *, book=BOOK):
    """Resolve series once from the caller's metadata, never from a predicted sentence."""
    source = json.loads(Path(book).read_text("utf-8-sig"))
    if source.get("version") != 1:
        raise ValueError("作品术语表版本无法识别。")
    fields = [
        title or "",
        topic or "",
        *([tags] if isinstance(tags, str) else tags or []),
        *explicit,
    ]
    normalized = [letters(t) for t in fields if isinstance(t, str)]
    chosen = [
        entry
        for entry in source["series"]
        if any(
            letters(alias) and letters(alias) in f
            for f in normalized
            for alias in entry["match"]
        )
    ]
    terms = {}
    # Mixed titles are not a reliable scope for automatic spelling changes.
    if len(chosen) == 1:
        for spec in chosen[0]["terms"]:
            term = Term(
                spec["word"],
                tuple(spec.get("variants", ())),
                tuple(spec.get("check", ())),
            )
            if not HAN.fullmatch(term.word) or len(term.word) < 2:
                raise ValueError("作品术语表中有无效专名。")
            terms[term.word] = term
    for item in explicit:
        if HAN.fullmatch(item) and 2 <= len(item) <= 12:
            terms.setdefault(item, Term(item))
    # Speaker names have a separate scope. They must not disable the game
    # glossary or trigger a text replacement based on pronunciation alone.
    people = [
        p for p in source.get("creators", ())
        if any(letters(alias) and letters(alias) in f
               for alias in p.get("match", ()) for f in normalized)
        or any(letters(alias) in normalized for alias in p.get("exact", ()))
    ]
    roles = []
    if len(people) == 1:
        for spec in people[0]["terms"]:
            word = spec["word"]
            if not HAN.fullmatch(word) or not 2 <= len(word) <= 12:
                raise ValueError("主播词表中有无效称呼。")
            # Even a known homophone in a previous sentence may be a real
            # object in this sentence. Always require contextual selection.
            terms[word] = Term(word, (), tuple(spec.get("check", ())))
            roles.append(f"{spec['role']}为“{word}”")
    guidance = (
        "听清句首、连读的副词和轻声尾音。按实际读音保留句末语气词，不要用更常见的字替换。保留真实重复和犹豫，不给停顿添加发声。"
        "按说话者和角色之间的关系判断代词，不单按物种判断。"
        "人声故意模仿和演示中刻意播放的对话要保留，背景角色拟声、音效不要补成中文。"
        "专名结合题材和已确认的词表选字，发音不符时保留原话。每份草稿都可能误听或漏听。"
        "核对剧情人名时，结合前后出场的人物、称呼和事件辨认角色。反复出现的同一种写法也可能是同一误听。"
        "不要把真实的叠词和重复开头改成惯用语。轻读的判断词、修饰词和自称要结合前后音复听。"
    )
    if roles:
        guidance += "，".join(roles) + "。同音异义要结合说话对象和前后句选字。称呼听众、道别或互动时核对粉丝名，讨论普通物品或其他人物时保留本义。同音本身不足以确认专名。"
    if any(re.search(r"游戏|实况|手柄|键位|速通", v) for v in normalized) and not (
        learned and learned["counts"].get("key")
    ):
        guidance += feedback.RULES["key"][1]
    if learned:
        guidance += feedback.instructions(learned)
    return Policy(
        guidance, tuple(terms.values()), tuple(entry["name"] for entry in chosen)
    )


@lru_cache(maxsize=8192)
def pronunciation(s):
    # Tone differences and polyphones are why phonetic similarity alone is not an edit.
    from pypinyin import lazy_pinyin

    return tuple(lazy_pinyin(s))


def _pronoun_equivalent(a, b):
    if a == b:
        return False
    return re.sub("[他她它]", "他", a) == re.sub("[他她它]", "他", b)


def contrast(text, other):
    """A reason to listen again is not an instruction to replace a word."""
    a, b = letters(text), letters(other)
    if a == b or not a:
        return None
    if not b and len(a) >= 3:
        return "整句缺少另一稿支持，确认是否为背景声"
    if feedback.key_disagreement(text, other):
        return KEY_REVIEW + "，先独立辨认字母和数字，再核对动作与组合键"
    if _pronoun_equivalent(a, b):
        return "同音指代不同，核对说话者视角"
    if feedback.different_particle(a, b):
        return f"句尾发音有分歧，复听“{a[-1]}”和“{b[-1]}”"
    risks = feedback.structural_confusions(text, other)
    if "relation" in risks:
        return "句中关系词有分歧，复听判断词与修饰词，核对整句意思"
    if "reduplication" in risks:
        return "叠词与普通词有分歧，核对是否连续读了相同音节"
    if abs(len(a) - len(b)) == 1:
        longer, shorter, raw = (a, b, text) if len(a) > len(b) else (b, a, other)
        match = ISOLATED_ONSET.match(raw)
        if (
            match
            and len(shorter) >= 2
            and longer[1:] == shorter
            and shorter[0] != longer[0]
        ):
            return f"{ONSET_REVIEW}“{match[1]}”，复听前一秒，核对是否为主讲人"
    if min(len(a), len(b)) >= 2:
        if a.lstrip(LEADING) == b.lstrip(LEADING):
            return "句首语气词有分歧，听发声起点"
        if a.rstrip(ENDING) == b.rstrip(ENDING):
            return "句尾语气词有分歧"
        if (
            (a[-1] in ENDING or b[-1] in ENDING)
            and a[:2] == b[:2]
            and (a[:-1] == b[:-2] or b[:-1] == a[:-2])
        ):
            return "轻声尾音可能连读"
    if min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 1:
        edits = Lev.editops(a, b)
        if len(edits) == 1:
            edit = edits[0]
            x, y = edit.src_pos, edit.dest_pos
            if 0 < x < len(a) - 1 and 0 < y < len(b) - 1:
                return "句中一字有分歧，复听弱读或被惯用搭配替换的词"
    return None


def agreed(sources):
    if len(sources) < 2:
        return False
    texts = [letters(r["text"]) for r in sources]
    return bool(texts[0]) and len(set(texts)) == 1


def possible_omission(sources, final, start, end):
    """An empty primary paired with a nonempty ASR deserves review, not auto-fill."""
    if letters(final) or len(sources) < 2 or letters(sources[0]["text"]):
        return None
    chars = max(len(letters(s["text"])) for s in sources[1:])
    if not chars:
        return None
    return {"start": round(start, 3), "end": round(end, 3), "alternate_chars": chars}


def partial_omission(sources, final, start, end):
    """Locate a likely dropped run from another hearing, never supply the words.

    Window bounds are known. The position within it is only a reading aid and
    must never become a new timestamp. Repetitions and background English often
    generate long insertions on game audio, so require distinct Chinese speech
    and an adjacent matching anchor unless the whole window is blank.
    """
    primary = letters(final)
    best = None
    for source in sources:
        alternate = letters(source["text"])
        if not primary and alternate:
            if best is None or best["alternate_chars"] < len(alternate):
                best = {"start": round(start,3), "end": round(end,3),
                            "alternate_chars": len(alternate)}
            continue
        if not alternate or primary == alternate:
            continue
        ops = SequenceMatcher(a=primary,b=alternate,autojunk=False).get_opcodes()
        for i, (op,l,r,x,y) in enumerate(ops):
            diff = (y-x) - (r-l)
            if op not in ("insert","replace") or diff < 8 or r-l > 3:
                continue
            region = alternate[x:y]
            chars = "".join(HAN.findall(region))
            if len(chars) < 8 or len(set(chars)) < 5:
                continue
            if region in primary:
                continue
            # A large edge dropout can leave only two shared syllables at
            # the cut. Require a longer corroborating run elsewhere then.
            anchor = 2 if diff >= 16 and any(
                op2 == "equal" and b-a >= 8 for op2,a,b,_,_ in ops
            ) else 3
            left = i > 0 and ops[i-1][0] == "equal" and l-ops[i-1][1] >= anchor
            right = i+1 < len(ops) and ops[i+1][0] == "equal" and ops[i+1][2]-r >= anchor
            if not ((left and right) or (left and r == len(primary)) or (right and not l)):
                continue
            if best is None or diff > best["alternate_chars"]:
                best = {"start": round(start,3), "end": round(end,3), "alternate_chars": diff,
                            "relative_position": round(l/len(primary),4)}
    return best


def flag_omissions(rows, omissions):
    """Point at the gap without fabricating subtitle text or extending its neighbours."""
    if not rows:
        return
    ends = [row["b"] for row in rows]
    for gap in omissions:
        start, end = gap["start"], gap["end"]
        partial = "relative_position" in gap
        where = start + (end-start)*gap.get("relative_position",0)
        i = bisect_right(ends, where)
        if i and (i == len(rows) or where - ends[i - 1] <= rows[i]["a"] - (where if partial else end)):
            i -= 1
        row = rows[i]
        row["flag"] = row["priority"] = True
        note = "另一稿多出约" if partial else "主稿空白，另稿有"
        row["reasons"].append(
            f"疑似漏听 {start:.2f}–{end:.2f} 秒，{note} {gap['alternate_chars']} 字"
        )


def unobserved_join(text, drafts):
    """Find adjacent characters copied from different sources but never heard together.

    A warning only: the reviewer may genuinely have heard the better wording.
    Two copies of one ASR draft do not constitute two independent votes.
    """
    output = letters(text)
    source = {letters(t) for t in drafts if letters(t)}
    if len(output) < 4 or len(source) < 2 or any(output in t for t in source):
        return ""
    support = [set() for _ in output]
    for i, candidate in enumerate(sorted(source)):
        for op, a, b, _, _ in Lev.opcodes(output, candidate):
            if op == "equal":
                for j in range(a, b):
                    support[j].add(i)
    for j in range(1, len(output) - 2):
        left, right = support[j], support[j + 1]
        pair = output[j : j + 2]
        if (
            left
            and right
            and left.isdisjoint(right)
            and support[j - 1]
            and support[j + 2]
            and HAN.fullmatch(pair)
            and all(pair not in t for t in source)
        ):
            return pair
    return ""


def new_repetition(final, drafts):
    """Catch exact duplicated clauses, without deleting a genuine spoken repetition."""
    if not drafts:
        return False
    t = letters(final)
    if len(t) < 10:
        return False
    src = [letters(x) for x in drafts]
    for match in re.finditer(r"(.{5,80}?)\1", t):
        phrase = match.group(1)
        if len(set(phrase)) >= 3 and all(
            phrase in d and phrase * 2 not in d for d in src
        ):
            return True
    return False


def flag_outside_voice(rows, regions):
    """Use only separately supplied voice intervals. Forced word times do not prove speech."""
    if not regions:
        return 0
    spans = sorted((float(a), float(b)) for a, b in regions if a < b)
    if not spans:
        return 0
    starts = []
    ends = []
    for a, b in spans:
        starts.append(a)
        ends.append(max(ends[-1], b) if ends else b)
    count = 0
    for row in rows:
        # Allow uncertain speech boundaries without erasing short interjections.
        i = bisect_right(starts, row["b"] + 0.10) - 1
        if i >= 0 and ends[i] >= row["a"] - 0.10:
            continue
        row["flag"] = row["priority"] = True
        row["reasons"].append("外部人声区间未覆盖这句，核对是否为背景声")
        count += 1
    return count


@dataclass
class TranscriptMemory:
    """Per file, in spoken order, after parallel requests finish. No dependencies across jobs."""

    policy: Policy
    seen: set[str] = field(default_factory=set)
    changes: int = 0
    questions: int = 0

    def __post_init__(self):
        self.index = {}
        self.aliases = {}
        for t in self.policy.terms:
            self.index.setdefault(pronunciation(t.word), set()).add(t.word)
            for s in t.variants + t.check:
                self.aliases.setdefault(s, []).append(t)

    def process(self, text, *, suggest_only=False):
        if not self.index:
            return text, []
        candidates = {}
        protected = set()
        for t in self.policy.terms:
            for m in re.finditer(re.escape(t.word), text):
                protected.update(range(m.start(), m.end()))
        for raw, terms in self.aliases.items():
            for m in re.finditer(re.escape(raw), text):
                candidates.setdefault(m.span(), set()).update(terms)
        # For new user-provided names, catch an unlisted homophone as a suggestion only.
        lengths = {len(p) for p in self.index if len(p) >= 3}
        for match in HAN.finditer(text):
            line = match.group()
            if len(line) < 3 or not lengths:
                continue
            sounds = pronunciation(line)
            for n in lengths:
                for i in range(len(sounds) - n + 1):
                    hit = self.index.get(sounds[i : i + n])
                    if not hit or line[i : i + n] in hit:
                        continue
                    pos = match.start() + i
                    candidates.setdefault((pos, pos + n), set()).update(
                        t for t in self.policy.terms if t.word in hit
                    )
        evidence_before = self.seen.copy()
        # Only a literal spelling from an earlier cue counts as independent support.
        self.seen.update(t.word for t in self.policy.terms if t.word in text)
        notes = []
        out = text
        for (start, end), variants in sorted(
            candidates.items(), key=lambda p: (p[0][0], -p[0][1])
        ):
            if any(i in protected for i in range(start, end)):
                continue
            raw = text[start:end]
            if len(variants) != 1:
                notes.append(f"“{raw}”有多个同音专名候选，需核对")
                self.questions += 1
                continue
            t = next(iter(variants))
            same = pronunciation(raw) == pronunciation(t.word)
            unique = len(self.index.get(pronunciation(t.word), ())) == 1
            if (
                not suggest_only
                and raw in t.variants
                and same
                and unique
                and len(raw) == len(t.word)
                and len(raw) >= 3
                and t.word in evidence_before
            ):
                out = out[:start] + t.word + out[end:]
                notes.append(f"按前文和作品词表将“{raw}”统一为“{t.word}”，可回退")
                self.changes += 1
            else:
                from .meaning_guard import tone_sounds

                if raw in t.check and tone_sounds(raw) == tone_sounds(t.word):
                    notes.append(f"“{raw}”与“{t.word}”同音，请按说话对象和前后文核对专名")
                else:
                    notes.append(f"请核对专名写作“{raw}”还是“{t.word}”")
                self.questions += 1
            protected.update(range(start, end))
        return out, notes

    def apply(self, seq, rows, *, suggest_only=False):
        for line, row in zip(seq, rows, strict=True):
            original = line[2]
            revised, notes = self.process(original, suggest_only=suggest_only)
            if not notes:
                continue
            if original != revised:
                row["alt"] = original
                line[2] = row["t"] = revised
            row["reasons"] = list(dict.fromkeys([*row["reasons"], *notes]))
            row["flag"] = row["priority"] = True
