"""Use independent clocks for every hypothesis. Text selection never invents times."""

from __future__ import annotations

import json
import math
import re
import unicodedata
import wave
from contextlib import contextmanager
from threading import Lock
from concurrent.futures import as_completed
from pathlib import Path
from statistics import median

import numpy as np

from .. import dialogue, paired, runs, transcript_guard
from ..align import align_one
from ..captions import align_chars, atoms, letters
from ..cli import alignment_slots, blob_at
from .intake import SR, checksum


def plain(tokens):
    return "".join(x[2] for x in tokens).strip()


def pack(text, starts, ends):
    tokens = []
    n = 0
    for value, chars in atoms(text):
        k = n + len(chars)
        if k > n:
            tokens.append([float(starts[n]), float(ends[k - 1]), value])
        n = k
    if n != len(starts) or n != len(ends):
        raise ValueError("字时间线长度不符。")
    return tokens


def local_clock(job):
    root = job.opts.local
    if root is None:
        return []
    import sherpa_onnx as so

    root = Path(root).resolve()
    model = root / "model.int8.onnx"
    vocab = root / "tokens.txt"
    if not model.is_file() or not vocab.is_file():
        raise ValueError("本地 SenseVoice 目录缺少 model.int8.onnx 或 tokens.txt。")
    stamp = [checksum(model), checksum(vocab), so.__version__]

    def compute():
        engine = so.OfflineRecognizer.from_sense_voice(
            model=str(model),
            tokens=str(vocab),
            language="zh",
            use_itn=True,
            provider="cpu",
            num_threads=2,
        )
        out = []
        with wave.open(str(job.wav), "rb") as wav:
            for a, b in job.small:
                wav.setpos(a)
                pcm = (
                    np.frombuffer(wav.readframes(b - a), "<i2").astype(np.float32)
                    / 32768
                )
                stream = engine.create_stream()
                stream.accept_waveform(SR, pcm)
                engine.decode_stream(stream)
                r = stream.result
                for i, (tok, sec) in enumerate(
                    zip(r.tokens, r.timestamps, strict=True)
                ):
                    word = tok.lstrip("▁")
                    if not letters(word):
                        continue
                    end = (
                        r.timestamps[i + 1] if i + 1 < len(r.timestamps) else sec + 0.18
                    )
                    left = max(a / SR, a / SR + sec - 0.035)
                    right = min(b / SR, a / SR + min(sec + 0.27, max(end, sec + 0.035)))
                    if right > left:
                        out.append(dict(text=word, start=left, end=right))
        return {"words": out}

    def recognize():
        with runs.model_call("local", "SenseVoice"):
            return compute()

    return job.call("local-clock", [job.audio_hash, *stamp], recognize)["words"]


def cloud_clock(heard):
    out = []
    for response in heard["clock"]:
        offset = response["a"] / SR
        duration = (response["b"] - response["a"]) / SR
        for w in response.get("words", []):
            if not 0 <= w["start"] < w["end"] <= duration + 0.2 or not letters(
                w["text"]
            ):
                continue
            out.append(
                dict(
                    text=w["text"],
                    start=offset + w["start"],
                    end=offset + min(w["end"], duration),
                )
            )
    return sorted(out, key=lambda v: v["start"])


def tokenize_clock(words):
    return [[x["start"], x["end"], x["text"]] for x in words if letters(x["text"])]


def _target(job, provider, row, peers):
    text = transcript_guard.inspect_intro(row["text"], peers).text
    folder = job.work / "timings" / provider / f"{row['index']:04}"
    if row.get("replay_repaired"):
        folder = folder / "single"
    return folder, text


def _pack_timed(row, text, words):
    seconds = (row["b"] - row["a"]) / SR
    starts, ends, _ = align_chars(text, words, seconds)
    offset = row["a"] / SR
    return pack(text, [offset + s for s in starts], [offset + e for e in ends])


def timed(job, provider, row, peers):
    folder, text = _target(job, provider, row, peers)
    if not letters(text):
        return []
    audio = blob_at(job.wav, row["a"], row["b"])
    elapsed = align_one(folder, audio, text)
    if elapsed < 0:
        raise ValueError(
            f"本地字对齐失败，已保留 {provider} 第 {row['index'] + 1} 段初稿。"
        )
    words = json.loads((folder / "block.aligned.timeline.json").read_text("utf8"))[
        "words"
    ]
    return _pack_timed(row, text, words)


