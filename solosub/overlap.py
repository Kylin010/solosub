"""Listen across an internal cut and offer local differences in the review UI.
No edited video, automatic substitutions, screen text or secondary provider.
"""

from __future__ import annotations

from bisect import bisect_right

from rapidfuzz.distance import Levenshtein as Lev

from .captions import atoms, letters

RADIUS = 9
CENTRAL = 2.5
VERSION = "edge-1"


def interval(cut, total, sr=16000):
    if not 0 < cut < total or sr <= 0:
        raise ValueError("Expected an internal speech chunk boundary.")
    return max(0, cut - RADIUS * sr), min(total, cut + RADIUS * sr)


def _chunks(text):
    tokens = []
    for token, key in atoms(text):
        tokens.append(token)
        tokens.extend([""] * (len(key) - 1))
    return tokens


def differences(seq, center, alternate, protected=()):
    """Find bounded substitutions near a cut. Require matching context on both sides.

    The output is advisory. We never splice multiple guesses into the SRT. Ignore
    positions without surrounding context and guesses that swap whole lines.
    """
    start, stop = center - RADIUS, center + RADIUS
    ids = [i for i, (a, b, _) in enumerate(seq) if b > start and a < stop]
    if not ids:
        return {}
    positions = [0]
    originals = []
    for idx in ids:
        text = seq[idx][2]
        positions.append(positions[-1] + len(letters(text)))
        originals.append(text)
    source = "".join(letters(t) for t in originals)
    guess = letters(alternate)
    if not source or not guess or source == guess:
        return {}
    ops = list(Lev.opcodes(source, guess))
    equal = [(a, b, c, d) for tag, a, b, c, d in ops if tag == "equal" and b - a >= 2]
    if sum(b - a for a, b, _, _ in equal) < min(9, max(4, len(source) * 0.4)):
        return {}
    proposed = {}
    guessed = _chunks(alternate)
    for tag, a, b, c, d in ops:
        if tag == "equal" or not c or d == len(guess) or not a or b == len(source):
            continue
        if max(b - a, d - c) > 7:
            continue
        left = next((u for u in reversed(equal) if u[1] <= a and a - u[1] <= 4), None)
        right = next((u for u in equal if u[0] >= b and u[0] - b <= 4), None)
        if left is None or right is None:
            continue
        # An insertion exactly at a cue boundary has ambiguous ownership.
        if a == b and a in positions:
            continue
        idx = bisect_right(positions, a) - 1
        if idx < 0 or idx >= len(ids) or b > positions[idx + 1]:
            continue
        i = ids[idx]
        t0, t1, text = seq[i]
        offset = positions[idx]
        at = t0 + (t1 - t0) * ((a + b) * 0.5 - offset) / (positions[idx + 1] - offset)
        if abs(at - center) > CENTRAL:
            continue
        raw = _chunks(text)
        # Never cut an English word, an abbreviation or a number in half.
        if (
            (a - offset < len(raw) and not raw[a - offset])
            or (b - offset < len(raw) and not raw[b - offset])
            or (c < len(guessed) and not guessed[c])
            or (d < len(guessed) and not guessed[d])
        ):
            continue
        proposed.setdefault(i, []).append(
            (a - offset, b - offset, "".join(guessed[c:d]))
        )
    out = {}
    for i, changes in proposed.items():
        raw = _chunks(seq[i][2])
        for a, b, t in reversed(changes):
            raw[a:b] = [t]
        value = "".join(raw).strip("，。；、,; ")
        old, new = letters(seq[i][2]), letters(value)
        if (
            not new
            or new == old
            or len(value) > 72
            or min(len(old), len(new)) < 3
            or Lev.distance(old, new) > max(2, len(old) * 0.55)
        ):
            continue
        # Only quote phrases actually present in the second listen. A cue that
        # merely lost a prefix may have dropped the speaker's name or a negation.
        if new not in guess or old.endswith(new):
            continue
        if any(
            old.count(key) > new.count(key)
            for word in protected
            if (key := letters(word))
        ):
            continue
        # Avoid review noise from a single hesitation or particle.
        edits = [
            (old[a:b], new[c:d])
            for op, a, b, c, d in Lev.opcodes(old, new)
            if op != "equal"
        ]
        if all(not (set(x + y) - set("啊呀呃嗯呢哦吧哎哈了就")) for x, y in edits):
            continue
        out[i] = value
    return out


def mark(rows, proposals):
    """Attach suggestions without displacing an existing independent spot check."""
    flagged = []
    for i, text in proposals.items():
        item = rows[i]
        if (
            not text
            or letters(item["t"]) == letters(text)
            or "两次复听均建议换用参考句" in item.get("reasons", [])
        ):
            continue
        reasons = item.setdefault("reasons", [])
        if "跨段复听有分歧" in reasons:
            continue
        reasons.append("跨段复听有分歧")
        item["alt"] = text
        item["flag"] = True
        flagged.append(i)
    return flagged


def listen(blob, scene, qkey=None):
    """No candidate text is presented to the fresh listener."""
    from . import api, dialogue, qwen, speaker

    note = (
        "只写目标音频里前景主讲的完整原话。留意前半句对后半句动词、名字和同音词的限定。"
        "保留重复、改口和语气词，不复述历史样例、背景或提示。不转写音乐、音效和预录配音。"
        "只返回带标点的简体字幕，外文照读。没有主讲话声只答〈无〉。"
    )
    if qkey:
        from .polish import context

        data = dialogue.qwen_ask(
            qkey,
            [
                dialogue.text(note + scene.get("editor_guide", "") + context(scene)),
                *speaker.reference_parts(scene, qwen=True),
                speaker.audio_part(blob, qwen=True),
                *speaker.extra_pass(scene, blob, qwen=True),
            ],
            effort="low",
            maximum=2300,
        )
        return qwen.normal(data)
    content = [
        *dialogue.prefix(speaker.audio_part(blob), scene),
        *speaker.extra_pass(scene, blob),
        dialogue.text(note),
    ]
    text, usage = api.ask(
        {
            "model": api.MODEL,
            "store": dialogue.enabled(),
            "input": [{"role": "user", "content": content}],
            "reasoning": {"effort": api.ASTRA_EFFORT},
            "max_output_tokens": api.ASTRA_OUTPUT_LIMIT,
        }
    )
    return {
        "text": "" if text.strip("《》<>〈〉【】。 \n") == "无" else text,
        "usage": usage,
    }
