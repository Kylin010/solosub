
"""Use an independent word timeline to verify an isolated interjection."""
from __future__ import annotations

import re
from bisect import bisect_left

from .captions import letters, width

PARTICLES = frozenset("嗯啊哦噢唔诶哎欸")
_PAIR = re.compile(r"(.)([，,。？！!?、….\s]+)(.)([？!！?]?)")


def _right_context(timed, idx, target):
    """Bridge word-token boundaries, without bridging another pause."""
    if len(target) < 2:
        return False
    text = ""
    end = timed[idx][1]
    for start, finish, word in timed[idx + 1:idx + 4]:
        if not -.05 <= start-end <= .25:
            break
        text += word
        end = finish
        if len(text) >= 2:
            n = min(3, len(text), len(target))
            return text[:n] == target[:n]
    return False


def _separate_pair(left, right, starts, timed):
    """Repair two different interjections merged across a long silent gap."""
    a, b, text = left
    t, end, following = right
    m = _PAIR.fullmatch(text.strip())
    if not m or not .5 <= t-b <= 5:
        return None
    lead, sep, tail, mark = m.groups()
    if lead == tail or lead not in PARTICLES or tail not in PARTICLES:
        return None
    idx = bisect_left(starts, a-.25)
    if idx+2 >= len(timed):
        return None
    x, y, earlier = timed[idx]
    lo, stop, sound = timed[idx+1]
    nxt = timed[idx+2][0]
    first = letters(following)
    if not (earlier == lead and sound == tail and x < b and y > a and y+.15 <= lo
            and t-.48 <= lo <= t+.12 and lo > b+.2 and t-.13 <= nxt <= t+.65
            and .55 <= end-lo <= 5.5 and not first.startswith(tail)
            and _right_context(timed, idx+1, first)):
        return None
    phrase = tail + (mark or "，") + following
    if width(phrase.splitlines()[0]) > 18 or width(phrase) > 10.5*(end-lo):
        return None
    return [a,b,lead+sep.strip("，,、 \t\n")], [round(lo,3),end,phrase]


def repair(cues, words):
    """Return new cues, source row slices and an audit. Never change spoken letters.

    A lone breath-like sound can be aligned against a game effect. Only move
    it when an independently timed particle supports the next phrase and
    no independently timed speech overlaps the earlier position.
    """
    timed = sorted(
        (float(w["start"]), float(w["end"]), letters(w["text"]))
        for w in words if w["end"] > w["start"] and letters(w["text"])
    )
    starts = [t[0] for t in timed]
    result, spans, log = [], [], []
    i = 0
    while i < len(cues):
        a, b, text = cues[i]
        atom = letters(text)
        if len(atom) == 2 and i+1 < len(cues):
            both = _separate_pair(cues[i], cues[i+1], starts, timed)
            if both:
                result.extend(both)
                spans.extend([(i,i+1),(i+1,i+2)])
                log.append(dict(row=i+1, from_row=i, previous=a, adjusted=both[1][0],
                                delta=round(both[1][0]-a,3), exact_sound=True))
                i+=2
                continue
        if (len(atom) == 1 and atom in PARTICLES and i+1 < len(cues)
                and (not i or a-cues[i-1][1] > .35)
                and .38 <= cues[i+1][0]-b <= 2.45):
            t, end, right = cues[i+1]
            idx = bisect_left(starts, t-.43)
            nearby = [r for r in timed[idx:bisect_left(starts, t+.21)] if r[2] in PARTICLES]
            first = letters(right)
            earlier = any(lo < b+.12 and hi > a-.12 for lo,hi,_ in timed[:idx])
            if (not earlier and len(nearby)==1 and nearby[0]==timed[idx]
                    and idx+1 < len(timed) and len(first)>=2):
                lo, stop, sound = nearby[0]
                nxt = timed[idx+1][0]
                same_context = _right_context(timed,idx,first)
                if (same_context and -.05 <= nxt-stop <= .25 and t-.13 <= nxt <= t+.65
                        and lo >= b+.2 and end-lo <= 5.5
                        and width(right.splitlines()[0])+1<=18 and not first.startswith(atom)
                        and width(right)+1 <= 10.5*(end-lo)):
                    prefix = text if re.search(r"[。？！？，…!?]$",text) else text+"，"
                    result.append([round(lo,3),end,prefix+right])
                    log.append(dict(row=i, previous=a, adjusted=round(lo,3),
                                    delta=round(lo-a,3), exact_sound=atom==sound))
                    spans.append((i,i+2))
                    i+=2
                    continue
        result.append([a,b,text])
        spans.append((i,i+1))
        i+=1
    return result, spans, log