def _time_both(job, binary, primary, peer, *, prefetch=False):
    pair = (primary, peer)
    lanes = (("seed", primary, [peer["text"]]), ("omni", peer, [primary["text"]]))
    targets = [_target(job, *lane) for lane in lanes]
    # Preserve existing individually cached alignments, including interrupted
    # work. A different crop must always go through its own acoustic pass.
    if (
        all(primary[k] == peer[k] for k in ("index", "a", "b"))
        and all(letters(text) and not (folder / "ok.json").exists() for folder, text in targets)
    ):
        audio = blob_at(job.wav, primary["a"], primary["b"])
        folder = job.work / "timings" / "paired" / f"{primary['index']:04}"
        results = paired.two_tracks(
            binary, folder, audio, [t for _, t in targets], (primary["b"] - primary["a"]) / SR
        )
        if results is not None:
            return tuple(
                _pack_timed(row, text, words)
                for row, (_, text), words in zip(pair, targets, results, strict=True)
            )
    if not prefetch:
        return tuple(timed(job, *lane) for lane in lanes)


@contextmanager
def during_listening(job):
    """Overlap one local acoustic pass with network latency. No additional API work.

    The normal alignment stage always checks both text hashes and the exact WAV.
    If duplicate rescue changes a draft, any speculative result misses the cache.
    """
    binary = paired.worker() if job.opts.production and not job.opts.cached_only else None
    if not binary:
        yield None
        return
    waiting = {}
    lock = Lock()
    pool = runs.Pool(max_workers=1)

    def prepare(first, second):
        try:
            _time_both(job, binary, first, second, prefetch=True)
        except (OSError, ValueError, RuntimeError):
            # A failed optimisation never suppresses the regular aligner.
            return

    def offer(lane, item):
        if lane not in ("seed","omni"):
            return
        index = item["index"]
        if (job.work / "timings" / "paired" / f"{index:04}" / "pair.json").is_file():
            return
        with lock:
            pair = waiting.setdefault(index, {})
            pair[lane] = item
            if len(pair) == 2:
                waiting.pop(index)
                pool.submit(prepare, pair["seed"], pair["omni"])

    try:
        yield offer
    finally:
        # Keep the WAV alive for the current pass only. Remaining tasks will
        # use the normal alignment pool after long repeated clips are repaired.
        pool.shutdown(wait=True, cancel_futures=True)


def align_all(job, heard):
    if set(heard) < {"seed", "omni", "clock"}:
        raise ValueError("原声初稿不完整。")
    if len(heard["seed"]) != len(heard["omni"]) or len(job.cuts) != len(heard["seed"]):
        raise ValueError("分段数量不一致，不能合并。")
    q31 = cloud_clock(heard)
    with runs.Pool(max_workers=min(2, alignment_slots())) as pool:
        local = pool.submit(local_clock, job)
        if job.opts.production:
            from .coverage import before_alignment

            # Wait for local evidence only when a long replay is plausible.
            if any(
                min(x, y) >= 32 and max(x, y) == min(x, y) * 2
                for x, y in (
                    (len(letters(a["text"])), len(letters(b["text"])))
                    for a, b in zip(heard["seed"], heard["omni"], strict=True)
                )
            ):
                heard, job.repaired = before_alignment(
                    heard,
                    {
                        "asr": tokenize_clock(q31),
                        "local": tokenize_clock(local.result()),
                    },
                )
                if job.repaired:
                    job.tell(
                        f"已在字级对齐前校正 {len(job.repaired)} 处整段重复，原始回执已保留。"
                    )
        binary = paired.worker()
        if binary:
            pairs = [
                pool.submit(_time_both, job, binary, primary, peer)
                for primary, peer in zip(heard["seed"], heard["omni"], strict=True)
            ]
            all_jobs = [*pairs, local]
        else:
            jobs = {
                k: [
                    pool.submit(timed, job, k, r, [heard[other][j]["text"]])
                    for j, r in enumerate(heard[k])
                ]
                for k, other in (("seed", "omni"), ("omni", "seed"))
            }
            all_jobs = [*jobs["seed"], *jobs["omni"], local]
        for n, future in enumerate(as_completed(all_jobs), 1):
            future.result()
            job.advance(
                "align", n / len(all_jobs), f"本地时间对齐 · {n} / {len(all_jobs)} 组"
            )
        if binary:
            tracks = {k: [t for f in pairs for t in f.result()[index]]
                      for index, k in enumerate(("seed", "omni"))}
        else:
            tracks = {k: [t for f in fs for t in f.result()] for k, fs in jobs.items()}
        sv = local.result()
    tracks["asr"] = tokenize_clock(q31)
    tracks["local"] = tokenize_clock(sv)
    if job.opts.production:
        from .coverage import align_fragments

        tracks, job.partial_timing = align_fragments(tracks, job.cuts)
    dialogue.save(
        job.work / "字时间.json",
        dict(
            audio=job.audio_hash,
            streams=tracks,
            providers=job.window_key,
            repairs=job.repaired,
            partial_timing=job.partial_timing,
        ),
    )
    return tracks, {"sensevoice": sv, "qwen": q31}


