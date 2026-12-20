"""Compare short hypotheses against the *same* slice of CTC log probabilities.

Only acoustic support is measured. Homophones are deliberately indistinguishable.
This module has no model weights, transcription, file I/O, or caption references.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def ctc_support(
    frames: np.ndarray,
    candidates: Sequence[Sequence[int]],
    *,
    blank: int = 0,
) -> list[float]:
    """Return log likelihoods relative to the all-blank path, marginalized over alignments.

    Input scores are T x V, where T is the number of frames. Padded candidate
    positions are never reachable. For two consecutive equal labels, CTC
    requires an intervening blank frame. No insertion bonus is implicit.
    """
    x = np.asarray(frames, dtype=np.float64)
    if x.ndim != 2 or not 0 <= blank < x.shape[1]:
        raise ValueError("帧矩阵或空白符号不合法。")
    if np.isnan(x).any() or np.isposinf(x).any() or not np.isfinite(x[:, blank]).all():
        raise ValueError("声学概率不合法。")
    labels = []
    for seq in candidates:
        seq = tuple(seq)
        if any(
            not isinstance(v, (int, np.integer))
            or v == blank
            or not 0 <= v < x.shape[1]
            for v in seq
        ):
            raise ValueError("候选包含无效的声学符号。")
        labels.append(seq)
    if not labels:
        return []
    unique = list(dict.fromkeys(labels))
    lengths = np.asarray([2 * len(s) for s in unique])
    count = len(unique)
    width = int(max(lengths)) + 1
    path = np.full((count, width), blank, dtype=np.intp)
    for i, sequence in enumerate(unique):
        path[i, 1 : lengths[i] : 2] = sequence
    # Skip over a blank only if the new symbol is different and non-blank.
    skip = (path[:, 2:] != path[:, :-2]) & (path[:, 2:] != blank)
    prev = np.full((count, width), -np.inf)
    prev[:, 0] = 0
    for frame in x:
        step = prev.copy()
        step[:, 1:] = np.logaddexp(step[:, 1:], prev[:, :-1])
        step[:, 2:] = np.logaddexp(step[:, 2:], np.where(skip, prev[:, :-2], -np.inf))
        prev = step + frame[path] - frame[blank]
    ends = prev[np.arange(count), lengths]
    occupied = lengths > 0
    ends[occupied] = np.logaddexp(
        ends[occupied], prev[np.arange(count)[occupied], lengths[occupied] - 1]
    )
    table = dict(zip(unique, ends.tolist()))
    return [table[s] for s in labels]
