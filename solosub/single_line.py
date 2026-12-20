"""Local single-line layout. Only split at a token with an actual speech onset."""

from __future__ import annotations

import re
from bisect import bisect_left

from rapidfuzz.distance import Levenshtein

from .captions import (
    SPEECH_TAIL, _word_joins, atoms, boundaries, counting_joins, finish_stops,
    letters, phrase_joins,
)
from .reading import _breaks

# Approximate advances in hundredths of a Han character, measured once with
# the player's bold YaHei UI typeface. No Qt or font installation at run time.
_ADVANCE = dict(
    zip(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        (
            75,
            68,
            67,
            79,
            57,
            56,
            77,
            82,
            34,
            47,
            69,
            55,
            103,
            85,
            82,
            66,
            82,
            70,
            60,
            63,
            78,
            71,
            108,
            70,
            65,
            65,
            58,
            67,
            52,
            66,
            58,
            41,
            66,
            65,
            30,
            30,
            60,
            30,
            98,
            65,
            66,
            67,
            66,
            42,
            49,
            41,
            65,
            58,
            85,
            59,
            57,
            51,
        ),
        strict=True,
    )
)
_ADVANCE.update(dict.fromkeys(" .,!;:’'", 31))
_ADVANCE.update(dict.fromkeys("0123456789", 62))
_ADVANCE["%"] = 93


def measure(text):
    return sum(_ADVANCE.get(c, 55 if c.isascii() else 100) for c in text) / 100


def _anchors(line, spoken, starts, begin, end):
    # Restrict matching to this local slice. A repeated phrase many seconds
    # away must never donate its timestamps to this line. Unchanged text on
    # either side of formatted years, prices and scores provides the anchors.
    lo = bisect_left(starts, begin - 0.10)
    hi = bisect_left(starts, end + 0.05)
    source = spoken[lo:hi]
    found = source.find(line)
    if found >= 0 and source.count(line) == 1:
        return dict(enumerate(range(lo + found, lo + found + len(line))))
    mapping = {}
    for op, i, j, a, _ in Levenshtein.opcodes(line, source):
        if op == "equal":
            mapping.update((k, lo + a + k - i) for k in range(i, j))
    return mapping


def _flat(text):
    return re.sub(r"(?<=[a-zA-Z0-9])\n(?=[a-zA-Z0-9])", " ", text).replace("\n", "")


def compact(cues, script, starts, *, limit=22):
    """Unwrap short pairs locally without moving either end of a subtitle."""
    marks = _breaks(script)
    source = letters(script)
    count = 0
    for cue in cues:
        begin, end, t = cue
        if "\n" not in t:
            continue
        flat = _flat(t)
        if measure(flat) > limit:
            continue
        left, right = t.split("\n", 1)
        point = len(letters(left))
        anchors = _anchors(letters(flat), source, starts, begin, end)
        if point in anchors and anchors.get(point - 1) == anchors[point] - 1:
            sep = marks.get(anchors[point], "")
            if sep in ("，", ",", "、") and left[-1].isalnum() and right[0].isalnum():
                flat = left + sep + (" " if sep == "," and right[0].isascii() else "") + right
        if measure(flat) <= limit:
            cue[2] = flat
            count += 1
    return count


def _projection(spoken, displayed):
    """Project only unambiguous edges. A rewritten quantity has no inner cut."""
    mapping = {0: 0, len(displayed): len(spoken)}
    for tag, a, b, lo, hi in Levenshtein.opcodes(spoken, displayed):
        if tag == "equal":
            mapping.update((k, a + k - lo) for k in range(lo, hi + 1))
    return mapping


