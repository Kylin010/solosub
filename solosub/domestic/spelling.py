"""Time-anchored spelling evidence for codes, spoken amounts and homophones."""

import re

from ..captions import letters
from ..meaning_guard import changes, tone_sounds
from ..word_evidence import differences, options

NUMERALS = str.maketrans("〇零一二三四五六七八九", "00123456789")

_PRICE = re.compile(
    r"(?<![\d〇零一二三四五六七八九十百千万])"
    r"(?P<value>\d{1,6}|[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二三四五六七八九])"
    r"(?P<unit>[块元])(?P<tail>[\d〇零一二三四五六七八九][毛角])(?![\d〇零一二三四五六七八九分])"
)


def _decimal(number):
    digits = number.translate(NUMERALS)
    if "十" not in digits:
        return digits
    tens, ones = digits.split("十")
    return (tens or "1") + (ones or "0")


def _clock_fraction(tokens, value, unit, first, at):
    """The clock may omit 块 and return two separately timed digits."""
    text, times = "", []
    for a, b, t in tokens:
        part = letters(t).translate(NUMERALS)
        text += part
        times.extend([(a, b)] * len(part))
    # Both clocks must include the total at this exact amount. A later
    # occurrence of the same digits cannot supply the missing second digit.
    pattern = rf"(?<!\d){re.escape(value)}{unit}?({first}\d)(?![\d毛角分])"
    hits = list(re.finditer(pattern, text))
    if len(hits) != 1:
        return ""
    match = hits[0]
    i = match.start(1)
    if (
        abs(times[i][0] - at) > 0.8
        or times[i][0] - times[i - 1][1] > 1.0
        or times[i + 1][0] - times[i][1] > 0.55
    ):
        return ""
    return match[1]


def reconcile_amounts(rows, events, votes):
    """Recover spoken digits across phrase cuts before a whole-window fallback can hide them."""
    evidence = []
    for idx, (row, event) in enumerate(zip(rows, events, strict=True)):
        current = event["selected"]
        if not current:
            continue
        previous = events[idx - 1]["selected"] if idx else ""
        pairs = rows[max(0, idx - 1) : idx + 1]
        for match in _PRICE.finditer(previous + current):
            start = match.start("tail") - len(previous)
            if start < 0 or match.start() < len(previous) and start != 0:
                continue
            tail = match["tail"]
            following = letters(current[start + len(tail) :])[:3]
            anchor = None
            for lane in ("seed", "omni"):
                tokens = row["words"].get(lane, ())
                text = "".join(letters(t) for _, _, t in tokens)
                key = tail + following
                if text.count(key) == 1:
                    offset = text.index(key)
                    anchor = [a for a, b, t in tokens for _ in letters(t)][offset]
                    break
            if anchor is None:
                continue
            value = _decimal(match["value"])
            clock_values = [
                _clock_fraction(
                    [w for r in pairs for w in r["words"].get(k, ())],
                    value,
                    match["unit"],
                    tail[0].translate(NUMERALS),
                    anchor,
                )
                for k in ("asr", "local")
            ]
            digits = clock_values[0]
            if not digits or digits != clock_values[1]:
                continue
            supporters = []
            for role in ("seed", "omni"):
                answer = votes.get(role, {}).get(str(row["id"]), {})
                raw = letters(answer.get("text", "")).translate(NUMERALS)
                if (
                    answer.get("clear")
                    and raw.count(digits + following) == 1
                    and (
                        (start == 0 and raw.startswith(digits + following))
                        or match["unit"] + digits + following in raw
                    )
                    and (following or raw.endswith(digits))
                ):
                    supporters.append(role)
            if not supporters:
                continue
            spoken = match["value"] + match["unit"] + digits
            proof = dict(
                id=row["id"],
                at=anchor,
                original=match[0],
                spoken=spoken,
                display=value + match["unit"] + digits,
                heard=supporters,
                clocks=["asr", "local"],
            )
            evidence.append(proof)
            event.setdefault("amounts", []).append(proof)
            current = current[:start] + digits + current[start + len(tail) :]
            event.update(selected=current, changed=True)
    return evidence


def display_amounts(seq, evidence):
    for change in evidence:
        for cue in seq:
            if (
                cue[0] - 0.1 <= change["at"] < cue[1] + 0.1
                and cue[2].count(change["spoken"]) == 1
            ):
                cue[2] = cue[2].replace(change["spoken"], change["display"], 1)
                break


_CAPACITY = re.compile(
    r"(?P<count>(?<![A-Za-z])(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve|sixteen)|"
    r"\d+(?:\.\d+)?|[一二两三四五六七八九十百千]+)[ \t]*"
    r"(?P<unit>[kmgtp][ \t]+(?:i[ \t]*)?b)(?![A-Za-z])",
    re.I,
)


