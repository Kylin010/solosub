"""Compare pronunciation paths in one fixed recording. No reference text is used."""

from __future__ import annotations

import itertools
import json
import math
import re
import struct
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import align, paired, runs
from .acoustic_rank import ctc_support
from .meaning_guard import sounds

RATE = 16000


def _accent_key(phone):
    """Only describes common pronunciation overlaps. Never chooses a spelling."""
    phone = re.sub(r"^([zcs])h", r"\1", phone)
    phone = re.sub(r"^n", "l", phone)
    phone = re.sub(r"^f", "h", phone)
    # Both place of articulation and a weak or dropped nasal coda can be
    # hard to distinguish when the speaker talks quickly.
    phone = re.sub(r"([aeiouv])ng?$", r"\1", phone)
    # Rounded vs unrounded high front vowels after a palatal initial.
    return re.sub(r"^([jqxy])u$", r"\1i", phone)


def accent_overlap(a, b):
    x, y = sounds(a), sounds(b)
    return len(x) == len(y) and all(
        _accent_key(k) == _accent_key(v) for k, v in zip(x, y, strict=True)
    )


def backend():
    worker = paired.worker()
    if not worker:
        return None
    spec = align.read(worker[0].parent / "worker.json")
    if spec.get("sounds") != 1:
        return None
    return worker


@lru_cache(maxsize=2)
def _vocab(root, stamp):
    return align.read(root / "vocab.json")


@lru_cache(maxsize=2)
def lexicon(root, vocab_stamp, config_stamp):
    table = _vocab(root, vocab_stamp)
    config = align.read(root / "config.json")
    blank = config["pad_token_id"]
    if set(table.values()) != set(range(config["vocab_size"])) or not 0 <= blank < len(
        table
    ):
        raise ValueError("对齐模型字表不一致")
    groups = {}
    for ch, i in table.items():
        if i != blank and re.fullmatch(r"[\u3400-\u9fff]", ch):
            groups.setdefault(sounds(ch)[0], []).append(i)
    return blank, math.prod(config["conv_stride"]) / RATE, groups


def _in_context(groups, table, readings):
    """Move only the tokens actually used in a non-default reading in this batch.

    Each character's probability mass belongs to exactly one column. Sharing
    one token between multiple columns would artificially support both words.
    """
    result = groups.copy()
    for char, phone in readings.items():
        default = sounds(char)[0]
        if (
            phone == default
            or char not in table
            or phone not in groups
            or default not in groups
        ):
            continue
        idx = table[char]
        result[default] = [i for i in result[default] if i != idx]
        result[phone] = [*result[phone], idx]
    return result


def _batches(items):
    batch, assigned = [], {}
    for item, readings in items:
        if len(batch) >= 12 or any(
            assigned.get(ch, ph) != ph for ch, ph in readings.items()
        ):
            yield batch, assigned
            batch, assigned = [], {}
        batch.append(item)
        assigned.update(readings)
    if batch:
        yield batch, assigned


def _request(binary, wav, root, windows, columns, *, run=None):
    """Compact frame scores only, no waveform copy or persistent phoneme file."""
    with tempfile.TemporaryDirectory(prefix="solosub-pron-") as tmp:
        query = Path(tmp) / "request.json"
        query.write_text(json.dumps({"windows": windows, "groups": columns}), "utf8")
        cmd = [str(binary[0]), "--score-sounds", str(root), str(wav), str(query)]
        if run:
            raw = run(cmd)
        else:
            proc = subprocess.run(
                cmd,
                env=align.child_env(),
                capture_output=True,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
                timeout=360,
            )
            if proc.returncode:
                raise ValueError("无法获取本地发音证据")
            raw = proc.stdout
    pos = 0
    frames = []
    for _ in windows:
        if len(raw) < pos + 4:
            raise ValueError("发音结果不完整")
        n = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        size = n * len(columns)
        block = np.frombuffer(raw, dtype="<f4", offset=pos, count=size).reshape(n, -1)
        if not np.isfinite(block).all():
            raise ValueError("声音输出无效")
        frames.append(block)
        pos += size * 4
    if pos != len(raw):
        raise ValueError("声音输出长度不一致")
    return frames


