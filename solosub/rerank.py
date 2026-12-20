"""Learn a small speaker-specific preference model from scored transcript alternatives.

The caller scores training items only. Inference consumes the alternatives as text,
never a reference, a video ID or an image. It cannot insert a new word.
"""

import math
import statistics
import unicodedata
from collections import Counter
from itertools import combinations

import numpy as np
from rapidfuzz.distance import Levenshtein


def _plain(text):
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    )


def _ngrams(text, n):
    return Counter(text[k : k + n] for k in range(len(text) - n + 1))


def _features(keys, alternatives):
    if set(keys) != set(alternatives):
        raise ValueError(
            "The set of recognizers has changed. Fit a new model for this set."
        )
    if not all(isinstance(t, str) for t in alternatives.values()):
        raise TypeError("Every transcript must be a string.")
    texts = [_plain(alternatives[k]) for k in keys]
    typical = max(1, statistics.median(map(len, texts)))
    bigrams = [_ngrams(t, 2) for t in texts]
    voters = Counter(g for bag in bigrams for g in bag)
    overlap = np.eye(len(keys))
    for i, j in combinations(range(len(keys)), 2):
        overlap[i, j] = overlap[j, i] = Levenshtein.normalized_similarity(
            texts[i], texts[j]
        )
    rows = []
    for i, value in enumerate(texts):
        length = min(2.5, len(value) / typical)
        sims = np.delete(overlap[i], i)
        bag = bigrams[i]
        repeats = _ngrams(value, 4)
        unique = sum(n for g, n in bag.items() if voters[g] < 2) / max(
            1, sum(bag.values())
        )
        recurring = sum(max(0, n - 1) for n in repeats.values()) / max(
            1, len(value) - 3
        )
        row = [
            float(sims.mean()),
            float(sims.max()),
            float(sims.min()),
            float(np.mean(sims == 1)),
            length - 1,
            abs(length - 1),
            float(not value),
            unique,
            recurring,
        ]
        # Regularized recognizer offsets capture recurring speaker errors.
        row += [float(j == i) for j in range(len(keys))]
        rows.append(row)
    return np.asarray(rows, dtype=float)


def fit(examples, penalty=0.1):
    """Train from (candidates, utilities) pairs. Utility is a finite number in [0, 1].

    Equal alternatives supply no preference evidence. Each informative audio
    segment gets equal weight, with stronger preferences within it weighted more.
    No transcript or evaluation data is retained in the returned JSON object.
    """
    examples = list(examples)
    if not examples or not math.isfinite(penalty) or penalty <= 0:
        raise ValueError("Expected examples and positive finite regularization.")
    keys = sorted(examples[0][0])
    if len(keys) < 2 or not all(isinstance(k, str) and k for k in keys):
        raise ValueError("Two or more named recognizers are required.")
    pairs, weights = [], []
    groups = 0
    for alternatives, scores in examples:
        x = _features(keys, alternatives)
        if set(scores) != set(keys):
            raise ValueError("Scores must have the same recognizers as the candidates.")
        y = np.asarray([scores[k] for k in keys], dtype=float)
        if y.ndim != 1 or not np.isfinite(y).all() or (y < 0).any() or (y > 1).any():
            raise ValueError("Utilities must be finite numbers in [0, 1].")
        diffs = []
        for i, j in combinations(range(len(keys)), 2):
            delta = y[i] - y[j]
            if abs(delta) <= 1e-9 or _plain(alternatives[keys[i]]) == _plain(
                alternatives[keys[j]]
            ):
                continue
            pairs.append((x[i] - x[j]) * np.sign(delta))
            diffs.append(abs(delta))
        if diffs:
            groups += 1
            weights.extend(np.asarray(diffs) / sum(diffs))
    if not pairs:
        raise ValueError("No informative training comparisons.")
    d = np.stack(pairs)
    w = np.asarray(weights) / groups
    beta = np.zeros(d.shape[1])

    # Small regularized pairwise logistic likelihood. Solve by damped Newton steps.
    def loss(b):
        return float(w @ np.logaddexp(0, -d @ b) + penalty * (b @ b) / 2)

    for _ in range(35):
        prob = np.exp(-np.logaddexp(0, d @ beta))
        grad = penalty * beta - d.T @ (w * prob)
        hess = d.T @ ((w * prob * (1 - prob))[:, None] * d) + penalty * np.eye(
            len(beta)
        )
        step = np.linalg.solve(hess, grad)
        if np.linalg.norm(step) < 1e-8:
            break
        base = loss(beta)
        scale = 1.0
        while scale > 1e-7 and loss(beta - scale * step) > base:
            scale /= 2
        beta -= scale * step
    return {
        "version": 1,
        "names": keys,
        "weights": beta.tolist(),
        "penalty": penalty,
        "segments": groups,
        "comparisons": len(pairs),
    }


def choose(model, alternatives):
    """Select one unchanged alternative, returning its name, text and raw decision margin."""
    keys = model["names"]
    if (
        model.get("version") != 1
        or len(keys) < 2
        or len(set(keys)) != len(keys)
        or any(not isinstance(k, str) or not k for k in keys)
    ):
        raise ValueError("Incompatible recognizer model.")
    x = _features(keys, alternatives)
    beta = np.asarray(model["weights"], dtype=float)
    if beta.shape != (x.shape[1],) or not np.isfinite(beta).all():
        raise ValueError("Invalid weight vector.")
    raw = x @ beta
    order = np.argsort(-raw, kind="stable")
    k = keys[order[0]]
    return k, alternatives[k], float(raw[order[0]] - raw[order[1]])
