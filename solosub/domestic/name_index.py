"""Per-recording pronunciation index. Suggestions have no edit authority."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache

import jieba

from ..meaning_guard import sounds, tone_sounds

HAN = re.compile(r"[\u3400-\u9fff]{2,}")
ROLE_CHECK = (
    "先根据标题、话题和前后动作判断这个词在每次发言中指谁、指什么，再核对读音和写法。"
    "若普通词被当成人来招呼、被当作品名或技能来使用，或与量词、动作和场景冲突，"
    "即使所有听稿相同或只说过一次，也考虑未收录的同音专名，反查别称、真实术语及上下文。"
    "同指一物时保持名称一致。区分称呼、实体、普通本义、谐音梗及话题切换，"
    "不要按多数统一，不要把一个人的称呼套给另一个人。资料和画面只作佐证，证据不足保留原话。"
)
# Spelling differences confined to common function words are not name alerts.
_GRAMMAR = str.maketrans("她它牠祂地得", "他他他他的的")


@lru_cache(maxsize=2048)
def _cuts(run):
    """The statistical segmenter can absorb a following verb into a name."""
    edges, words = {0}, set()
    for hmm in (True, False):
        for _, start, end in jieba.tokenize(run, HMM=hmm):
            edges.add(end)
            words.add((start, end))
    return tuple(sorted(edges)), words


def _mentions(text, known):
    for run in HAN.finditer(text):
        raw = run.group()
        phones = sounds(raw)
        edges, words = _cuts(raw)
        for j, start in enumerate(edges):
            for end in edges[j + 1 : j + 10]:
                if end - start > 9:
                    break
                if end - start < 2:
                    continue
                piece = raw[start:end]
                if piece.isnumeric() and piece not in known:
                    continue
                yield (
                    phones[start:end],
                    piece,
                    (start, end) in words,
                    run.start() + start,
                    run.start() + end,
                )


def families(entries, terms):
    """Group only observed variants. A glossary can also nominate a missing spelling.

    Entries contain an utterance ID and one or more *alternative* transcripts.
    Four lanes of a single utterance do not count as four separate mentions.
    """
    known = {
        v for v in terms if isinstance(v, str) and len(v) <= 9 and HAN.fullmatch(v)
    }
    buckets = defaultdict(lambda: defaultdict(set))
    lexical = set()
    main = defaultdict(set)
    alternate = defaultdict(set)
    frequency = Counter()
    for i, variants in entries:
        for lane, text in enumerate(dict.fromkeys(variants)):
            if lane == 0:
                frequency.update(set(text))
            for key, word, single, _, _ in _mentions(text, known):
                buckets[key][word].add(i)
                if single:
                    lexical.add(word)
                if lane == 0:
                    main[word].add(i)
                else:
                    alternate[word].add(i)
    for word in known:
        key = sounds(word)
        if key in buckets:
            buckets[key][word]
    candidates = []
    for forms in buckets.values():
        if len(forms) < 2:
            continue
        listed = bool(known.intersection(forms))
        ids = set.union(*forms.values())
        tokens = len(lexical.intersection(forms))
        if not listed:
            in_draft = sum(bool(main.get(w)) for w in forms)
            if (len(ids) < 2 and in_draft < 2) or len(
                {w.translate(_GRAMMAR) for w in forms}
            ) < 2:
                continue
            # A one-syllable substitution can generate many coincidental
            # fragments. Look for a token, a shared reading in context or
            # competing listening tracks, rather than inflating the prompt.
            same_tone = len({tone_sounds(w) for w in forms}) < len(forms)
            competing = any(
                alternate.get(w, set()).intersection(positions)
                for w in forms
                for other, positions in forms.items()
                if w != other
            )
            if not competing and not same_tone:
                continue
            # A rare short name can be split into individual characters
            # by *both* tokenizers. Independent full spellings with the
            # same tones in the draft are sufficient to ask the writer.
            shared = set.intersection(*(set(w) for w in forms))
            generic = any(frequency[ch] > len(ids) + 1 for ch in shared)
            unknown = (
                same_tone
                and in_draft >= 2
                and not generic
                and not any(jieba.dt.FREQ.get(w, 0) for w in forms)
            )
            if (
                not tokens
                and not unknown
                and not (len(next(iter(forms))) > 3 and competing)
            ):
                continue
            if not competing and all(jieba.dt.FREQ.get(w, 0) for w in forms):
                continue
        # Prefer a short, well bounded entity to the same name with a common
        # prefix and suffix. Do not let a one-off substring hide a known term.
        keys = sorted(forms)
        rank = (
            not listed,
            -tokens,
            -sum(bool(main.get(w)) for w in keys),
            -len(ids),
            -len(keys[0]),
            keys,
        )
        candidates.append((rank, {w: sorted(forms[w]) for w in keys}))
    result = []
    for rank, group in sorted(candidates):
        if rank[0] and any(
            all(
                any(a in b and set(group[a]) <= set(prev[b]) for b in prev)
                for a in group
            )
            or all(
                any(b in a and set(group[a]) <= set(prev[b]) for b in prev)
                for a in group
            )
            for prev in result
        ):
            continue
        result.append(group)
    return result


def for_editor(items, terms):
    return families(
        ((i, [body, *(t for _, t in variants)]) for i, body, variants, *_ in items),
        terms,
    )


def draft_conflicts(items, terms):
    """New prompts are for inconsistent *drafts*, not every weak ASR variant."""
    return [
        g
        for g in families(((i, [body]) for i, body, *_ in items), terms)
        if sum(bool(ids) for ids in g.values()) >= 2
    ]


def sourced_options(readings, sources, existing=()):
    """Attach a publicly attested candidate to its specific disputed span.

    A guessed spelling elsewhere is not a source. Allow a single different
    onset in a multi-syllable span, never derive edits from this match.
    """
    options = []
    for q in readings:
        raw = q.get("raw", "")
        if not HAN.fullmatch(raw):
            continue
        phones = sounds(raw)
        for word, source in sources.items():
            if (
                not source
                or not HAN.fullmatch(word)
                or len(word) > len(raw)
                or word in raw
                or q.get("guess") == word
            ):
                continue
            target = sounds(word)
            for start in range(len(phones) - len(target) + 1):
                seq = phones[start : start + len(target)]
                diff = [(a, b) for a, b in zip(seq, target, strict=True) if a != b]
                if len(diff) > 1:
                    continue
                if (
                    diff
                    and len({re.sub(r"^(?:[zcs]h|[^aeiouv])", "", p) for p in diff[0]})
                    > 1
                ):
                    continue
                # A source already represented in the homophone group on
                # this exact line is not a second independent suggestion.
                fragment = raw[start : start + len(target)]
                if any(
                    word in group and q["id"] in group.get(fragment, ())
                    for group in existing
                ):
                    continue
                pair = [q["id"], raw, word, source]
                if pair not in options:
                    options.append(pair)
                break
    return options


def nearby_sources(items, sources, *, domains=(), protected=()):
    """Reconsider sourced forms at matching word edges, even on unanimous drafts.

    Same pronunciation can have entirely different characters. For a changed
    syllable require three or more unchanged characters and a close sound.
    No replacement, topic-wide alias, or new search follows from a match.
    """
    from rapidfuzz.distance import Levenshtein

    from .. import webcheck

    exact, variants = defaultdict(list), defaultdict(list)
    for word, host in sources.items():
        if not (
            isinstance(word, str) and 3 <= len(word) <= 12 and HAN.fullmatch(word)
            and isinstance(host, str) and webcheck.HOST.fullmatch(host)
            and not webcheck.belongs(host, webcheck.BLOCKED)
            and (not domains or webcheck.belongs(host, domains))
        ):
            continue
        exact[sounds(word)].append(word)
        if len(word) >= 4:
            for j in range(len(word)):
                variants[word[:j], word[j + 1:]].append(word)
    if not exact:
        return []
    sizes = sorted({len(key) for key in exact})
    options = {}
    fixed = {t for t in protected if t}
    for i, body, *_ in items:
        for match in HAN.finditer(body):
            run = match[0]
            if len(run) < sizes[0]:
                continue
            edges = set(_cuts(run)[0])
            for a in sorted(edges):
                for size in sizes:
                    b = a + size
                    if b not in edges:
                        continue
                    raw = run[a:b]
                    if raw in sources or raw.isnumeric() or any(raw in t for t in fixed):
                        continue
                    phones = sounds(raw)
                    for word in exact.get(phones, ()):
                        options[i, raw, word] = sources[word]
                    if size < 4:
                        continue
                    for j, char in enumerate(raw):
                        for word in variants.get((raw[:j], raw[j + 1:]), ()):
                            if char.isnumeric() or word[j].isnumeric():
                                continue
                            if Levenshtein.distance(phones[j], sounds(word)[j]) <= 2:
                                options[i, raw, word] = sources[word]
    return [[i, raw, word, host] for (i, raw, word), host in options.items()]


def hearing_index(job, rows):
    """One per-job index for lookup planning and optional visual review."""
    if not hasattr(job, "hearing_index"):
        job.hearing_index = families(
            ((r["id"], [r["texts"][lane] for lane in ("seed", "omni")]) for r in rows),
            [
                *job.scene.get("keywords", ()),
                *getattr(job, "prep", {}).get("subjects", ()),
            ],
        )
    return job.hearing_index


def scope(index, ids, source, confirmed=None, *, limit=3200):
    """Compact per-packet evidence. Bring distant mentions, not whole chapters.

    A model may only edit the current packet. Earlier accepted spellings and
    later unedited mentions are labelled separately and remain read-only.
    """
    chosen = []
    snippets = []
    remaining = limit
    for group in index:
        if not any(ids.intersection(v) for v in group.values()):
            continue
        compact = {}
        remote = []
        for word, positions in group.items():
            # Bound display size even for hundreds of mentions in long material.
            nearby = [i for i in positions if i in ids]
            compact[word] = nearby[:12]
            for i in positions:
                if i in ids or i not in source:
                    continue
                earlier = (confirmed or {}).get(i)
                body = earlier or source[i]
                at = body.find(word)
                if at < 0:
                    # The writer may already have corrected a name near the
                    # end of a long line. Project its old position into the
                    # edited text instead of showing an unrelated opening.
                    original = source[i]
                    offset = original.find(word)
                    if offset < 0 or not earlier:
                        continue
                    at = next(
                        (
                            a + (offset - u if op == "equal" else 0)
                            for op, u, v, a, _ in SequenceMatcher(
                                None, original, body, autojunk=False
                            ).get_opcodes()
                            if u <= offset < v
                        ),
                        offset,
                    )
                remote.append(
                    [
                        i,
                        "此前成稿" if earlier else "其他听稿",
                        body[max(0, at - 11) : at + len(word) + 11],
                    ]
                )
                compact[word].append(i)
                break
            if positions and not compact[word]:
                compact[word].append(positions[0])
        cost = len(str(compact)) + len(str(remote))
        if cost > remaining:
            continue
        remaining -= cost
        chosen.append(compact)
        snippets.extend(s for s in remote if s not in snippets)
    extra = {}
    if chosen:
        extra["片内同音候选（写法与发言号，空列表是资料候选）"] = chosen
    if snippets:
        extra["片内其他用例（只读，逐处辨别指代）"] = snippets
    return extra


def final_mentions(written, terms):
    """Re-index the *actual* final words. Do not flag resolved draft alternatives."""
    groups = families(((i, [text]) for i, text in written.items()), terms)
    by_word = {name: group for group in groups for name in group}
    if not by_word:
        return
    for i, text in written.items():
        for _, word, _, a, b in _mentions(text, by_word):
            group = by_word.get(word)
            if not group or i not in group[word]:
                continue
            for other, ids in group.items():
                if word != other and ids:
                    yield i, a, b, other
