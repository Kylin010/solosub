"""Catch substantial omissions and replay loops before picking between audio readings.

Match the same audio interval in several independent decoders. Never collapse
short exclamations, remove a repetition by pattern alone, or use a reference.
"""

from __future__ import annotations

from bisect import bisect_right

from rapidfuzz import fuzz
from rapidfuzz.distance import LCSseq, Levenshtein

from ..captions import align_chars, atoms, letters
from ..meaning_guard import changes, sounds
from ..word_evidence import options


def anomaly(primary, alternative, anchors, *, timing_only=False):
    a, b = letters(primary), letters(alternative)
    if len(b) < 32 or len(set(b)) < 10 or abs(len(a) - len(b)) < 18:
        return None
    if 0.73 * len(b) <= len(a) <= 1.24 * len(b):
        return None
    # Ensure the shorter portion agrees in order, excluding unrelated speakers.
    if a and LCSseq.similarity(a, b) < 0.83 * min(len(a), len(b)):
        return None
    witnesses = {}
    for name, s in anchors.items():
        z = letters(s)
        if len(z) < 24:
            continue
        support = Levenshtein.normalized_similarity(b, z)
        competing = Levenshtein.normalized_similarity(a, z)
        if support > 0.76 and support - competing >= 0.16:
            witnesses[name] = round(support, 4)
    if not witnesses:
        return None
    if "local" not in witnesses and not timing_only and (not a or a != b + b):
        return None
    if a == b + b:
        kind = "full-replay"
    elif len(a) < len(b):
        kind = "incomplete"
    else:
        n = len(a) - len(b)
        if not (a[:n] == a[-n:] or len(witnesses) >= 2):
            return None
        kind = "extra-text"
    return {
        "kind": kind,
        "from_chars": len(a),
        "to_chars": len(b),
        "support": witnesses,
    }


def before_alignment(heard, clocks):
    """Repair a replay on either lane *before* assigning times to its text.

    Only a whole repeated block corroborated by the peer and a timed decoder
    qualifies. Keep the original call and the lane's own case and punctuation.
    """
    fixed = {**heard, **{k: list(heard[k]) for k in ("seed", "omni")}}
    repairs = []
    for j, pair in enumerate(zip(heard["seed"], heard["omni"], strict=True)):
        for lane, row, other in (("seed", *pair), ("omni", *reversed(pair))):
            a, b = letters(row["text"]), letters(other["text"])
            if (
                len(b) < 32
                or a != b + b
                or (row["a"], row["b"]) != (other["a"], other["b"])
            ):
                continue
            left, right = row["a"] / 16000, row["b"] / 16000
            anchors = {}
            for name, words in clocks.items():
                anchors[name] = "".join(
                    t for start, end, t in words if left <= (start + end) / 2 < right
                )
                # Never erase genuine repetitions supported by a clock.
                if Levenshtein.normalized_similarity(a, letters(anchors[name])) >= 0.8:
                    break
            else:
                proof = anomaly(a, b, anchors)
                if not proof or proof["kind"] != "full-replay":
                    continue
                parts, count = [], 0
                for token, chars in atoms(row["text"]):
                    parts.append(token)
                    count += len(chars)
                    if count >= len(b):
                        break
                text = "".join(parts)
                if letters(text) != b:
                    continue
                fixed[lane][j] = {**row, "text": text, "replay_repaired": True}
                repairs.append(
                    dict(**proof, lane=lane, window=j, start=left, end=right)
                )
    return fixed, repairs


def blocks_by_time(streams, cuts):
    bounds = [end for _, end in cuts]

    def which(word):
        return min(len(bounds) - 1, bisect_right(bounds, (word[0] + word[1]) * 8000))

    blocks = [{m: [] for m in streams} for _ in cuts]
    for m, track in streams.items():
        for w in track:
            blocks[which(w)][m].append(w)
    return blocks, which


def _sound_locations(a, b):
    first, second = sounds(a), sounds(b)
    if len(first) != len(a) or len(second) != len(b):
        return []
    return [i for i in range(len(b) - len(a) + 1) if second[i : i + len(a)] == first]


def _onsets(tokens):
    for start, end, token in tokens:
        size = len(letters(token))
        for pos in range(size):
            yield start + (end - start) * pos / size