def rank(matrix, choices, left, right, begin, end, step):
    """Check if the acoustic winner survives moving both cuts and adding context.

    These are correlated views of one waveform, not independent votes or
    probabilities of being correct. The weakest log margin controls abstention.
    """
    trials = []
    controls = []
    # If the differing syllables are barely audible, the other candidates
    # can all lose while none has any support. Keep shared syllables in the
    # control, so a common prefix does not count as evidence for a suffix.
    head = 0
    shortest = min(map(len, choices))
    while head < shortest and len({p[head] for p in choices}) == 1:
        head += 1
    tail = 0
    while head + tail < shortest and len({p[-tail - 1] for p in choices}) == 1:
        tail += 1
    control = choices[0][:head] + choices[0][len(choices[0]) - tail :]
    for extra, context in (
        (0, False),
        (0.09, False),
        (0.22, False),
        (0.56, True),
        (1.30, True),
    ):
        a = max(0, round((begin - extra) / step))
        b = min(len(matrix), round((end + extra) / step))
        labels = [left + c + right for c in choices] if context else choices
        if b <= a:
            return {"state": "unscorable"}
        # For an insertion/deletion the shorter candidate can be exactly
        # the control. Its evidence against the longer candidate is already
        # in the pairwise margin. Test for omission of the whole word too.
        null = () if control in choices else control
        values = ctc_support(
            matrix[a:b], [*labels, left + null + right if context else null]
        )
        if not all(math.isfinite(v) for v in values):
            return {"state": "unscorable"}
        baseline = values.pop()
        top = max(values)
        controls.append(round(top - baseline, 4))
        trials.append([round(v - top, 4) for v in values])
    winners = [max(range(len(row)), key=row.__getitem__) for row in trials]
    outcome = {"log_support": trials, "over_omission": controls}
    if len(set(winners)) != 1:
        return {**outcome, "state": "unstable"}
    winner = winners[0]
    if choices.count(choices[winner]) != 1:
        return {**outcome, "state": "homophones"}
    if min(controls) <= 0 or max(controls[:3]) < math.log(100):
        return {**outcome, "state": "unsupported"}
    margin = min(-sorted(row)[-2] for row in trials)
    # Narrow wins are easily produced by quantisation and imprecise word
    # boundaries. Preserve the writer unless every view clears the same bar.
    if margin < math.log(100):
        return {**outcome, "state": "weak", "margin": margin}
    return {**outcome, "state": "supported", "winner": winner, "margin": margin}


def _context(value, names):
    return tuple(ch for ch in sounds(value) if ch in names)


def score(binary, wav, nsamples, items, check_stopped=lambda: None):
    """Return results by slot, treating unsupported sounds as unknown, never as silence."""
    root = align.one / "models" / paired.MODEL
    stamp = (root / "vocab.json").stat().st_mtime_ns
    blank, step, groups = lexicon(
        root,
        stamp,
        (root / "config.json").stat().st_mtime_ns,
    )
    ready = []
    result = {}
    for v in items:
        slot = v["slot"]
        values = v["names"]
        if not all(re.fullmatch(r"[\u3400-\u9fff]+", s) for s in values):
            result[slot] = {"state": "other_script"}
            continue
        paths = [sounds(s) for s in values]
        if len(set(paths)) == 1:
            result[slot] = {"state": "homophones"}
            continue
        if not all(t in groups for path in paths for t in path):
            result[slot] = {"state": "unknown_sound"}
            continue
        lo = max(0, round((v["begin"] - 1.5) * RATE))
        hi = min(nsamples, round((v["end"] + 1.5) * RATE))
        if not 0 <= lo < hi or hi - lo > 15 * RATE or v["end"] <= v["begin"]:
            result[slot] = {"state": "unscorable"}
            continue
        left = _context(v["left"], groups)
        right = _context(v["right"], groups)
        readings = {}
        for word, path in zip(values, paths, strict=True):
            for ch, phone in zip(word, path, strict=True):
                if readings.setdefault(ch, phone) != phone:
                    result[slot] = {"state": "ambiguous_reading"}
        if slot not in result:
            ready.append(((v, [lo, hi], paths, left, right), readings))
    for batch, readings in _batches(ready):
        check_stopped()
        columns = _in_context(groups, _vocab(root, stamp), readings)
        codes = sorted(
            set(
                itertools.chain.from_iterable(
                    path
                    for _, _, paths, left, right in batch
                    for path in [*paths, left, right]
                )
            )
        )
        ids = {s: j + 1 for j, s in enumerate(codes)}
        if any(not columns[s] for s in codes):
            for item, *_ in batch:
                result[item["slot"]] = {"state": "unknown_sound"}
            continue

        def labels(path, mapping=ids):
            return tuple(mapping[s] for s in path)

        with runs.model_call("align", "原声读音复核"):
            raw = _request(
                binary,
                wav,
                root,
                [v[1] for v in batch],
                [[blank], *(columns[s] for s in codes)],
            )
        for (item, (lo, _), paths, left, right), matrix in zip(batch, raw, strict=True):
            r = rank(
                matrix,
                [labels(p) for p in paths],
                labels(left),
                labels(right),
                item["begin"] - lo / RATE,
                item["end"] - lo / RATE,
                step,
            )
            result[item["slot"]] = r
    return result
