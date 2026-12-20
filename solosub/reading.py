"""Present continuous speech as one cue, with at most one simultaneous line break."""

import re

from .captions import atoms, boundaries, letters, new_subject, phrase_joins, width, _word_joins, starts_new_section


def _breaks(script):
    positions = {}
    pos = 0
    for raw, word in atoms(script):
        pos += len(word)
        marks = re.findall(r"[。？！!?…；;，、,:：.]", raw)
        if marks and not raw[-1].isalnum():
            positions[pos] = marks[-1]
    return positions


def _wrap(text, preferred, terms, limit):
    """Return the lowest-cost two-line layout, never breaking a Latin token."""
    if width(text) <= limit + 0.02:
        return text
    w = atoms(text)
    times = [0.0] * len(w)
    raw = "".join(a for a, _ in w)
    inside = _word_joins(raw, terms)
    scores = boundaries(w, times, times, terms, inside=inside)
    # If no legal split fits, leave the phrases on separate cards.
    protected = phrase_joins(raw) | inside
    offset = 0
    choices = []
    for i in range(1, len(w)):
        offset += len(w[i - 1][0])
        if offset in protected:
            continue
        top = "".join(a for a, _ in w[:i]).strip()
        bottom = "".join(a for a, _ in w[i:]).strip()
        a, b = width(top), width(bottom)
        if max(a, b) > limit + 0.02 or min(a, b) < 4:
            continue
        # Avoid detaching an aspect particle or a possessive from its host.
        if bottom[0] in "的地得着吗嘛啦呢呀" or top[-1] in "《“（【":
            continue
        # Do not join several independently timed clauses if doing so
        # strands a short fragment of the middle one on the other line.
        if top[-1] not in "，,；;" and re.search("[，,；;]", top) and re.search("[，,；;]", bottom):
            lhs = re.split("[，,；;]", top)[-1]
            rhs = re.split("[，,；;]", bottom, 1)[0]
            if min(width(lhs), width(rhs)) <= 2 or top.endswith("的"):
                continue
        split = len(letters(top))
        cost = scores[i] + 0.13 * (a - b) ** 2
        # At a genuine tie favour the slightly longer lower line.
        if a > b:
            cost += 0.05
        if top.endswith("的") and not bottom.startswith(
            ("但是", "可是", "所以", "然后", "不过", "而且")
        ):
            if re.search(r"(?:[\u3400-\u9fff]{2,})的$", top) and bottom.startswith(
                ("东西", "地方", "时候", "感觉", "问题", "原因")
            ):
                continue
            cost += 18
        if bottom.startswith(("以一个", "以这种", "以这样的", "用一个", "用这种", "用这样的")):
            cost -= 7
        if split in preferred:
            cost -= 4.5
        if bottom.startswith(("有没有", "能不能", "是不是", "要不要", "会不会")):
            cost -= 4
        # Split a comparison before its verb, not in the qualifier of the
        # first quantity just because it is closer to the middle.
        if re.search(r"[从由].*[\d零一二两三四五六七八九十百千万]", top) and re.match(
            r"(?:增加|减少|提升|降低|提高|下降|扩大|缩小|升|降|涨|增|减)(?:了|至|到)", bottom
        ):
            cost -= 12
        if bottom.startswith(("乃至", "甚至是", "以及")):
            cost -= 5
        if top.endswith(("乃至", "甚至是", "以及")):
            cost += 12
        # Do not strand the head of a short modifier on the next row merely
        # to absorb three clauses on one card.
        if top.endswith("的") and re.match(r"[A-Za-z]",bottom) and re.search(r"[，,][^，,]{1,6}的$",top):
            continue
        if top.endswith("的") and re.match(r"[\u3400-\u9fff]{2,4}[和与][\u3400-\u9fff]{2,4}$", bottom):
            cost -= 22
        if bottom.startswith(("或怎么", "或者", "或是")) and top.endswith(("了", "过", "着")):
            cost -= 7
        if top[-1] in "，、,：:":
            cost -= 2
        choices.append((cost, top.rstrip("，,") + "\n" + bottom))
    if choices:
        return min(choices)[1]
    return None


