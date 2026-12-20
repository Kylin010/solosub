"""Find local naming conflicts after the writer has seen a whole recording.

Everything here is scoped to one job. Hearing similarity nominates a comparison,
never a substitution. The only writable ranges are the original marked slots.
"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
from collections import defaultdict
from difflib import SequenceMatcher

import jieba

from .. import align, dialogue, paired, phonetic_evidence
from ..captions import letters
from ..meaning_guard import sounds
from . import name_index
from .timeline import edited_clock

_TOKEN = re.compile(r"[\w .·'’/+\-]+", re.UNICODE)
_NUMBER = re.compile(
    r"\d+(?:\.\d+)?|[零〇两一二三四五六七八九十百千万亿]+(?:点[零〇一二三四五六七八九]+)?"
)


def _same_form(a, b):
    # Pure display changes belong to the numeric audit, not to the name editor.
    return letters(a) == letters(b) or _NUMBER.sub("#", a) == _NUMBER.sub("#", b)


def token(value):
    """Exclude punctuation, pure formatting changes and loose sentence fragments."""
    return (
        isinstance(value, str)
        and value == value.strip()
        and bool(_TOKEN.fullmatch(value))
        and len(letters(value)) >= 2
        and not all(c.isnumeric() for c in letters(value))
    )


def changes(old, new, vocabulary):
    """Return localized changes, expanding single-character edits to a known name.

    Anchor both ends in equal context. An edit inside a long translated name
    should be reviewed as that name, without the adjacent sentence.
    """
    if not old or old == new:
        return
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    for tag, i, j, a, b in matcher.get_opcodes():
        if tag == "equal":
            continue
        # Punctuation inserted by the writer can be part of the diff even if
        # it belongs to the preceding clause. Keep literal display offsets.
        while i < j and not old[i].isalnum():
            i += 1
        while a < b and not new[a].isalnum():
            a += 1
        while i < j and not old[j - 1].isalnum():
            j -= 1
        while a < b and not new[b - 1].isalnum():
            b -= 1
        left, right = old[i:j], new[a:b]
        if not (letters(left) or letters(right)):
            continue
        spans = []
        for name in vocabulary:
            for body, start, stop in ((new, a, b), (old, i, j)):
                k = body.find(name, max(0, stop - len(name)), start + len(name))
                if k < 0 or k > start or k + len(name) < stop:
                    continue
                head, tail = start - k, k + len(name) - stop
                if (
                    i < head
                    or a < head
                    or old[i - head : i] != new[a - head : a]
                    or old[j : j + tail] != new[b : b + tail]
                ):
                    continue
                spans.append((len(name), head, tail))
        _, head, tail = max(spans, default=(0, 0, 0))
        source = old[i - head : j + tail]
        word = new[a - head : b + tail]
        if token(word) and token(source) and not _same_form(word, source):
            yield a - head, b + tail, source, word, bool(spans)


def occurrences(text, term):
    """Return literal positions; do not silently match a shorter Latin code."""
    if not term:
        return
    left = r"(?<![a-zA-Z0-9])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![a-zA-Z0-9])" if term[-1].isascii() and term[-1].isalnum() else ""
    for m in re.finditer(left + re.escape(term) + right, text):
        yield m.span()


def heard_here(line, start, stop, row, *, widths=()):
    """Locate alternatives between the *same* neighbours in other transcripts.

    Do not mistake a second mention elsewhere in the row for another listener.
    Only use unambiguous anchors, allowing for punctuation differences.
    """
    left = letters(line[:start])[-2:]
    right = letters(line[stop:])[:2]
    found = defaultdict(set)
    length = len(letters(line[start:stop]))
    prefix, suffix = sounds(left), sounds(right)
    candidates = sorted(set(range(max(2, length - 1), length + 2)).union(widths))
    for lane, body in row.get("texts", {}).items():
        text = letters(body)
        # A neighbouring word may itself have alternative spellings.
        seq = sounds(text)
        matches = []
        for a in range(len(prefix), len(text)):
            if seq[a - len(prefix) : a] != prefix or (not prefix and a != 0):
                continue
            for width in candidates:
                b = a + width
                if seq[b : b + len(suffix)] == suffix and (suffix or b == len(seq)):
                    matches.append(text[a:b])
        if len(matches) == 1:
            found[matches[0]].add(lane)
    return found


_ADDED = "主审新增原声稿未出现的音节"


def _insertions(before, after, row, event):
    """Anchor pure additions in unchanged spoken context for a two-way sound check.

    A bare insertion has no prior word to score. Borrow a short neighbouring
    phrase on both sides of the comparison, only for this exact occurrence.
    """
    if before == after:
        return
    for tag, _, _, a, b in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag != "insert" or not re.fullmatch(r"[\u3400-\u9fff]{2,}", after[a:b]):
            continue
        for left, right in ((0, 2), (2, 0), (1, 1)):
            start, stop = a - left, b + right
            if start < 0 or stop > len(after):
                continue
            old = after[start:a] + after[b:stop]
            if not re.fullmatch(r"[\u3400-\u9fff]{2}", old):
                continue
            full = after[start:stop]
            # Check adjacent sounds, not unrelated mentions elsewhere in the clip.
            heard = heard_here(after, start, stop, row, widths=(len(old),))
            if not {"seed", "omni"} <= heard.get(letters(old), set()):
                continue
            evidence = [*row["texts"].values(), *event.get("confirmation", {}).values()]
            if any(letters(full) in letters(t) for t in evidence if t):
                break
            yield start, stop, old
            break


def _boundaries(text):
    edges = {0}
    offset = 0
    for word in jieba.cut(text):
        offset += len(word)
        edges.add(offset)
    return edges


def discover(rows, events, report, terms=(), plan=None):
    """Index before/after pairs and alternate readings, independent of model flags."""
    drafts = {e["id"]: e.get("before_editor", e["selected"]) for e in events}
    written = {e["id"]: e["selected"] for e in events}
    if len(written) != len(events) or list(written) != [r["id"] for r in rows]:
        raise ValueError("专名复核的发言编号不一致。")
    declared = {
        v
        for v in (*terms, *(plan or {}).get("keep", ()), *report.get("keep", ()))
        if token(v)
    }
    vocabulary = set(declared)
    by_sound = defaultdict(list)
    slots = {}

    def add(i, a, b, other, reason):
        word = written[i][a:b]
        if not token(word) or not token(other) or _same_form(word, other):
            return
        item = slots.setdefault(
            (i, a, b),
            {
                "id": i,
                "start": a,
                "stop": b,
                "word": word,
                "alternatives": [],
                "reasons": [],
            },
        )
        if other not in item["alternatives"]:
            item["alternatives"].append(other)
        if reason not in item["reasons"]:
            item["reasons"].append(reason)
        if reason != _ADDED:
            vocabulary.update((word, other))

    sources = {r["id"]: r for r in rows}
    edges = {i: _boundaries(text) for i, text in written.items()}
    for row, ev in zip(rows, events, strict=True):
        i = row["id"]
        before, after = drafts[i], written[i]
        for a, b, old in _insertions(before, after, row, ev):
            add(i, a, b, old, _ADDED)
        for a, b, old, word, named in changes(before, after, declared):
            by_sound[sounds(letters(old))].append((i, a, b, old, word))
            vocabulary.update((word, old))
            readings = heard_here(after, a, b, row)
            if named and readings.get(letters(old)) and readings.get(letters(word)):
                add(i, a, b, old, "专名改写")
            elif {"seed", "omni"} <= readings.get(letters(old), set()) and (
                named or len(readings[letters(old)]) >= 3
            ):
                add(i, a, b, old, "主审改动多路共同读法")
    # Learn the variants even if the initial transcript and reference vocabulary
    # never contained the correct spelling, and even across separate editor packets.
    for group in by_sound.values():
        forms = {word for *_, word in group}
        if len(forms) > 1 and len({item[0] for item in group}) > 1:
            for i, a, b, old, word in group:
                for other in sorted(forms - {word}):
                    add(i, a, b, other, "同一听法多种改写")
        for i, a, b, old, word in group:
            if old in word or word in old:
                continue
            for j, text in written.items():
                if j == i:
                    continue
                if any(occurrences(text, old)):
                    add(i, a, b, old, "别处保留原写法")
                    break
    # Model-provided alternatives are an additional signal, not a prerequisite.
    for q in report.get("pending", ()):
        i = q["id"]
        word = q["raw"]
        other = q.get("guess")
        if i not in written or not token(word) or not token(other):
            continue
        elsewhere = any(
            j != i
            and any(
                a in edges[j] and b in edges[j] for a, b in occurrences(text, other)
            )
            for j, text in written.items()
        )
        changed = letters(word) not in letters(drafts[i])
        if not (
            elsewhere
            or (changed and (letters(other) in letters(drafts[i]) or word in declared))
        ):
            continue
        for a, b in occurrences(written[i], word):
            add(i, a, b, other, "主审存疑")
    # A real name may have different spellings without an explicit rewrite.
    index = {}
    for term in sorted(vocabulary):
        ids = [j for j, txt in written.items() if any(occurrences(txt, term))]
        if ids:
            index[term] = ids
    for i, a, b, other in name_index.final_mentions(written, declared):
        word = written[i][a:b]
        ids = index.setdefault(word, [])
        if i not in ids:
            ids.append(i)
        add(i, a, b, other, "同音专名并存")
    # A candidate may have been right in one raw lane but absent in the
    # writer's input at this point. Look for cross-lane support independently
    # of edits and uncertainty flags. Match only in this utterance's context.
    anchors = {word for word in declared if word in index}
    for i, row in sources.items():
        for raw in dict.fromkeys(row.get("texts", {}).values()):
            known = {t for t in anchors if t in raw and any(j != i for j in index[t])}
            if not known:
                continue
            for a, b, other, word, _ in changes(raw, written[i], known):
                if other not in known or other in word or word in other:
                    continue
                if a not in edges[i] or b not in edges[i]:
                    continue
                if letters(other) in heard_here(written[i], a, b, row):
                    add(i, a, b, other, "前文用词与本处另一听稿吻合")
                    if word not in index:
                        index[word] = [
                            j
                            for j, txt in written.items()
                            if any(occurrences(txt, word))
                        ]
    # Revisit unedited occurrences. Require local evidence that the other
    # spelling is a candidate *here*. Never carry a verdict across mentions.
    pairs = {(s["word"], a) for s in slots.values()
             if _ADDED not in s["reasons"] for a in s["alternatives"]}
    for word, other in sorted(pairs):
        if sounds(word) == sounds(other):
            continue
        for i in index.get(word, ()):
            for a, b in occurrences(written[i], word):
                if other in slots.get((i, a, b), {}).get("alternatives", ()):
                    continue
                heard = heard_here(written[i], a, b, sources[i])
                if letters(other) in heard:
                    add(i, a, b, other, "同名复现且原声稿有分歧")
    # The model can decline a search hit. A name found only on the web
    # can request a local comparison, never overrule the editor on its own.
    for i, raw, candidate, host in report.get("nearby_sources", ()):
        if i not in written:
            continue
        for a, b in occurrences(written[i], raw):
            if a not in edges[i] or b not in edges[i]:
                continue
            if any(j == i and (x, y) != (a, b) and x < b and y > a for j, x, y in slots):
                continue
            key = (i, a, b)
            if candidate in slots.get(key, {}).get("alternatives", ()):
                continue
            add(i, a, b, candidate, "检索近似专名")
            if key in slots and candidate in slots[key]["alternatives"]:
                slots[key].setdefault("references", {})[candidate] = host
                if i not in index.setdefault(raw, []):
                    index[raw].append(i)
    # One context per literal occurrence; collapse contained spans only.
    retained = []
    for (i, a, b), item in sorted(
        slots.items(), key=lambda p: (p[0][0], p[0][1], -p[0][2])
    ):
        if retained and retained[-1]["id"] == i and b <= retained[-1]["stop"]:
            continue
        widths = (2,) if _ADDED in item["reasons"] else ()
        readings = heard_here(written[i], a, b, sources[i], widths=widths)
        item["heard"] = {k: sorted(v) for k, v in sorted(readings.items())}
        item["slot"] = len(retained) + 1
        retained.append(item)
    return {"index": index, "cases": retained}


def _rivals(case):
    """If every lane heard a different sound, test for a false binary choice.

    The other readings are controls only. They can disprove a confident
    two-way edit but never introduce another spelling into the transcript.
    """
    heard = case.get("heard", {})
    distinct = {sounds(word) for word in heard}
    if len(distinct) < 3 or len(distinct) != sum(map(len, heard.values())):
        return []
    accepted = {sounds(word) for word in (case["word"], *case["alternatives"])}
    return [
        word
        for word in heard
        if name_index.HAN.fullmatch(word)
        and len(word) == len(case["word"])
        and sounds(word) not in accepted
    ]


def locate(rows, events, cases):
    """Measure only the target sound, with enough context to tell word edges apart."""
    work = []
    for c in cases:
        i = c["id"]
        event = events[i]
        line = event["selected"]
        a = len(letters(line[: c["start"]]))
        b = a + len(letters(c["word"]))
        try:
            starts, ends = edited_clock(rows[i], event.get("before_editor", line), line)
            if b > len(starts) or starts[a] >= ends[b - 1]:
                raise ValueError("no time anchor")
        except (IndexError, ValueError):
            c["state"] = "unscorable"
            continue
        c.update(begin=starts[a], end=ends[b - 1])
        c["rivals"] = _rivals(c)
        work.append(
            {
                "slot": c["slot"],
                "begin": c["begin"],
                "end": c["end"],
                "names": [c["word"], *c["alternatives"], *c["rivals"]],
                "left": letters(line)[:a][-2:],
                "right": letters(line)[b : b + 2],
            }
        )
    return work


def measure(job, tasks):
    if not tasks:
        return {}
    binary = phonetic_evidence.backend()
    if not binary:
        return {t["slot"]: {"state": "no_worker"} for t in tasks}
    model = align.one / "models" / paired.MODEL
    weights = [
        (model / filename).stat()
        for filename in ("vocab.json", "config.json", "model.safetensors")
    ]
    key = dialogue.signature(
        [
            "name-ctc-v3",
            job.audio_hash,
            binary[1],
            [(t.st_size, t.st_mtime_ns) for t in weights],
            tasks,
        ]
    )
    path = job.work / "timings" / "names" / (key + ".json")
    if job.opts.caches and path.is_file():
        try:
            saved = json.loads(path.read_text("utf8"))
            if (
                saved["key"] == key
                and dialogue.signature(saved["scores"]) == saved["sha"]
            ):
                job.cache_hits += 1
                return {int(k): v for k, v in saved["scores"].items()}
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
    result = phonetic_evidence.score(
        binary, job.wav, job.samples, tasks, job.check_stopped
    )
    saved = {str(k): v for k, v in result.items()}
    dialogue.save(path, {"key": key, "scores": saved, "sha": dialogue.signature(saved)})
    return result


def resolve(events, report, cases, scores):
    """Commit disjoint, time-anchored candidates once. Preserve the writer's original."""
    edits = defaultdict(list)
    for c in cases:
        result = scores.get(c["slot"], {})
        c.setdefault("state", "unscorable")
        c.update(result)
        if result.get("state") != "supported":
            continue
        names = [c["word"], *c["alternatives"]]
        winner = result.get("winner")
        if type(winner) is int and len(names) <= winner < len(names) + len(
            c.get("rivals", ())
        ):
            c["state"] = "other_reading"
            continue
        if type(winner) is not int or not 0 <= winner < len(names):
            c["state"] = "invalid"
            continue
        if winner:
            if names[winner] in c.get("references", {}):
                c["state"] = "reference_only"
                continue
            # e.g. a sound can disprove the writer but still admit several
            # spellings. Do not infer orthography from an acoustic score.
            ambiguous = sorted(
                v
                for v in c.get("heard", {})
                if v != letters(names[winner])
                and sounds(v) == sounds(letters(names[winner]))
            )
            if ambiguous:
                c.update(state="spelling_conflict", also_heard=ambiguous)
                continue
            if any(
                phonetic_evidence.accent_overlap(names[winner], other)
                for j, other in enumerate(names)
                if j != winner
            ):
                c["state"] = "near_sound"
                continue
            c["proposal"] = names[winner]
            edits[c["id"]].append(c)
    applied = []
    for i, group in edits.items():
        ev = events[i]
        line = ev["selected"]
        group.sort(key=lambda c: c["start"])
        if any(a["stop"] > b["start"] for a, b in itertools.pairwise(group)) or any(
            line[c["start"] : c["stop"]] != c["word"] for c in group
        ):
            for c in group:
                c["state"] = "overlap"
            continue
        text = line
        for c in reversed(group):
            text = text[: c["start"]] + c["proposal"] + text[c["stop"] :]
        if not letters(text):
            continue
        ev.setdefault("before_editor", line)
        ev.update(
            before_names=line,
            selected=text,
            changed=letters(text) != letters(ev["input"]),
            edited=True,
        )
        changes = []
        for c in group:
            changes.append(
                {
                    "id": i,
                    "old": c["word"],
                    "new": c["proposal"],
                    "start": c["begin"],
                    "end": c["end"],
                    "margin": c["margin"],
                }
            )
            if _ADDED not in c.get("reasons", ()) and c["proposal"] not in report["keep"]:
                report["keep"].append(c["proposal"])
        breaks = []
        for j, part in report["breaks"]:
            if i != j:
                breaks.append([j, part])
                continue
            if not part or line.count(part) != 1:
                continue
            edge = line.index(part) + len(part)
            if any(c["start"] < edge < c["stop"] for c in group):
                continue
            edge += sum(
                len(c["proposal"]) - len(c["word"]) for c in group if c["stop"] <= edge
            )
            if text.count(text[:edge]) == 1:
                breaks.append([i, text[:edge]])
        report["breaks"] = breaks
        report["pending"] = [
            q for q in report["pending"] if q["id"] != i or q["raw"] in text
        ]
        applied.extend(changes)
    return applied