def _phonetic_fragment(group, lane, other, *, timing_only=False):
    """Locate a truncated reading without changing any of its characters.

    Require a unique run of matching syllables in the complete transcript,
    a literal witness at those times and corroboration for the full window.
    Only use a single clock for timing. Substitution needs both clocks.
    """
    texts = {
        k: letters("".join(w[2] for w in group.get(k, ()))) for k in (lane, other, "local", "asr")
    }
    a, b = texts[lane], texts[other]
    if not (8 <= len(a) < 0.73 * len(b) and len(b) >= 32 and len(b) - len(a) >= 18):
        return None
    if len(set(a)) < 4 or not texts["asr"]:
        return None
    # With no optional local decoder, only move an independently timed
    # fragment. Never authorize a whole-window substitution on this basis.
    single = not texts["local"]
    if single and (not timing_only or len(a) < 12):
        return None
    hits = _sound_locations(a, b)
    if len(hits) != 1:
        return None
    i = hits[0]
    spelling = b[i : i + len(a)]
    if spelling == a and not single and len(a) >= 20:
        return None
    if Levenshtein.normalized_similarity(a, spelling) < (0.75 if single else 0.6):
        return None
    # Test the longer reading against the same omission thresholds as
    # ordinary literal fragments. Also require a second timed source.
    proof = anomaly(spelling, b, {k: texts[k] for k in ("local", "asr")}, timing_only=single)
    if not proof or (not single and len(proof["support"]) != 2):
        return None
    if single and proof["support"]["asr"] < 0.82:
        return None
    full = _span(group[other], i, i + len(a))
    if not full or full[-1][1] - full[0][0] < 0.8:
        return None
    for clock in ("asr", "local"):
        if texts[clock].count(a) != 1:
            continue
        offset = texts[clock].index(a)
        check = _span(group[clock], offset, offset + len(a))
        if not check:
            continue
        # ASR word ends often include trailing silence. Check the onsets
        # throughout the run, rather than letting the final pause veto it.
        deltas = [abs(x - y) for x, y in zip(_onsets(check), _onsets(full), strict=True)]
        if (
            deltas[0] <= 0.55
            and deltas[-1] <= 0.55
            and sum(t <= 0.55 for t in deltas) >= 0.8 * len(deltas)
        ):
            return dict(**proof, match="phonetic", witness=clock, offset=i)
    return None


def align_fragments(streams, cuts):
    """A late fragment must not stretch back to the start of a long initial window."""
    from .timeline import pack, plain

    blocks, _ = blocks_by_time(streams, cuts)
    fixes = []
    for j, group in enumerate(blocks):
        for lane, other in (("seed", "omni"), ("omni", "seed")):
            text, peer = plain(group[lane]), plain(group[other])
            a, b = letters(text), letters(peer)
            if len(a) < 8 or len(a) >= len(b) * 0.73:
                continue
            phonetic = _phonetic_fragment(group, lane, other, timing_only=True)
            if not phonetic and len(a) < 20:
                continue
            evidence = phonetic or anomaly(
                text, peer, {k: plain(group[k]) for k in ("asr", "local")}
            )
            if not evidence or evidence["kind"] != "incomplete":
                continue
            if phonetic:
                first = phonetic["offset"]
                last = first + len(a)
                confidence = Levenshtein.normalized_similarity(a, b[first:last])
            else:
                span = fuzz.partial_ratio_alignment(a, b, score_cutoff=92)
                if not span or span.src_start != 0 or span.src_end != len(a):
                    continue
                first, last = span.dest_start, span.dest_end
                if b.count(b[first:last]) != 1 or len(_sound_locations(b[first:last], b)) > 1:
                    continue
                confidence = span.score / 100
            words = []
            for lo, hi, token in group[other]:
                chars = letters(token)
                width = (hi - lo) / max(1, len(chars))
                words.extend(
                    dict(text=c, start=lo + k * width, end=lo + (k + 1) * width)
                    for k, c in enumerate(chars)
                )
            window = words[first:last]
            if (
                not window
                or abs(window[0]["start"] - group[lane][0][0]) < 0.6
                and abs(window[-1]["end"] - group[lane][-1][1]) < 0.6
            ):
                continue
            if phonetic:
                # The one-to-one syllable map already accounts for repeated
                # characters. A second edit-distance pass can shift them.
                x, y = [q["start"] for q in window], [q["end"] for q in window]
            else:
                x, y, _ = align_chars(text, window, cuts[j][1] / 16000)
            if x[0] < cuts[j][0] / 16000 or y[-1] > cuts[j][1] / 16000:
                continue
            shifted = pack(text, x, y)
            if letters(plain(shifted)) != a:
                continue
            fixes.append(
                dict(
                    lane=lane,
                    window=j,
                    old_start=group[lane][0][0],
                    start=x[0],
                    end=y[-1],
                    matched=round(confidence, 4),
                    support=evidence["support"],
                    **({"match": "phonetic", "witness": phonetic["witness"]} if phonetic else {}),
                )
            )
            group[lane] = shifted
    return {key: [t for part in blocks for t in part[key]] for key in streams}, fixes