def _stream(cues, script, starts, stops):
    # Discard the previous pagination. Consult it only for the approved
    # spelling and true silences (including material removed in clean mode).
    flat = []
    edges = {}
    count = 0
    for i, (begin, end, line) in enumerate(cues):
        display = _flat(line)
        if i:
            if (
                flat[-1][-1:].isascii()
                and flat[-1][-1:].isalnum()
                and display[0].isascii()
                and display[0].isalnum()
            ):
                flat.append(" ")
            if begin - cues[i - 1][1] >= 0.32:
                edges[count] = (cues[i - 1][1], begin)
        flat.append(display)
        count += len(letters(display))
    displayed = "".join(flat)
    mapped = _projection(letters(script), letters(displayed))
    marks = _breaks(script)
    words = atoms(displayed)
    indices = [i for i, c in enumerate(displayed) for _ in letters(c)]
    # Record the real string offsets separately. Tokenization drops spaces
    # around Chinese and Latin words and should never rewrite the output.
    offsets = [0]
    inserts = {}
    ts = [cues[0][0]]
    te = []
    fixed = set()
    blocked = set()
    pos = 0
    for i, (token, normal) in enumerate(words[:-1], 1):
        pos += len(normal)
        j = indices[pos]
        while j and displayed[j - 1] in "“（《「『【‘":
            j -= 1
        offsets.append(j)
        k = mapped.get(pos)
        if k is None or not 0 < k < len(starts):
            blocked.add(i)
            ts.append(ts[-1])
            te.append(ts[-1])
            continue
        punct = marks.get(k)
        if punct and token[-1].isalnum() and punct in "，。？！,!?；;、":
            words[i - 1][0] += punct
            if punct in "，,、":
                inserts[i] = punct
        end, begin = edges.get(pos, (stops[k - 1], starts[k]))
        if pos in edges:
            # A previously exported end already includes its readability
            # hold. Reflow must not add another tail on every export.
            end -= SPEECH_TAIL
        # Compare at the same millisecond resolution used by exported SRT.
        # Subtracting two timestamps several minutes in can turn a true
        # 420 ms boundary into 0.4199999999.
        if pos in edges or round((begin - end) * 1000) >= 420:
            fixed.add(i)
        ts.append(round(begin, 3))
        te.append(round(end, 3))
    te.append(cues[-1][1])
    offsets.append(len(displayed))
    if inserts:
        parts = []
        rebuilt = [0]
        for i, (begin, end) in enumerate(zip(offsets, offsets[1:]), 1):
            unit = displayed[begin:end] + inserts.get(i, "")
            parts.append(unit)
            rebuilt.append(rebuilt[-1] + len(unit))
        offsets = rebuilt
        displayed = "".join(parts)
    return displayed, words, offsets, ts, te, fixed, blocked


