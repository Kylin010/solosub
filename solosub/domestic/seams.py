"""Preserve continuity when independently chosen speech windows disagree on a cut."""

from __future__ import annotations

import re
from statistics import median

from ..captions import letters
from ..meaning_guard import tone_sounds


def starts_after_pause(previous, prior_end, prefix_size, starts, ends):
    """A short opener after a marked pause should not appear on the previous screen."""
    if not 0 < prefix_size < len(starts):
        return False
    left = starts[0] - prior_end
    right = max(0.0, starts[prefix_size] - ends[prefix_size - 1])
    closed = previous.rstrip(" ”」』’").endswith(("。", "？", "！", "!", "?", "…", "；"))
    return left >= (0.45 if closed else 0.72) and right <= 0.40 and left - right >= 0.20


def _ownership(left, right, before, unit, after):
    """Count single occurrences assigned to either side of the same cut."""
    sides = {}
    for lane, source in left["texts"].items():
        a, b = letters(source), letters(right["texts"].get(lane, ""))
        if not a or not b:
            continue
        if a.endswith(unit) and b.startswith(unit):
            return {}  # Even one continuous source may have heard a real restart.
        if a.endswith(before + unit) and b.startswith(after):
            sides[lane] = "left"
        elif a.endswith(before) and b.startswith(unit + after):
            sides[lane] = "right"
    if len(sides) < 3 or len(set(sides.values())) < 2:
        return {}
    if not ({"omni", "seed"} & sides.keys() and {"asr", "local"} & sides.keys()):
        return {}
    return sides


def _trim(text, unit, row, *, prefix):
    # Only remove whole tokens, never a substring of a longer identifier.
    word = re.escape(unit)
    if unit.isascii():
        word = rf"(?<![A-Za-z0-9]){word}(?![A-Za-z0-9])"
    pattern = rf"^\s*{word}[\s、,，]*" if prefix else rf"{word}[\s、,，]*$"
    new, count = re.subn(pattern, "", text, flags=re.I)
    if not count:
        return text
    for lane in ("seed", "omni"):
        native = row["texts"].get(lane, "")
        if native and re.sub("[，。！？,!?、；;：: ]", "", native) == re.sub(
            "[，。！？,!?、；;：: ]", "", new
        ):
            return native
    if not prefix and new.endswith(("，", ",")):
        for lane in ("seed", "omni"):
            native = row["texts"].get(lane, "").rstrip()
            if native.endswith(("。", "？", "！")) and letters(native)[-4:] == letters(new)[-4:]:
                return new[:-1] + native[-1]
    return new


def _shared_sound(left, right, a, b):
    """A corrected word can straddle the cut with a differently spelled first sound."""
    x, y = letters(a["selected"]), letters(b["selected"])
    if (
        len(x) < 4
        or len(y) < 5
        or x[-1] == y[0]
        or not re.fullmatch("[一-龥]{2}", x[-1] + y[0])
        or tone_sounds(x[-1]) != tone_sounds(y[0])
        or not a["selected"].endswith(x[-1])
        or not b["selected"].startswith(y[0])
    ):
        return False
    # A real repeat, an internal cut with no confirmations, or a protected
    # standalone short word must never be deleted just because it sounds alike.
    before = x[-4:-1]
    if not any(letters(v).endswith(before) for v in a.get("confirmation", {}).values()):
        return False
    if not all(
        letters(b.get("confirmation", {}).get(k, "")).startswith(y[:5]) for k in ("seed", "omni")
    ):
        return False
    evidence = []
    for k in ("seed", "omni", "asr", "local"):
        u, v = letters(left["texts"].get(k, "")), letters(right["texts"].get(k, ""))
        l, r = left.get("words", {}).get(k, ()), right.get("words", {}).get(k, ())
        if not l or not r or r[0][0] - l[-1][1] > 0.24:
            return False
        if k in ("seed", "omni"):
            if not u.endswith(before + x[-1]) or v[1:4] != y[2:5] or v.startswith(y[0]):
                return False
            candidate = l[-1][0]
        else:
            if (
                not u.endswith(before)
                or not v
                or tone_sounds(v[0]) != tone_sounds(y[0])
                or v[2:5] != y[2:5]
            ):
                return False
            candidate = r[0][0]
        evidence.append(candidate)
    if max(evidence) - min(evidence) > 0.32:
        return False
    for item, repaired in ((a, a["selected"][:-1] + y[0]), (b, b["selected"][1:])):
        item["boundary_repair"] = dict(
            before=item["selected"],
            adjacent=[a["id"], b["id"]],
            kind="shared-sound",
            onsets=evidence,
        )
        item.update(selected=repaired, changed=letters(item["input"]) != letters(repaired))
    return True