def assignments(streams, cuts, rows, *, targeted=False):
    """Resolve a broken window as a complete alternative, preserving its own timing."""
    blocks, which = blocks_by_time(streams, cuts)
    suspect = {}
    for j, group in enumerate(blocks):
        t = {name: "".join(w[2] for w in value) for name, value in group.items()}
        z = _phonetic_fragment(group, "seed", "omni") or anomaly(
            t["seed"], t["omni"], {k: t[k] for k in ("asr", "local")}
        )
        if z:
            suspect[j] = dict(**z, from_sec=cuts[j][0] / 16000, to_sec=cuts[j][1] / 16000)
    table = {}
    for row in rows:
        # Never silently carry a wholesale substitution into a different window.
        indices = {which(w) for m in ("seed", "omni") for w in row["words"][m]}
        if not indices or not indices.issubset(suspect) or not row["words"]["omni"]:
            continue
        phonetic = any(suspect[i].get("match") == "phonetic" for i in indices)
        if phonetic:
            # A good whole-window match does not license a stray game
            # voice inside it. Check each missing phrase at its own times.
            words = row["words"]["omni"]
            phrase = letters(row["texts"]["omni"])
            support = [
                Levenshtein.normalized_similarity(
                    phrase, _at(row["words"][k], words[0][0], words[-1][1])
                )
                for k in ("asr", "local")
            ]
            if not phrase or min(support) < 0.6 or max(support) < 0.85:
                continue
        if (
            (targeted or phonetic)
            and row["words"]["seed"]
            and all(suspect[i]["kind"] == "incomplete" for i in indices)
        ):
            # Only the truncated edge is broken. A missing beginning does
            # not invalidate later speech in the same recognition window.
            a, b = row["words"]["seed"], row["words"]["omni"]
            missing_edge = a[0][0] - b[0][0] > 0.25 or b[-1][1] - a[-1][1] > 0.25
            if not missing_edge or len(letters(row["texts"]["seed"])) >= len(
                letters(row["texts"]["omni"])
            ):
                continue
        table[row["id"]] = sorted(indices)
    return table, suspect


def _span(words, begin, end):
    """Slice a timed hypothesis without splitting a Latin word or a number."""
    offset = 0
    chosen = []
    for token in words:
        n = len(letters(token[2]))
        if begin <= offset and offset + n <= end:
            chosen.append(token)
        offset += n
    if chosen and len(letters("".join(t for _, _, t in chosen))) == end - begin:
        return chosen
    return []


def _at(words, start, end):
    return letters(
        "".join(t for a, b, t in words if start - 0.05 <= (a + b) / 2 <= end + 0.05)
    )


def _extract_reading(raw, target):
    """Return a verbatim, uniquely anchored span from the same model only."""
    text = letters(raw)
    if len(target) < 6 or text.count(target) != 1:
        return ""
    pos = text.index(target)
    part = _span([(0, 0, t) for t, _ in atoms(raw)], pos, pos + len(target))
    return "".join(t for _, _, t in part)