def layout(seq, script, terms=(), limit=18):
    """Return (start,end,text) cues and source row slices for the review editor.

    Source punctuation is checked before display trimming. A full stop, a
    pause, or a change of topic gets a new cue. Otherwise choose a partition
    across the whole sequence so a short lead-in doesn't steal a phrase.
    """
    if not seq:
        return [], []
    words = letters(script)
    marks = _breaks(script)
    offsets = [0]
    for _, _, text in seq:
        offsets.append(offsets[-1] + len(letters(text)))
    if words != "".join(letters(row[2]) for row in seq):
        raise ValueError("Reading layout requires matching text and timestamps")
    n = len(seq)
    best = [(0.0, -1, "")] + [(float("-inf"), -1, "")] * n
    for i, (start, end, body) in enumerate(seq):
        if best[i][0] > best[i + 1][0]:
            best[i + 1] = (best[i][0], i, body)
        score = 0.0
        preferred = set()
        for j in range(i + 1, min(n, i + 4)):
            next_start, end, right = seq[j]
            gap = next_start - seq[j - 1][1]
            sep = marks.get(offsets[j], "")
            last = seq[j - 1][2]
            restart = (
                sep == "…"
                and width(last) <= 6
                and gap <= 0.32
                and last.endswith("…")
                and right.startswith(last[0])
            )
            if (
                end - start > 5.55
                or gap > 0.43
                or re.match(r"[“「『]?[嗯诶咦啊][?？].", right)
                or re.match(r"[啊哇咦诶哎嗯][，,](?:就|才|也|真|还)", right)
                or (sep and right.startswith("《") and right.count("《") >= 2)
                or starts_new_section(last + sep, right)
                or (sep in set("。？！!?…；;.") and not restart)
                or "\n" in body
                or "\n" in right
            ):
                break
            if (
                sep
                and not restart
                and (
                    gap > 0.27
                    or right.startswith(("接下来", "下一", "对了", "另外"))
                    or (sep in "，," and width(body) >= 7 and (
                        right.startswith(("但是", "然而", "分别是", "分别为"))
                        or re.match(r"^(?:这|那)(?:个|种|些)?(?:比|相比|相对)",right)
                    ))
                )
            ):
                break
            preferred.add(offsets[j] - offsets[i])
            spacing = (
                " "
                if body[-1].isascii()
                and right[0].isascii()
                and body[-1].isalnum()
                and right[0].isalnum()
                else ""
            )
            body += (sep if sep and not body.endswith(sep) else spacing) + right
            size = width(body)
            if size > min(2 * limit, 34) + 0.02:
                break
            if size / (end - start) > 10.5:
                continue
            score += (2.3 if sep and not restart else 8.0) - gap * 4.0
            left = seq[j - 1][2]
            if new_subject(left, right) or (
                sep and re.match(r"就[我你他她它]们?(?:没|有|不|想|觉得|感觉|看到)", right)
            ):
                score -= 5.0
            if right.startswith(("或者", "或是", "以及", "需要", "才能")):
                score += 3.5
            if sep and (
                left.endswith(("的话", "的话呢", "之后", "之前", "的时候", "只要"))
                or right.startswith(("就可以", "就会", "就能", "才能", "才可以"))
            ):
                score += 4.0
            if sep and right.endswith(("的话", "的话呢", "的时候")):
                score -= 3.0
            shown = _wrap(body, preferred, terms, limit)
            if shown is None:
                continue
            # A short unpunctuated continuation is more valuable than merely
            # packing two independent clauses into the available space.
            reward = (
                score - (1.15 if "\n" in shown else 0.0) - max(0.0, size - 29) * 0.42
            )
            reward -= max(0.0, end - start - 4.9) * 1.4
            if best[i][0] + reward > best[j + 1][0]:
                best[j + 1] = (best[i][0] + reward, i, shown)
    result, spans = [], []
    j = n
    while j:
        _, i, text = best[j]
        assert 0 <= i < j
        result.append([seq[i][0], seq[j - 1][1], text])
        spans.append((i, j))
        j = i
    result.reverse()
    spans.reverse()
    assert words == letters("".join(row[2] for row in result))
    return result, spans


def regroup_rows(rows, seq, spans):
    """Carry the review status, alternative words and evidence across joins."""
    result = []
    for (start, end, text), (i, j) in zip(seq, spans, strict=True):
        part = rows[i:j]
        alt = ""
        if any(r.get("alt") for r in part):
            alt = "".join(r.get("alt") or r["t"] for r in part)
        result.append(
            dict(
                a=start,
                b=end,
                t=text,
                alt=alt,
                flag=any(r["flag"] for r in part),
                priority=any(r["priority"] for r in part),
                reasons=list(dict.fromkeys(x for r in part for x in r["reasons"])),
            )
        )
    return result