def _stitch(left, right, a, b):
    if right["b"] - left["e"] > 0.4:
        return
    if _shared_sound(left, right, a, b):
        return
    x, y = letters(a["selected"]), letters(b["selected"])
    for n in range(min(5, len(x) - 2, len(y) - 2), 0, -1):
        unit = x[-n:]
        if not y.startswith(unit) or any(c.isdigit() for c in unit):
            continue
        sides = _ownership(left, right, x[-n - 2 : -n], unit, y[n : n + 2])
        if not sides:
            continue
        votes = list(sides.values())
        keep = (
            sides.get("seed", "left")
            if votes.count("left") == votes.count("right")
            else max(("left", "right"), key=votes.count)
        )
        row, edit = (right, b) if keep == "left" else (left, a)
        new = _trim(edit["selected"], unit, row, prefix=keep == "left")
        if letters(new) != (y[n:] if keep == "left" else x[:-n]):
            return
        edit["boundary_repair"] = dict(
            before=edit["selected"],
            adjacent=[a["id"], b["id"]],
            unit=unit,
            kept=keep,
            ownership=sides,
        )
        edit.update(selected=new, changed=letters(new) != letters(edit["input"]))
        return


# Keep spoken letter lists together only when the following explanation defines
# exactly those labels, in order. Never expand initials from a glossary alone.
_INITIALS = re.compile(r"^([A-Z](?:[\s、,，]+[A-Z]){2,9})(?![A-Za-z0-9])")
_DEFINITION = re.compile(
    r"(?<![A-Za-z])([A-Z]{1,5})\s*(?:是|代表|指的是|表示|一般(?:来说)?|也就是)"
)


def _regroup(event, following, row):
    text = event["selected"]
    match = _INITIALS.match(text)
    if not match:
        return
    spoken = letters(match[0])
    labels = []
    for label in _DEFINITION.findall(following):
        labels.append(label)
        inferred = "".join(labels).lower()
        if not spoken.startswith(inferred):
            return
        if inferred == spoken:
            if len(labels) < 2 or len(labels) == len(spoken):
                return
            rest = text[match.end() :]
            if rest.startswith(("请问", "你说", "这几", "这三", "这两", "哪个")):
                rest = "，" + rest
            event["label_group"] = dict(before=text, labels=labels)
            starts = []
            for lane in ("asr", "local"):
                words = row.get("words", {}).get(lane, [])
                if words and letters(row["texts"][lane]).startswith(spoken):
                    starts.append(words[0][0])
            if len(starts) == 2 and abs(starts[0] - starts[1]) <= 0.12:
                event["label_group"]["onset"] = max(row["b"], sum(starts) / 2)
            event["selected"] = "、".join(labels) + rest
            return


def _isolated_word(left, right, a, b):
    """Time a detached first word using an exact two-window reading and two clocks."""
    word = a["selected"].strip().rstrip(",，")
    if not re.fullmatch(r"[A-Za-z]{1,10}|[\u3400-\u9fff]{1,2}", word):
        return
    key = letters(word)
    tail = letters(b["selected"])
    if len(tail) < 3 or tail.startswith(key) or not 0.55 < right["b"] - left["e"] < 5:
        return
    sources = [k for k in ("seed", "omni") if letters(left["texts"].get(k, ""))]
    if len(sources) != 1 or any(key in letters(left["texts"].get(k, "")) for k in ("local", "asr")):
        return
    source = sources[0]
    other = "omni" if source == "seed" else "seed"
    if letters(left["texts"][source]) != key:
        return
    second = letters(right["texts"].get(other, ""))
    complete = second == key + tail
    # During a dropout one model may be absent on both sides of the cut.
    # The remaining model must have heard exactly the same sequence end to
    # end. Require both time sources to have the longer cross-word anchor.
    if not complete and not (
        not second
        and a.get("route") == "coverage"
        and b.get("route") == "coverage"
        and letters(right["texts"].get(source, "")) == tail
        and len(tail) >= 5
    ):
        return
    # A second mention or an unaligned character cannot lend this window a time.
    times = []
    next_words = []
    lanes = [other, "asr", "local"] if complete else ["asr", "local"]
    anchor = key + tail[: 3 if complete else 5]
    for lane in lanes:
        tokens = right.get("words", {}).get(lane, [])
        witness = letters(right["texts"].get(lane, ""))
        if (
            len(tokens) < 2
            or not witness.startswith(anchor)
            or witness.count(anchor) != 1
            or letters(tokens[0][2]) != key
        ):
            return
        times.append(tokens[0][0])
        next_words.append(tokens[1][0])
    start = median(times)
    stop = next_words[0] if complete else median(next_words)
    if (
        max(times) - min(times) > (0.30 if complete else 0.15)
        or max(next_words) - min(next_words) > 0.24
        or not 0.025 <= stop - start <= 0.80
        or not right["b"] <= start < stop <= right["e"]
    ):
        return
    a["isolated_clock"] = dict(
        start=start, end=stop, from_row=right["id"], support=lanes, onsets=times
    )