def edge_reading(row, votes, lane):
    """Keep the intact audio span. Recover a missing edge independently.

    An unrelated homophone in a reread must not veto a clear continuation.
    All new characters come from the same voice model's clear reread. Both
    clocks must support the phrase at that time, one with literal spelling.
    """
    peer = "omni" if lane == "seed" else "seed"
    reply = votes.get(lane, {}).get(str(row["id"]), {})
    if not reply.get("clear"):
        return None
    original = row["texts"][lane]
    raw, ref = letters(original), letters(row["texts"][peer])
    n, size = len(raw), len(ref)
    if n < 5 or size - n < 3 or ref.count(raw) != 1:
        return None
    reading = reply.get("text", "")
    candidate = letters(reading)
    if len(candidate) != size:
        return None
    if ref.startswith(raw):
        start, end, overlap = n, size, candidate[:n]
        if not overlap.endswith(raw[-3:]):
            return None
    elif ref.endswith(raw):
        start, end, overlap = 0, size - n, candidate[-n:]
        if not overlap.startswith(raw[:3]):
            return None
    else:
        return None
    if Levenshtein.distance(raw, overlap) > 1 or sounds(raw) != sounds(overlap):
        return None
    fragment = candidate[start:end]
    if not all("\u3400" <= c <= "\u9fff" for c in fragment) or sounds(fragment) != sounds(
        ref[start:end]
    ):
        return None
    anchor = _span(row["words"][peer], start, end)
    own = _span([(0, 0, t) for t, _ in atoms(reading)], start, end)
    if not anchor or not own:
        return None
    lo, hi = anchor[0][0], anchor[-1][1]
    support = {k: _at(row["words"].get(k, []), lo, hi) for k in ("asr", "local")}
    if (
        hi - lo < 0.3
        or fragment not in support.values()
        or not all(sounds(t) == sounds(fragment) for t in support.values())
    ):
        return None
    insert = "".join(t for _, _, t in own)
    text = (original + insert) if start else (insert + original)
    if letters(text) != (raw + fragment if start else fragment + raw):
        return None
    return text, dict(
        start=lo, end=hi, side="tail" if start else "head", lane=lane, heard=insert, clocks=support
    )


def resolve_edges(rows, decisions, votes, terms):
    """In a fallback window, let the missing model vote only on the recovered edge."""
    for row, record in zip(rows, decisions, strict=True):
        if record["route"] != "coverage" or record["selected"] != row["texts"]["omni"]:
            continue
        result = edge_reading(row, votes, "seed")
        if not result:
            continue
        candidate, proof = result
        original = record["selected"]
        if letters(candidate) == letters(original):
            continue
        # A verified name which the reread restores can be *new* to this
        # window. Still forbid loss of an existing term, number or action.
        if set(changes(original, candidate, terms)) - {"names"} or any(
            letters(original).count(letters(term)) > letters(candidate).count(letters(term))
            for term in terms
            if letters(term)
        ):
            continue
        record.update(
            selected=candidate,
            before_edge=original,
            edge_evidence=proof,
            changed=letters(candidate) != letters(row["texts"]["seed"]),
        )


def resolve_recovered_words(row, record, votes, terms):
    """Let a clear reread correct a character inside an otherwise complete fallback.

    Require the same edit at the same location in both clocks. Keep the
    fallback's punctuation and timing, and never resolve differing pronouns,
    quantities, names, actions or negation by this vote.
    """
    base = record["selected"]
    if (
        record["route"] != "coverage"
        or row["texts"]["seed"]
        or not base
        or base != row["texts"]["omni"]
    ):
        return
    reply = votes.get("seed", {}).get(str(row["id"]), {})
    if not reply.get("clear"):
        return
    sources = {
        "reread": reply.get("text", ""),
        "asr": row["texts"].get("asr", ""),
        "local": row["texts"].get("local", ""),
    }
    if not all(sources.values()):
        return
    raw = letters(base)
    families = {"reread": "seed", "asr": "asr", "local": "local"}
    matched = []
    for option in options(base, sources, families, limit=1):
        edit = option.edit
        i, j = edit.start, edit.stop
        old, new = raw[i:j], edit.replacement
        if (
            len(option.witnesses) != 3
            or len(old) != 1
            or len(new) != 1
            or sounds(old) != sounds(new)
            or any(c in "他她它牠祂的地得呢啊呀哦吧啦了" for c in old + new)
            or changes(base, option.text, terms)
        ):
            continue
        if i < 2 or j + 2 > len(raw):
            # An omitted window may start on a homophone. At an edge we
            # lack context on one side, so require whole-utterance agreement.
            expected = letters(option.text)
            peer = votes.get("omni", {}).get(str(row["id"]), {})
            if (
                len(raw) < 8
                or not all(letters(v) == expected for v in sources.values())
                or (peer.get("clear") and letters(peer.get("text", "")) != expected)
            ):
                continue
        left, right = raw[max(0, i - 2) : i], raw[j : j + 2]
        if raw.count(left + old + right) != 1 or any(
            letters(v).count(left + new + right) != 1 for v in sources.values()
        ):
            continue
        anchor = _span(row["words"]["omni"], i, j)
        if not anchor:
            continue
        start, end = anchor[0][0], anchor[-1][1]
        if not all(
            new in _at(row["words"].get(k, ()), start - 0.18, end + 0.18) for k in ("asr", "local")
        ):
            continue
        matched.append(
            (
                option.text,
                dict(
                    original=old,
                    spelling=new,
                    offset=i,
                    start=start,
                    end=end,
                    proof=list(option.witnesses),
                    rule="recovered-word",
                ),
            )
        )
    if len(matched) == 1:
        chosen, proof = matched[0]
        record.setdefault("spelling_evidence", []).append(proof)
        record.update(selected=chosen, before_recovered_word=base, changed=True)