def unresolved(cases, final, *, grounded=None):
    """Show a pair once, only when both spellings actually survived in the film."""
    seen = set()
    for c in cases:
        if not {"同音专名并存", "同一听法多种改写"}.intersection(c.get("reasons", ())):
            continue
        if c["state"] == "supported" or c["id"] not in final.get(c["word"], ()):
            continue
        for other in c["alternatives"]:
            if grounded is not None and (c["id"], c["word"], other) not in grounded:
                continue
            key = tuple(sorted((other, c["word"])))
            if key in seen or not any(i != c["id"] for i in final.get(other, ())):
                continue
            seen.add(key)
            yield {"id": c["id"], "raw": c["word"], "guess": other}


def _unresolved_references(cases, final):
    """Only surface a recurring, unresolved discrepancy once to the viewer."""
    seen = set()
    for c in cases:
        ids = final.get(c["word"], ())
        if c["state"] == "supported" or c["id"] not in ids or len(ids) < 2:
            continue
        for other, host in c.get("references", {}).items():
            key = (c["word"], other)
            if key not in seen:
                seen.add(key)
                yield {"id": c["id"], "raw": c["word"], "guess": other, "source": host}


def review(job, rows, events, report, terms):
    """Check sounds first, then adjudicate same-sounding spellings in context."""
    from . import localized_names

    terms = tuple(
        dict.fromkeys(
            [
                *terms,
                *job.probe.get("evidence", {}),
                *job.prep.get("subjects", []),
                *getattr(job.opts, "strong", ()),
                *getattr(job.opts, "terms", ()),
            ]
        )
    )
    result = discover(rows, events, report, terms, getattr(job, "review_plan", {}))
    cases = result["cases"]
    by_id = {ev["id"]: ev for ev in events}
    tasks = locate({row["id"]: row for row in rows}, by_id, cases)
    scores = {}
    if tasks:
        job.advance("export", 0.29, f"本机正在复核 {len(tasks)} 处专名读音")
        try:
            scores = measure(job, tasks)
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
            job.alerts.append("本地读音比对不可用，已保留主审稿。")
            scores = {v["slot"]: {"state": "unavailable"} for v in tasks}
    job.check_stopped()
    result["applied"] = resolve(by_id, report, cases, scores)
    localized = localized_names.review(job,rows,events,report)
    result["localized"] = localized
    # The layout stage receives the editorial keep list, but not necessarily
    # the subject list or corroborated spellings from the search stage.
    # Only protect terms actually present. Never insert a missing term.
    present = {t for t in terms if t in result["index"]}
    report["keep"] = list(
        dict.fromkeys(
            [
                *report["keep"],
                *(
                    t
                    for t in terms
                    if t in present and any(t in e["selected"] for e in events)
                ),
            ]
        )
    )
    result["status"] = (
        "compared"
        if any("log_support" in c for c in cases)
        else ("index_only" if cases else "no_conflict")
    )
    result["checked"] = sum("log_support" in c for c in cases)
    result["unavailable"] = any(
        c["state"] in ("no_worker", "unavailable") for c in cases
    )
    result["tied"] = sum(
        c["state"] in ("homophones", "spelling_conflict") for c in cases
    )
    result["protected"] = sum(
        c["state"] in ("near_sound", "ambiguous_reading") for c in cases
    )
    names = {v for c in cases for v in (c["word"], *c["alternatives"])}
    names.update(p["zh"] for p in localized["aliases"])
    result["final"] = {
        name: [i for i, e in by_id.items() if any(occurrences(e["selected"], name))]
        for name in sorted(names)
    }
    references = list(_unresolved_references(cases, result["final"]))
    result["unresolved"] = localized["unresolved"] + list(unresolved(cases, result["final"])) + references
    result["audio"] = job.audio_hash
    dialogue.save(job.work / "片内专名复核.json", result)
    report["name_review"] = {
        k: result[k]
        for k in ("status", "checked", "tied", "protected", "applied", "unavailable")
    }
    report["name_review"]["candidates"] = len(cases)
    report["name_review"]["localized"] = localized
    # The full file is deliberately high recall. A common phrase can sound
    # like a name elsewhere without any actual disagreement at this time.
    # Auxiliary timing streams can nominate comparisons but should not send
    # users to a time where both full listeners and the writer already agree.
    grounded = {
        (c["id"], c["word"], other)
        for c in cases
        for other in c["alternatives"]
        if {"seed", "omni"}.intersection(c.get("heard", {}).get(letters(other), ()))
    }
    grounded.update(
        (q["id"], q["raw"], q.get("guess")) for q in report.get("pending", ())
    )
    report["name_review"]["unresolved"] = (
        localized["unresolved"] + list(unresolved(cases, result["final"], grounded=grounded))
        + references
    )
    return result
