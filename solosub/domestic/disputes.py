"""A viewer's index of decisions. No transcription, calls or edits are made here."""

from __future__ import annotations

from difflib import SequenceMatcher

from ..captions import letters
from ..live import clean

GUIDE = (
    "另附 disputes 数组，覆盖本次涉及意思的争议和重要改字。每项是"
    "[编号,原听短语或另一听法,成稿对应短语,给剪辑师的一句简短依据,是否优先展示的布尔值]。"
    "短语必须逐字出现在相应原稿与成稿。依据只写可核对的证据或还不确定的原因。"
    "通读全片，自行判断哪些确需观看，数量不固定，允许没有。把握不足、可能改变意思的才优先。"
    "同一数值的汉字和数字互换、普通格式、标点、"
    "不影响意思的语气和断句不用列出。没有争议返回空数组。"
)


def record(reply, batch, accepted, report):
    """Only display an attributed reason when it matches the addressed evidence."""
    items = reply.get("disputes")
    if not isinstance(items, list):
        return
    evidence = {
        i: [body, *(text for _, text in alternatives)]
        for i, body, alternatives, *_ in batch
    }
    notes = report.setdefault("disputes", [])
    for item in items:
        if not isinstance(item, list) or len(item) != 5:
            continue
        i, other, final, why, priority = item
        if (
            type(i) is not int
            or i not in accepted
            or i not in evidence
            or type(priority) is not bool
            or not all(isinstance(s, str) and s.strip() for s in (other, final, why))
            or len(other) > 96
            or len(final) > 96
            or len(why) > 320
            or not letters(final)
            or letters(final) == letters(other)
            or final not in accepted[i]["selected"]
            or not any(other in text for text in evidence[i])
        ):
            continue
        notes.append(
            dict(
                id=i,
                before=clean(other),
                after=clean(final),
                why=clean(why),
                featured=priority,
            )
        )


def _excerpt(before, after):
    """Trim shared context; retain a readable anchor for insertions and omissions."""
    ops = [
        x
        for x in SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
        if x[0] != "equal"
    ]
    if not ops:
        return before, after
    _, a, _, c, _ = ops[0]
    _, _, b, _, d = ops[-1]
    return before[max(a - 5, 0) : b + 5], after[max(c - 5, 0) : d + 5]


def build(report, events, pending, rows=()):
    by_id = {e["id"]: e for e in events}
    times = {r["id"]: r for r in rows}
    entries, seen = [], set()
    described = set()

    def add(i, before, after, why, featured, source, start=None, end=None):
        e, row = by_id.get(i, {}), times.get(i, {})
        if start is None:
            start = e.get("start", row.get("b"))
            end = e.get("end", row.get("e"))
            for lane in row.get("words", {}).values():
                ticks = [(ch, a, b) for a, b, t in lane for ch in letters(t)]
                line = "".join(v[0] for v in ticks)
                key = letters(before)
                if key and line.count(key) == 1:
                    at = line.index(key)
                    start, end = ticks[at][1], ticks[at + len(key) - 1][2]
                    break
        if (
            not isinstance(before, str)
            or not isinstance(after, str)
            or not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
            or not 0 <= start < end
            or not after
        ):
            return
        signature = (i, letters(before), letters(after))
        if signature in seen:
            return
        seen.add(signature)
        entries.append(
            dict(
                id=i,
                start=round(start, 3),
                end=round(end, 3),
                before=clean(before)[:260],
                after=clean(after)[:260],
                why=clean(why)[:320],
                featured=bool(featured),
                source=source,
            )
        )

    for note in report.get("disputes", ()):
        i = note["id"]
        if note["after"] in by_id.get(i, {}).get("selected", ""):
            add(
                i,
                note["before"],
                note["after"],
                note["why"],
                note["featured"],
                "主审说明",
            )
            described.add(i)
    uncertain = {(x["id"], x["raw"]) for x in report.get("pending", ())}
    for q in pending:
        i = q.get("id")
        if any(t["id"] == i and t["after"] == q["raw"] for t in entries):
            continue
        selected = (i, q["raw"]) in uncertain
        add(
            i,
            q.get("guess") or "",
            q["raw"],
            "",
            selected and "disputes" not in report,
            "待复听" if selected else "其他候选",
            q.get("start"),
            q.get("end"),
        )
    for e in report.get("applied", ()):
        i = e["id"]
        if letters(e["before"]) == letters(e["after"]):
            continue
        before, after = _excerpt(e["before"], e["after"])
        if i in described and any(
            t["id"] == i and t["before"] in before and t["after"] in after
            for t in entries
        ):
            continue
        add(i, before, after, "", False, "主审改字")
    for e in report.get("name_review", {}).get("applied", ()):
        add(
            e["id"],
            e["old"],
            e["new"],
            "",
            False,
            "本地复核",
            e.get("start"),
            e.get("end"),
        )
    return sorted(entries, key=lambda v: v["start"])


def restore_calls(clip, feed):
    """Reopen only verified text receipts from this video's exact job folder."""
    import json
    import re

    from .. import dialogue

    root = clip.result.parent.resolve()
    token = clip.stats.get("id", "")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
        return
    for path in root.glob("进度-*/decisions/" + token + ".json"):
        directory = path.parent.parent / "calls"
        if (
            directory.resolve() != directory
            or path.resolve() != path
            or not directory.is_dir()
        ):
            continue
        for p in sorted(directory.glob("*.json"), key=lambda f: f.name):
            try:
                if p.resolve() != p or p.stat().st_size > 4 * 1024 * 1024:
                    continue
                label, digest = p.stem.rsplit("-", 1)
                record = json.loads(p.read_text("utf8"))
                if (
                    len(digest) == 18
                    and record["key"][:18] == digest
                    and dialogue.signature(record["result"]) == record["sha"]
                ):
                    feed.cached(label, record["result"], feed.plan, historical=True)
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                continue
        return


def restored(clip):
    """Reopen old local jobs without pretending a model supplied a new explanation."""
    if "disputes" in clip.stats:
        return clip.stats.get("disputes") or []
    if not clip.result:
        return []
    import json
    import re

    root = clip.result.parent.resolve()
    token = clip.stats.get("id", "")
    if isinstance(token, str) and re.fullmatch("[0-9a-f]{64}", token):
        for saved in root.glob("进度-*/decisions/" + token + ".json"):
            if saved.resolve() != saved or saved.stat().st_size > 32 * 1024 * 1024:
                continue
            try:
                data = json.loads(saved.read_text("utf-8-sig"))
                if data["id"] == token:
                    return build(
                        data["quality"].get("editor", {}),
                        data["review"],
                        data.get("suggestions", []),
                    )
            except (ValueError, OSError, TypeError, KeyError, AttributeError):
                continue
    return build({}, [], clip.stats.get("suggestions", []))