def _isolated_fragment(row, lane, peer, reply):
    """Check whether a single stray glyph occupies the missing part of a draft.

    The intact part must occur verbatim in the same model's clear reread.
    The opposite lane supplies the span. Both clocks must hear that span,
    and neither may support the old glyph there.
    """
    if not reply.get("clear"):
        return False
    tokens = row["words"][lane]
    raw = letters(row["texts"][lane])
    key = letters(reply.get("text", ""))
    reference = letters(row["texts"][peer])
    if len(tokens) < 2 or len(raw) < 4 or len(key) < len(raw) + 5:
        return False
    for tail in (True, False):
        a, b, t = tokens[-1] if tail else tokens[0]
        gap = a - tokens[-2][1] if tail else tokens[1][0] - b
        stray = letters(t)
        if (
            gap < 0.35
            or len(stray) != 1
            or not "\u3400" <= stray <= "\u9fff"
            or stray in "啊哦哇呀嗯哈咦唉哎喂诶欸吧呢啦了嘛喵"
            or changes(stray, "", ())
        ):
            continue
        keep = raw[:-1] if tail else raw[1:]
        if key.count(keep) != 1 or not (key.startswith(keep) if tail else key.endswith(keep)):
            continue
        missing = key[len(keep) :] if tail else key[: -len(keep)]
        if stray in missing or reference.count(missing) != 1:
            continue
        if not (
            reference.endswith(keep[-2:] + missing)
            if tail
            else reference.startswith(missing + keep[:2])
        ):
            continue
        lo = reference.index(missing)
        window = _span(row["words"][peer], lo, lo + len(missing))
        if not window or not window[0][0] <= a < b <= window[-1][1]:
            continue
        start, end = window[0][0], window[-1][1]
        if all(
            stray not in _at(row["words"].get(k, ()), a - 0.25, b + 0.25)
            and Levenshtein.normalized_similarity(
                missing, _at(row["words"].get(k, ()), start - 0.10, end + 0.12)
            )
            >= 0.8
            for k in ("asr", "local")
        ):
            return True
    return False


def retain_timing(row,record,starts,ends):
    """Restoring the end of a sentence must not reset its intact beginning.

    Only transfer original text with both clock tracks confirming the same
    unique occurrence. An insertion stays on the track that supplied it.
    """
    from .timeline import selected_clock

    prior=record.get("before_coverage","")
    old,new=letters(prior),letters(record["selected"])
    if not old or not record.get("restored_spans") or any(
        s.get("kind")=="fragment" for s in record["restored_spans"]
    ):
        return
    edits=list(Levenshtein.opcodes(old,new))
    if any(op not in ("equal","insert") for op,*_ in edits):
        return
    lane=next((k for k in ("seed","omni") if letters(row["texts"].get(k,""))==old and row["words"].get(k)),None)
    if not lane:
        return
    x,y=selected_clock({**row,"words":{lane:row["words"][lane]}},prior)
    retained=[]
    for op,i,j,a,b in edits:
        part=old[i:j]
        if op!="equal" or len(part)<3 or new.count(part)!=1:
            continue
        if max(abs(starts[a]-x[i]),abs(ends[b-1]-y[j-1]))<.30:
            continue
        if (a and ends[a-1]>x[i]) or (b<len(new) and y[j-1]>starts[b]):
            continue
        for key in ("asr","local"):
            stream=row["words"].get(key,[])
            text=letters("".join(t for _,_,t in stream))
            if text.count(part)!=1:
                break
            pos=text.index(part)
            segment=_span(stream,pos,pos+len(part))
            if (not segment or abs(segment[0][0]-x[i])>.24 or abs(segment[-1][1]-y[j-1])>.28):
                break
        else:
            retained.append(dict(lane=lane,index=a,chars=b-a,previous=starts[a],start=x[i],end=y[j-1]))
            starts[a:b],ends[a:b]=x[i:j],y[i:j]
    if retained:
        record["retained_timing"]=retained


