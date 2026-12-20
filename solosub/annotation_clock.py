"""Estimate a recording-wide offset for labelled training audio only."""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np
from rapidfuzz.distance import Levenshtein


@dataclass(frozen=True)
class TimeCheck:
    shift_frames: int
    before: int
    after: int
    sampled: int
    reason: str


def estimate_training_shift(
    frame_labels,
    labels,
    *,
    max_shift=9,
    min_samples=12,
    minimum_fraction=0.02,
):
    """Estimate a small offset from repeated improvements across the recording.

    Labels are (start_frame, stop_frame, positive_phoneme_ids) with an exclusive
    end. This never uses references for the track being transcribed or tested.
    """
    frames = np.asarray(frame_labels)
    if (
        frames.ndim != 1
        or frames.dtype.kind not in "iu"
        or not len(frames)
        or frames.min() < 0
        or type(max_shift) is not int
        or max_shift < 0
        or min_samples < 2
        or not 0 <= minimum_fraction <= 1
    ):
        raise ValueError("时间核对参数无效。")
    examples = []
    for lo, hi, symbols in labels:
        sequence = tuple(symbols)
        if not 0 <= lo < hi <= len(frames) or not sequence or min(sequence) <= 0:
            raise ValueError("训练标注或发音范围无效。")
        if lo >= max_shift and hi + max_shift <= len(frames):
            examples.append((lo, hi, sequence))
    examples.sort(key=lambda t: t[0])

    def score(shift):
        result = []
        for lo, hi, seq in examples:
            observed = tuple(
                t for t, _ in itertools.groupby(frames[lo + shift : hi + shift]) if t
            )
            result.append(Levenshtein.distance(observed, seq))
        return np.asarray(result, dtype=np.int64)

    initial = score(0)
    before = int(initial.sum())
    count = len(examples)
    if count < min_samples or before == 0:
        return TimeCheck(0, before, before, count, "insufficient")
    slots = range(-max_shift, max_shift + 1)
    trials = {k: score(k) for k in slots}
    best = min(slots, key=lambda k: (trials[k].sum(), abs(k), k))
    change = initial - trials[best]
    partitions = np.array_split(change, 3)
    # A single unusual phrase cannot move a whole recording.
    if (
        not best
        or change.sum() / before < minimum_fraction
        or change.sum() < 3
        or sum(p.sum() > 0 for p in partitions) < 2
    ):
        return TimeCheck(0, before, before, count, "unstable")
    return TimeCheck(best, before, int(trials[best].sum()), count, "accepted")