def needs_space(last, text, row):
    """A window's plain text was stripped, but its timed token kept its space."""
    if not (
        last
        and text
        and last[-1].isascii()
        and last[-1].isalpha()
        and text[0].isascii()
        and text[0].isalpha()
    ):
        return False
    for lane in ("seed", "omni"):
        tokens = row.get("words", {}).get(lane, ())
        if (
            tokens
            and tokens[0][2].startswith(" ")
            and letters(text).startswith(letters(tokens[0][2]))
        ):
            return True
    return False


def english_spacing(text):
    if "://" in text or "@" in text or "www." in text:
        return text
    text = re.sub(r"(?<=[A-Za-z])([,!?])(?=[A-Za-z])", r"\1 ", text)
    return re.sub(r"(?<=[a-z][a-z])\.(?=[A-Z][a-z]+[,!?])", ". ", text)


def _paused_tail(row, following, event):
    """Restore a brief, separately spoken clause lost by punctuation-insensitive voting."""
    original = event["selected"]
    if "pause_boundary" in event or event.get("route") != "main" or len(letters(original)) < 7:
        return
    for native in ("seed", "omni"):
        alternative = row["texts"].get(native, "")
        suffix = re.search(r"[。！？!?]([\u3400-\u9fff]{1,5})[。！？!?]$", alternative)
        if not suffix or re.sub(r"[，。？！,!?\s]", "", alternative) != re.sub(
            r"[，。？！,!?\s]", "", original
        ):
            continue
        key = suffix[1]
        observed = {}
        for lane in (native, "asr", "local"):
            words = row.get("words", {}).get(lane, ())
            tail = ""
            for j in range(len(words) - 1, 0, -1):
                tail = letters(words[j][2]) + tail
                if tail == key:
                    observed[lane] = (words[j][0], words[j][0] - words[j - 1][1], words[-1][1])
                if len(tail) >= len(key):
                    break
        if len(observed) < 3 or sum(gap >= 0.18 for _, gap, _ in observed.values()) < 2:
            continue
        starts = [v[0] for v in observed.values()]
        next_start = min(
            (s[0][0] for s in following.get("words", {}).values() if s), default=following["b"]
        )
        end = median(v[2] for v in observed.values())
        if max(starts) - min(starts) > 0.25 or next_start - end < 0.5:
            continue
        event["pause_boundary"] = dict(
            before=original, tail=key, start=median(starts), end=end, source=native
        )
        event["selected"] = alternative
        return


def recover_onsets(rows, events):
    """Use the neighbouring acoustic witnesses without changing any text."""
    for i, event in enumerate(events[:-1]):
        _isolated_word(rows[i], rows[i + 1], event, events[i + 1])


def reconcile(rows, events):
    """Check the joins only. Keep the original candidates and evidence immutable."""
    for i in range(len(events) - 1):
        _stitch(rows[i], rows[i + 1], events[i], events[i + 1])
    for i, event in enumerate(events[:-1]):
        _isolated_word(rows[i], rows[i + 1], event, events[i + 1])
        _paused_tail(rows[i], rows[i + 1], event)
        if _INITIALS.match(event["selected"]):
            _regroup(event, "".join(v["selected"] for v in events[i + 1 : i + 3]), rows[i])