def _cuts(words, ts, te, fixed, blocked, terms):
    raw = "".join(a for a, _ in words)
    inside = _word_joins(raw, terms)
    protected = phrase_joins(raw) | inside
    counts = counting_joins(raw)
    scores = boundaries(words, ts, te, terms, inside=inside)
    cuts = {0: 0}
    commas = set()
    sentences = set()
    cursor = 0
    for i, (token, _) in enumerate(words[:-1], 1):
        cursor += len(token)
        if i in blocked or ts[i] <= ts[0] or ts[i] >= te[-1]:
            continue
        left, right = raw[max(0, cursor - 10) : cursor], raw[cursor : cursor + 12]
        mark = token.rstrip("”」』")[-1]
        if mark in ",." and re.search(r"\d[,.]$", left) and right[0].isdigit():
            continue
        # Counting often has a short rhythmic pause between digits. A real
        # long pause still starts a new screen, including inside a number.
        if cursor in counts and round((ts[i] - te[i - 1]) * 1000) < 800:
            fixed.discard(i)
            continue
        if i in fixed:
            cuts[i] = 0
            continue
        if mark in "，,。？！!?；;":
            commas.add(i)
            if mark not in "，,":
                sentences.add(i)
            cuts[i] = -8 if i in sentences else -5
            continue
        if mark in "：:" and right[0] in "“《【":
            fixed.add(i)
            cuts[i] = 0
            continue
        if cursor in protected:
            continue
        score = scores[i]
        if (
            left[-1] in "我的你他她它把被从给比向很与及但而"
            or right[0] in "地得的着了"
            or right.startswith(("出的", "到的", "完的", "上的", "过的"))
            or left.endswith(("对着", "朝着", "指着", "在我们", "在你们", "在他们", "正好"))
        ):
            score += 9
        if right.startswith(
            (
                "能够",
                "可以",
                "只能",
                "给",
                "增加了",
                "增加到",
                "主要是",
                "就能",
                "会让",
                "也会",
                "去做",
                "才会",
                "来看看",
                "这就是",
            )
        ):
            score -= 4
        if left.endswith(("我们", "他们", "你们", "它们")) and right.startswith(
            ("最新", "自己", "所有", "现在", "之前")
        ):
            score += 10
        if right.startswith(("和","与","及")) and re.search(r"^[和与及][^，。？！、]{2,7}、", raw[cursor:cursor+11]):
            score -= 9
        if ts[i] - te[i - 1] >= 0.18:
            score -= 1.2
        cuts[i] = score
    cuts[len(words)] = 0
    # Use a conservative reading estimate. The extra end hold is for a
    # fading voice, not a reason to split more phrases into short cards.
    reading_slack = 0.10
    # A spoken comma is normally a separate card. When either side would
    # only flash, let the optimizer keep it with its better neighbour.
    stops = [0, *sorted(commas | fixed), len(words)]
    hard = sorted(fixed | sentences | {len(words)})
    for before, i, after in zip(stops, stops[1:], stops[2:]):
        if i not in commas:
            continue
        left = min(ts[i], te[i - 1] + reading_slack) - ts[before]
        right = min(ts[after] if after < len(words) else te[-1], te[after - 1] + reading_slack) - ts[i]
        # Evaluate a sentence boundary against its neighbouring sentences.
        # A short filler after the stop can belong to the next clause.
        if i in sentences and i not in fixed:
            j = hard[bisect_left(hard,i+1)]
            right = max(right, min(ts[j] if j < len(words) else te[-1], te[j-1] + reading_slack) - ts[i])
        if min(left, right) >= (0.64 if i in sentences else 0.83):
            fixed.add(i)
        elif left < 0.83 and right >= 0.83 and i not in sentences:
            cuts[i] = -1
        if ts[i] - te[i - 1] >= 0.23:
            cuts[i] -= 2
    return cuts