def recovered_preview(rows, votes, lane):
    """Rebuild holes in a comparison track using that model's own readings.

    Peers can supply timing evidence, never transcript characters. Only change
    incomplete intervals, leave the actual first pass intact for comparison.
    """
    from .timeline import selected_clock, pack

    peer = "omni" if lane == "seed" else "seed"
    track, recovered = [], []
    for row in rows:
        words = row["words"][lane]
        raw = letters(row["texts"][lane])
        reference = letters(row["texts"][peer])
        i = row["id"]
        if len(reference) > len(raw) and (not raw or len(reference) - len(raw) >= 3):
            reply = votes.get(lane, {}).get(str(i), {})
            text = reply.get("text", "") if reply.get("clear") else ""
            method = "rehear"
            if len(letters(text)) < len(reference) * 0.75:
                # A response can contain two adjacent lines under just one ID.
                # It was excluded from voting. Only extract a literal match with
                # separately timed support, never reuse it as a second vote.
                for owner, phrase in votes.get("displaced", {}).get(lane, {}).items():
                    if abs(int(owner) - i) > 3:
                        continue
                    candidate = _extract_reading(phrase, reference)
                    if candidate and any(
                        fuzz.ratio(reference, letters(row["texts"].get(k, ""))) >= 40
                        for k in ("asr", "local")
                    ):
                        text = candidate
                        method = "aligned-reread"
                        break
            key = letters(text)
            if raw and raw not in key:
                edge = edge_reading(row, votes, lane)
                if edge:
                    text, _ = edge
                    key = letters(text)
                    method = "edge-reread"
                elif method == "rehear" and _isolated_fragment(row, lane, peer, reply):
                    method = "isolated-fragment"
            if (
                key
                and len(key) > len(raw)
                and (not raw or raw in key or method == "isolated-fragment")
                and (
                    fuzz.ratio(key, reference) >= 80
                    or len(reference) <= 2
                    and reference in key
                    and len(key) <= 3
                )
            ):
                try:
                    x, y = selected_clock(row, text)
                    replacement = pack(text, x, y)
                except ValueError:
                    replacement = []
                if replacement:
                    words = replacement
                    recovered.append(dict(id=i, method=method, start=x[0], end=y[-1]))
        track.extend(words)
    return track, recovered


def uncovered(streams, seq, duration):
    """Check actual display gaps, including the opening and closing of a clip.

    Only flag a gap with time-localized agreement. A single decoder, or game
    sound with no foreground transcription, is not enough to invent subtitles.
    """
    findings = []
    ends = [0.0, *(b for _, b, _ in seq)]
    starts = [*(a for a, _, _ in seq), duration]
    gaps = [(a, b) for a, b in zip(ends, starts) if b - a >= 0.55]
    if not gaps:
        return findings
    by_end = [b for a, b in gaps]
    buckets = [{key: [] for key in streams} for _ in gaps]
    for lane, words in streams.items():
        for a, b, t in words:
            center = (a + b) / 2
            i = bisect_right(by_end, center)
            if i < len(gaps) and gaps[i][0] + 0.04 <= center < gaps[i][1] - 0.04:
                buckets[i][lane].append(t)
    for (a, b), bucket in zip(gaps, buckets):
        snippets = {name: letters("".join(tokens)) for name, tokens in bucket.items()}
        for lane in ("seed", "omni"):
            fragment = snippets.get(lane, "")
            if len(fragment) < 3:
                continue
            corroborated = [
                k
                for k, v in snippets.items()
                if k != lane and Levenshtein.normalized_similarity(fragment, v) >= 0.75
            ]
            if len(corroborated) >= 2:
                findings.append(
                    dict(
                        start=round(a, 3),
                        end=round(b, 3),
                        lane=lane,
                        reasons=["多路识别提示此处可能漏句，请复听"],
                    )
                )
                break
    return findings