class AlignmentError(ValueError):
    """No ordering can place each token inside its own time range."""

    def __init__(self, lane, index, seconds):
        self.lane, self.index = lane, index
        at = max(0, int(seconds)) if math.isfinite(seconds) else 0
        self.at = f"{at // 60:02d}:{at % 60:02d}"
        super().__init__(f"{self.at} 附近的语音暂时无法对齐。")


def _lane_points(lane, tokens, duration):
    """Choose ordered grouping points inside the original, possibly nested, spans."""
    # A short syllable interpolated inside its predecessor may have an earlier
    # midpoint. Reserve space for later tokens before walking forward in text
    # order. Only the grouping keys change, never the clocks used for export.
    limit = duration
    centers = [0.0] * len(tokens)
    for i in range(len(tokens) - 1, -1, -1):
        a, b, text = tokens[i]
        limit = min(limit, b)
        if (
            not (math.isfinite(a) and math.isfinite(b) and letters(text))
            or max(a, 0) > limit
        ):
            raise AlignmentError(lane, i, a)
        centers[i] = min((a + b) / 2, limit)
    previous = 0.0
    for i, mid in enumerate(centers):
        previous = max(previous, mid)
        yield previous, lane, i


def _cut_preferences(points, streams):
    """Use token and punctuation evidence only for slicing long audio windows.

    This is a soft preference on sample cuts. It never changes a token, its
    time or any model's wording. Real silence remains a hard boundary.
    """
    from ..captions import jieba

    scores = [0.0] * (len(points) + 1)
    positions = {(lane, index): i for i, (_, lane, index) in enumerate(points)}
    for key in ("seed", "omni"):
        words = streams.get(key)
        if not words:
            continue
        ends = {b for _, _, b in jieba.tokenize("".join(t for _, _, t in words), HMM=False)}
        cursor = 0
        for j in range(len(words)-1):
            _, end, token = words[j]
            cursor += len(token)
            after, _, other = words[j+1]
            if after - end > 0.45:
                continue
            a, b = positions[key,j]+1, positions[key,j+1]+1
            left, right = token.rstrip(), other.lstrip()
            weight = 0
            if left.endswith(("。", "！", "？", "!", "?", "；", ";")):
                weight = 0.074
            elif left.endswith(("，", ",")):
                weight = 0.044
            elif left[-1:].isnumeric() and right[:1].isnumeric():
                weight = -0.19
            elif cursor not in ends:
                weight = -0.07
            scores[a] += weight
            scores[b] -= weight
    running = 0.0
    for i in range(len(points)):
        running += scores[i]
        scores[i] = running
    return scores


def phrases(streams, duration, *, word_aware=False):
    points = sorted(
        point
        for lane, tokens in streams.items()
        for point in _lane_points(lane, tokens, duration)
    )
    if not points:
        return []
    preference = _cut_preferences(points,streams) if word_aware else None
    clusters = []
    for mid, m, i in points:
        if not clusters or mid - clusters[-1][-1][0] > 0.61:
            clusters.append([])
        clusters[-1].append((mid, m, i))

    def split(part, relative):
        if part[-1][0] - part[0][0] <= 7.5:
            yield part
            return
        center = (part[-1][0] + part[0][0]) / 2
        i = max(
            range(1, len(part)),
            key=lambda k: (
                part[k][0] - part[k - 1][0] - 0.026 * abs(center - part[k][0])
                + (preference[relative+k] if preference else 0)
            ),
        )
        yield from split(part[:i], relative)
        yield from split(part[i:], relative+i)

    groups = []
    relative = 0
    for cluster in clusters:
        groups.extend(split(cluster,relative))
        relative += len(cluster)
    limits = (
        [0.0]
        + [(l[-1][0] + r[0][0]) / 2 for l, r in zip(groups, groups[1:])]
        + [duration]
    )
    rows = []
    for i, group in enumerate(groups):
        gathered = {k: [] for k in streams}
        for _, k, j in group:
            gathered[k].append(streams[k][j])
        nonempty = [v for v in gathered.values() if v]
        b = max(limits[i], min(group[0][0], median(x[0][0] for x in nonempty)) - 0.24)
        e = min(
            limits[i + 1], max(group[-1][0], median(x[-1][1] for x in nonempty)) + 0.26
        )
        if not b < e:
            raise ValueError("发言窗口为空。")
        rows.append(
            dict(
                id=i + 1,
                lo=limits[i],
                hi=limits[i + 1],
                b=b,
                e=e,
                words=gathered,
                texts={k: plain(v) for k, v in gathered.items()},
            )
        )
    for key, tokens in streams.items():
        used = [v for row in rows for v in row["words"][key]]
        if used != list(tokens):
            raise ValueError("对齐后有字幕缺失，已保留原始听稿。请检查所选音轨。")
    return rows