def _paginate(text, offsets, ts, te, fixed, cuts, soft, limit, inner_stops=None):
    order = sorted(cuts)
    n = order[-1]
    # Include restored in-line separators in the width budget, but don't
    # charge the next screen's first character for a trailing stop.
    restored = [0]
    for edge in range(1, n + 1):
        restored.append(restored[-1] + measure((inner_stops or {}).get(edge, "")))
    onsets = [*ts, te[-1]]
    ideal = 0.86 * soft
    # Prune only very short, run-in fragments. A self-contained three-word
    # answer gets its own screen even when its neighbour is also short.
    previous = 0
    for i in sorted(fixed):
        part = text[offsets[previous] : offsets[i]].strip().rstrip("，,")
        lead = len(part) <= 2 and part in {
            "呃",
            "啊",
            "嗯",
            "哎",
            "哇",
            "诶",
            "那",
            "就",
            "好",
            "哦",
            "对",
            "是",
            "所以",
            "然后",
            "但是",
        }
        if (
            ts[i] - ts[previous] < 0.56
            and ts[i] - te[i - 1] < 0.18
            or lead
            and te[i - 1] - ts[previous] < 0.52
            and ts[i] - te[i - 1] < 0.59
        ):
            fixed.remove(i)
            cuts[i] = 15 if lead else -1
        else:
            previous = i
    # The target is a reading preference, not a forced cut. At a clause
    # bounded by real stops, use two spare columns before splitting speech
    # with no internal pause. Preserve punctuation and long-run boundaries.
    stops = [0, *sorted(fixed), n]
    for a, b in zip(stops, stops[1:]):
        if b <= a + 1 or te[b - 1] - ts[a] > 3.5:
            continue
        clause = text[offsets[a] : offsets[b]].strip().rstrip("，,；;、。？！!?")
        if not soft < measure(clause) <= min(limit, soft + 2):
            continue
        # A comma that was not promoted to a real stop above has a short
        # dependent fragment on one side. Keep its host with it when it fits.
        if any(mark in clause for mark in "；;、。？！!?：:") or any(
            ts[q] - te[q - 1] >= 0.18 for q in range(a + 1, b)
        ):
            continue
        for q in range(a + 1, b):
            cuts.pop(q, None)
    order = sorted(cuts)
    best = {0: (0, 0)}
    ends = {}
    for p, j in enumerate(order[1:], 1):
        end = onsets[j]
        if j != n:
            end = min(end, round(te[j - 1] + SPEECH_TAIL, 3))
        options = []
        for prev in range(p - 1, -1, -1):
            i = order[prev]
            phrase = text[offsets[i] : offsets[j]].strip().rstrip("，,；;、").rstrip()
            size = measure(phrase.rstrip("。")) + restored[j - 1] - restored[i]
            hold = end
            if j < n and size <= 5 and onsets[j] - end >= 0.16:
                # A genuine isolated response may finish before it can be
                # read. Use only available silence, never the next onset.
                hold = max(end, min(round(ts[i] + 0.68, 3), onsets[j], round(end + 0.36, 3)))
            if j < n and end - ts[i] > 0 and size / (end - ts[i]) > 10.5:
                hold = max(
                    hold, min(round(ts[i] + size / 10.45, 3), onsets[j], round(end + 0.12, 3))
                )
            span = hold - ts[i]
            # If two screens cannot both last a readable fraction of a
            # second, keep a slightly wider phrase. Still split long runs.
            brief = (
                span < 1.52
                and size <= limit + 2
                and (i in fixed or i == 0)
                and (j in fixed or j == n)
            )
            if size > limit and options and not brief:
                break
            if span > 0 and i in best and phrase:
                cost = (
                    5.2
                    + 0.055 * (size - ideal) ** 2
                    + 0.30 * max(0, size - soft) ** 2
                    + 2.0 * max(0, size - limit) ** 2
                    + 55 * max(0, 0.86 - span)
                    + 65 * max(0, 0.73 - span)
                    + 4 * max(0, span - 2.7) ** 2
                    + 1.6 * max(0, size / span - 10.2) ** 2
                )
                if brief:
                    cost = min(cost, 6)
                options.append((best[i][0] + cost + cuts[j], i, hold))
            if i in fixed:
                break
        if options:
            cost, i, ends[j] = min(options)
            best[j] = (cost, i)
    output = []
    j = n
    while j:
        i = best[j][1]
        # A full stop suppressed at the old end of a card belongs back
        # inside a merged card. Never add it to the end of a new card.
        if inner_stops:
            body = "".join(text[offsets[m]:offsets[m+1]] +
                           (inner_stops.get(m+1, "") if m+1<j else "")
                           for m in range(i,j))
        else:
            body = text[offsets[i]:offsets[j]]
        phrase = body.strip().rstrip("，,；;、").rstrip()
        output.append([ts[i], ends[j], phrase])
        j = i
    return output[::-1]


def layout(cues, script, starts, stops, terms=(), *, soft=14, limit=19, marks=None):
    """Create a separate shot list from the accepted words and source clock."""
    if not 0 < soft <= limit:
        raise ValueError("单行目标宽度须大于零且不超过延展上限。")
    if len(letters(script)) != len(starts) or len(stops) != len(starts):
        raise ValueError("单行排版缺少字时间。")
    stats = {"target": soft, "limit": limit, "extended": 0, "splits": 0, "overflow": []}
    if not cues:
        return [], stats
    text, words, offsets, ts, te, fixed, blocked = _stream(cues, script, starts, stops)
    cuts = _cuts(words, ts, te, fixed, blocked, terms)
    missing = {
        i: word[-1] for i,(word,_) in enumerate(words[:-1],1)
        if word[-1] in "。！？!?" and text[offsets[i]-1].isalnum()
    }
    out = _paginate(text, offsets, ts, te, fixed, cuts, soft, limit, missing)
    finish_stops(out, marks=marks)
    if letters("".join(t for _, _, t in out)) != letters(text):
        raise ValueError("单行排版改变了原稿。")
    stats["splits"] = len(out) - len(cues)
    for s, _, t in out:
        size = measure(t)
        if size > limit:
            stats["overflow"].append(dict(start=s, width=round(size, 2)))
        elif size > soft:
            stats["extended"] += 1
    return out, stats
