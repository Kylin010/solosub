"""Keep the timed verbatim transcript. Clean only an explicit export copy."""

import re

from .captions import Lev, letters

# A clearly abandoned beginning, followed by the same lead-in again.
# Never collapse two complete instructions or deliberate emphasis.
LEADS = (
    "因为",
    "所以",
    "然后",
    "就是",
    "如果",
    "只要",
    "其实",
    "我在",
    "我们",
    "我想",
    "这个",
    "那个",
    "按",
)
RESTART = re.compile(
    r"(?P<head>因为|所以|然后|就是|如果|只要|其实|我在|我们|我想|这个|那个)"
    r"(?P<discard>[^。！？!?；;，,、…\n]{0,7})"
    r"(?P<pause>…+|[，,、]\s*(?:[哦嗯呃啊额]+[，,、]?\s*)?)"
    r"(?=(?P=head))"
)
BUTTON = re.compile(r"按住(?:…+|[，,、]\s*|\s*)按(?=\s*[A-Za-z](?:键|\s|[可就]))")
FILLER = re.compile(r"(?<![\w])(?:呃+|额+|嗯{2,})[，,、…]+\s*(?=[\w])")
PROTECTED = re.compile(
    r"[0-9A-Za-z零〇一二三四五六七八九十不没别勿无非未先再左右上下按键]"
)


HESITATION = re.compile(
    r"(?P<lead>也就是说|我的意思是|所以说|比如说|如果说|我们先|我想说|只要|如果|因为|所以|但是|然后|而且|其实|就是)"
    r"[ \t]*(?=(?P=lead))"
)


def punctuate(text):
    """Punctuate repeated lead-ins without touching emphatic words or button presses."""
    return HESITATION.sub(r"\g<lead>，", text)


def mark_restarts(text, *, commas=False):
    text = BUTTON.sub("按住……按", text)
    return punctuate(text) if commas else text


def positions(text):
    offsets = [i for i, ch in enumerate(text) for _ in letters(ch)]
    return offsets if len(offsets) == len(letters(text)) else []


def restore(text, primary, independent, drafts):
    """Recover a lost false start only with agreement of both listeners and an ASR."""
    base = letters(text)
    if not base or not primary or not independent or not drafts:
        return text

    def candidates(other):
        raw = letters(other)
        indexes = positions(other)
        if not indexes:
            return {}
        result = {}
        for tag, i, _, a, b in Lev.opcodes(base, raw):
            if (
                tag != "insert"
                or not 2 <= b - a <= 15
                or i >= len(base)
                or b >= len(raw)
            ):
                continue
            # Tie-breaking can put 按住|按Y at either side of the repeated 按.
            # Canonicalise equivalent insertions before comparing listeners.
            while (
                b + 1 < len(raw) and i + 1 < len(base) and raw[a] == base[i] == raw[b]
            ):
                a += 1
                b += 1
                i += 1
            insert = raw[a:b]
            head = next(
                (s for s in LEADS if base[:i].endswith(s) and insert.endswith(s)), None
            )
            if head is None or not i or not a:
                continue
            part = other[indexes[a - 1] + 1 : indexes[b]]
            if head == "按" and (insert != "住按" or not re.match(r"[a-z]", base[i:])):
                continue
            if letters(part) != insert:
                continue
            if head == "按" and not re.search("[，,、…]", part):
                part = "住……按"
            result[(i, insert)] = part
        return result

    a, b = candidates(primary), candidates(independent)
    certified = set(a) & set(b) & set().union(*(set(candidates(src)) for src in drafts))
    idx = positions(text)
    for pos, token in sorted(certified, reverse=True):
        if idx:
            restored = b[pos, token]
            if not re.search("[，,、…]", restored):
                restored = a[pos, token]
            text = text[: idx[pos]] + restored + text[idx[pos] :]
    return text


def clean_spans(text):
    """Offsets in normalised characters; a missing break marker is not a licence to delete."""
    spans = []
    for m in RESTART.finditer(text):
        middle = m["discard"].strip()
        if PROTECTED.search(middle):
            continue
        if (
            middle
            and "…" not in m["pause"]
            and not re.search("[哦嗯呃啊额]", m["pause"])
        ):
            continue
        if middle and not re.search(
            r"(?:我|你|他|她|它|还|在|就|这个|那个|刚|都|看到|想|正|要|说|跟|比|给|是|有|觉得|能|会|看|去|把|上来)$",
            middle,
        ):
            continue
        spans.append((m.start(), m.end()))
    for m in BUTTON.finditer(text):
        spans.append((m.start(), m.end() - 1))
    for m in FILLER.finditer(text):
        spans.append(m.span())
    return [(len(letters(text[:a])), len(letters(text[:b]))) for a, b in spans]


def cleanup(seq, rows, script, starts, ends):
    """Use actual symbol times to adjust the unaffected part of a cue."""
    drop = {i for a, b in clean_spans(script) for i in range(a, b)}
    if not drop:
        return seq, rows, 0
    compact = []
    kept = []
    offset = 0
    for (a, b, t), row in zip(seq, rows, strict=True):
        loc = positions(t)
        size = len(letters(t))
        gone = {i for i in range(size) if i + offset in drop}
        start = offset
        offset += size
        if not gone or not loc:
            compact.append([a, b, t])
            kept.append(row)
            continue
        if len(gone) == size:
            continue
        keep = [i for i in range(size) if i not in gone]
        if {loc[i] for i in gone} & {loc[i] for i in keep}:
            compact.append([a, b, t])
            kept.append(row)
            continue
        slices = []
        i = 0
        while i < size:
            if i not in gone:
                i += 1
                continue
            j = i + 1
            while j < size and j in gone:
                j += 1
            slices.append((loc[i], loc[j] if j < size else len(t)))
            i = j
        clean = t
        for m, n in reversed(slices):
            clean = clean[:m] + clean[n:]
        clean = "\n".join(
            line.strip(" ，,、…")
            for line in clean.splitlines()
            if line.strip(" ，,、…")
        )
        if not letters(clean):
            continue
        if keep[0] > 0:
            a = max(a, round(starts[start + keep[0]], 3))
        if keep[-1] < size - 1:
            b = min(b, round(ends[start + keep[-1]] + 0.06, 3))
        if b <= a:
            raise ValueError("清理卡顿后的字幕时间无效")
        compact.append([a, b, clean])
        kept.append(
            dict(
                row, a=a, b=b, t=clean, alt="", reasons=[*row["reasons"], "已清理改口"]
            )
        )
    if not compact:
        return seq, rows, 0
    return (
        compact,
        kept,
        sum(len(letters(s)) for a, b, s in seq)
        - sum(len(letters(s)) for a, b, s in compact),
    )