def edited_clock(row, original, text):
    """Project editorial spellings onto the recorded intervals of their spoken form.

    A short numeric or foreign name may share no written characters with
    the audio transcript. The temporal extent still comes from that recording.
    """
    from difflib import SequenceMatcher
    from rapidfuzz.distance import Levenshtein

    prior, target = letters(original), letters(text)
    # A number rendered as digits can make the wrong *words* look closer to
    # the approved line. Prefer a fully matching reading after number display
    # conversion, then project only the number onto its own measured span.
    numeric_reading = None
    if any(ch.isdecimal() for ch in target):
        from .numeric_units import read_chinese_number

        pieces = re.split(r"(\d+)", target)
        pattern = re.compile(
            "".join(r"([零〇一二两三四五六七八九十百千0-9]+)" if j % 2 else re.escape(part)
                    for j, part in enumerate(pieces))
        )
        for lane in row["words"].values():
            if not lane:
                continue
            heard = letters(plain(lane))
            if heard == target:
                return selected_clock(row, text)
            if numeric_reading is None and (match := pattern.fullmatch(heard)):
                if all(read_chinese_number(value) == written
                       for value, written in zip(match.groups(), pieces[1::2], strict=True)):
                    numeric_reading = heard
    if numeric_reading:
        prior = original = numeric_reading
    # When another transcript supplies a phrase before or after the original
    # recording window, use its measured anchors rather than squeezing the new
    # phrase into the duration of a single neighbouring syllable.
    distance = Levenshtein.distance(prior, target)
    if not numeric_reading and (not prior or any(
        (heard := letters(plain(w))) and (heard == target or
            (Levenshtein.distance(heard, target) < distance and set(heard) & set(target)))
        for w in row["words"].values() if w
    )):
        return selected_clock(row, text)
    try:
        x, y = selected_clock(row, original)
    except ValueError:
        return selected_clock(row, text)
    if prior == target:
        return x, y
    starts, ends = [], []
    for op, i, j, a, b in SequenceMatcher(None, prior, target, autojunk=False).get_opcodes():
        if op == "equal":
            starts.extend(x[i:j])
            ends.extend(y[i:j])
        elif op == "replace":
            lo, hi = x[i], y[j - 1]
            step = (hi - lo) / (b - a)
            starts.extend(lo + k * step for k in range(b - a))
            ends.extend(lo + (k + 1) * step for k in range(b - a))
        elif op == "insert":
            # Share the adjacent sound rather than stealing the next syllable.
            if starts:
                lo, hi = starts.pop(), ends.pop()
                step = (hi - lo) / (1 + b - a)
                starts.extend(lo + k * step for k in range(1 + b - a))
                ends.extend(lo + (k + 1) * step for k in range(1 + b - a))
            else:
                step = (y[i] - x[i]) / (1 + b - a)
                starts.extend(x[i] + k * step for k in range(b - a))
                ends.extend(x[i] + (k + 1) * step for k in range(b - a))
                x[i] = ends[-1]
    # A shorter written form can delete a spoken prefix/suffix during matching.
    if starts:
        starts[0], ends[-1] = min(starts[0], x[0]), max(ends[-1], y[-1])
    return starts, ends


def selected_clock(row, text):
    if not letters(text):
        return [], []
    choices = [
        (k, t)
        for k, t in row["words"].items()
        if any(min(right, row["e"]) > max(left, row["b"]) for left, right, _ in t)
    ]
    if not choices:
        raise ValueError("候选没有时间依据。")
    from rapidfuzz.distance import Levenshtein as lev

    key, chosen = min(
        choices,
        key=lambda v: (
            lev.distance(letters(plain(v[1])), letters(text)),
            v[0] not in ("seed", "omni"),
        ),
    )
    words = []
    for left, right, word in chosen:
        start = max(0.0, left - row["b"])
        end = min(row["e"], right) - row["b"]
        if end > start:
            words.append(dict(start=start, end=end, text=word))
    if not words:
        raise ValueError("时间依据不足。")
    try:
        starts, ends, _ = align_chars(text, words, row["e"] - row["b"])
    except ValueError:
        # A reread can supply a rare name where the time lane wrote an
        # everyday homophone. Reuse the attested syllable times only. Never
        # change the chosen spelling or interpolate across unrelated speech.
        from ..meaning_guard import tone_sounds

        target = letters(text)
        heard = letters("".join(w["text"] for w in words))
        if (
            len(heard) != len(target)
            or not all(unicodedata.name(ch, "").startswith("CJK UNIFIED IDEOGRAPH") for ch in heard + target)
            or tone_sounds(heard) != tone_sounds(target)
        ):
            raise
        starts, ends, _ = align_chars(heard, words, row["e"] - row["b"])
    return [row["b"] + t for t in starts], [row["b"] + t for t in ends]