def confirm_units(record):
    """A unit spelled as separate letters can be one token in both rereads."""
    clear = record.get("confirmation", {})
    if not all(clear.get(k) for k in ("seed", "omni")):
        return

    def normalize(m):
        compact = re.sub(r"[ \t]", "", m["unit"]).upper().replace("I", "i")
        context = m["count"].casefold()
        pattern = re.compile(
            r"(?<![A-Za-z0-9])(?i:" + re.escape(context) + r")[ \t]*" + compact + r"(?![A-Za-z])"
        )
        if not all(len(pattern.findall(clear[k])) == 1 for k in ("seed", "omni")):
            return m[0]
        record.setdefault("spelling_evidence", []).append(
            dict(
                original=m["unit"],
                spelling=compact,
                proof=["seed", "omni"],
                rule="capacity-unit",
            )
        )
        return m[0][: m.start("unit") - m.start()] + compact

    record["selected"] = _CAPACITY.sub(normalize, record["selected"])


def resolve_suffix(row, record, terms):
    """Disambiguate descriptions of a form or design, not ordinary similes.

    Two readings differing on the preceding noun may still agree on its
    suffix. Count the local edit, retaining the original noun and punctuation.
    """
    base = record["selected"]
    native = row["texts"].get("omni", "")
    replay = record.get("confirmation", {}).get("omni", "")
    if record.get("route") != "main" or not native or not replay:
        return
    # Require the head noun to explicitly describe a form. A comparator
    # such as "像做梦似的" supplies no reason to prefer the other spelling.
    match = re.search(
        r"似的(?:排列|排布|布局|结构|构造|造型|设计|风格|模式|建筑|组织形式|构图|展示方式)", base
    )
    if not match or base.count("似的") != 1:
        return
    edits = differences(base, native)
    if len(edits) != 1 or edits[0].replacement != "式":
        return
    i = len(letters(base[: match.start()]))
    if i < 2 or edits[0].start != i or edits[0].stop != i + 1:
        return
    witnesses = {k: row["texts"].get(k, "") for k in ("omni", "asr", "local")}
    witnesses["repeat_omni"] = replay
    if not all(witnesses.values()):
        return
    variants = options(
        base,
        witnesses,
        {**{k: k for k in witnesses}, "repeat_omni": "omni"},
        limit=1,
        adjacent_support=True,
    )
    for option in variants:
        if option.edit != edits[0] or set(option.witnesses) != set(witnesses):
            continue
        if tone_sounds(base) != tone_sounds(option.text) or changes(base, option.text, terms):
            continue
        record.setdefault("spelling_evidence", []).append(
            dict(
                original="似",
                spelling="式",
                offset=i,
                proof=list(option.witnesses),
                context=match[0],
                rule="structural-suffix",
            )
        )
        record.update(selected=option.text, changed=True, before_spelling=base)


def confirm_code(text, codes, reread):
    """Do not use full-sentence equality as a proxy for agreement on a single code."""
    if not text or not all(reread.get(k) for k in ("seed", "omni")):
        return text, []
    audits = []
    for code in codes:
        if not re.fullmatch(r"[a-zA-Z]{1,5}[0-9]{1,5}", code) or letters(
            code
        ) in letters(text):
            continue
        compact = letters(text)
        n = len(code)
        positions = [i for i, t in enumerate(text) if letters(t)]
        if len(positions) != len(compact):
            continue
        matches = []
        for i in range(len(compact) - n + 1):
            original = compact[i : i + n]
            normalized = original.translate(NUMERALS)
            digits = re.search("[0-9]+$", code).group()
            if not normalized.endswith(digits) or normalized[: -len(digits)].isdigit():
                continue
            if re.search(r"[a-z0-9]", normalized[: -len(digits)]):
                continue
            lo = positions[i]
            hi = positions[i + n - 1] + 1
            if hi - lo != n:
                continue
            prev = compact[max(0, i - 2) : i]
            nxt = compact[i + n : i + n + 2]
            if any(a.isascii() and a.isalnum() for a in (prev[-1:], nxt[:1])):
                continue
            if len(prev + nxt) < 3 or not prev or not nxt:
                continue
            if any(
                prev + letters(code) + nxt not in letters(reread[k])
                for k in ("seed", "omni")
            ):
                continue
            matches.append((lo, hi))
        if len(matches) != 1:
            continue
        lo, hi = matches[0]
        audits.append(
            dict(original=text[lo:hi], spelling=code, proof=["title", "seed", "omni"])
        )
        text = text[:lo] + code + text[hi:]
    return text, audits