def restore_omissions(row, selected, confirmation, *, separate_voices=False, terms=()):
    """Only restore missing speech anchored at the same time in other readings.

    A phrase can straddle a healthy cut and a failed cut. Check the omitted
    portion independently, keeping every chosen character and its spelling.
    """
    base = letters(selected)
    best = selected
    proof = []
    for lane in ("seed", "omni"):
        full = letters(row["texts"][lane])
        if len(full) - len(base) < 3:
            continue
        if (
            separate_voices
            and not base
            and len(full) >= 8
            and not row["words"].get("local")
            and row["words"].get(lane)
            and not row["words"].get("seed" if lane == "omni" else "omni")
        ):
            # Two independent clear re-listens can confirm speech when
            # SenseVoice is not installed. The clock cannot add words.
            other = "seed" if lane == "omni" else "omni"
            own, peer = (letters(confirmation.get(k, "")) for k in (lane, other))
            span = row["words"][lane]
            lo, hi = span[0][0], span[-1][1]
            clock = _at(row["words"].get("asr", []), lo, hi)
            if (
                hi - lo >= 1
                and full == own
                and Levenshtein.distance(peer, full) <= 1
                and Levenshtein.normalized_similarity(clock, full) >= 0.75
                and not changes(peer, full, terms)
            ):
                return row["texts"][lane], [
                    dict(
                        lane=lane,
                        start=lo,
                        end=hi,
                        chars=len(full),
                        support={
                            "asr": round(Levenshtein.normalized_similarity(clock, full), 3),
                            lane: 1.0,
                            other: round(Levenshtein.normalized_similarity(peer, full), 3),
                        },
                        kind="fragment",
                    )
                ]
        if base and LCSseq.similarity(base, full) < 0.8 * len(base):
            # A single isolated reaction sometimes covers a whole sentence on
            # one bad lane. Require an independent clock and a second hearing
            # before replacing a conflicting fragment rather than extending it.
            if (
                len(base) > 3
                or len(full) < max(8, 3 * len(base))
                or any(letters(t) == base for t in confirmation.values())
            ):
                continue
            anchors = {
                key: Levenshtein.normalized_similarity(
                    letters(row["texts"].get(key, "")), full
                )
                for key in ("asr", "local")
            }
            repeats = {
                key: Levenshtein.normalized_similarity(letters(t), full)
                for key, t in confirmation.items()
            }
            strong = sum(x >= 0.75 for x in anchors.values())
            heard = sum(x >= 0.9 for x in repeats.values())
            if not (
                strong
                and heard
                and strong + heard >= 3
                and max(anchors.values()) >= 0.9
            ):
                continue
            words = row["words"][lane]
            if (
                words
                and words[-1][1] - words[0][0] >= 1
                and len(full) > len(letters(best))
            ):
                best = row["texts"][lane]
                proof = [
                    dict(
                        lane=lane,
                        start=words[0][0],
                        end=words[-1][1],
                        chars=len(full),
                        support={**anchors, **repeats},
                        kind="fragment",
                    )
                ]
            continue
        other = "seed" if lane == "omni" else "omni"
        candidate = selected
        repairs = []
        for tag, i, j, lo, hi in reversed(Levenshtein.opcodes(base, full)):
            if tag != "insert" or hi - lo < 3:
                continue
            clip = _span(row["words"][lane], lo, hi)
            if not clip:
                continue
            start, end = clip[0][0], clip[-1][1]
            if end - start < 0.45:
                continue
            part = full[lo:hi]
            evidence = {}
            for track in ("asr", "local", other):
                aligned = _at(row["words"].get(track, ()), start, end)
                score = Levenshtein.normalized_similarity(part, aligned)
                if score >= 0.75 and (len(part) >= 6 or part == aligned):
                    evidence[track] = round(score, 3)
            if part in letters(confirmation.get(other, "")):
                evidence.setdefault(other, 1.0)
            if len(evidence) < 2 or not ({"asr", "local"} & evidence.keys()):
                continue
            # Insert between atoms only. Do not replace a shorter legitimate
            # reading, or let a repeat at a different timestamp donate words.
            chunks = atoms(candidate)
            offset = 0
            pos = 0
            while pos < len(chunks) and offset < i:
                offset += len(chunks[pos][1])
                pos += 1
            if offset != i:
                continue
            words = "".join(t for _, _, t in clip)
            joined = (
                "".join(t for t, _ in chunks[:pos])
                + words
                + "".join(t for t, _ in chunks[pos:])
            )
            if (
                letters(joined)
                != letters(candidate)[:i] + part + letters(candidate)[i:]
            ):
                continue
            candidate = joined
            repairs.append(
                dict(lane=lane, start=start, end=end, chars=len(part), support=evidence)
            )
        if repairs and len(letters(candidate)) > len(letters(best)):
            best = candidate
            proof = repairs[::-1]
    return best, proof
