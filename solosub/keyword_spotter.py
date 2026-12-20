"""Optional audio-only keyword alerts trained on a creator's historical speech.

Keep the acoustic decision separate from the word choice. A detector cannot tell
whether an identical pronunciation means a person's name or an everyday object.
PyTorch is only required when explicitly training or running the detector.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AlertThreshold:
    minimum: float | None
    hits: int
    false_alarms: int
    occurrences: int


def select_threshold(probabilities, truth, *, min_precision=0.925, min_hits=3):
    """Choose on estimates for other recordings. Disable a label if none qualifies."""
    p = np.asarray(probabilities, dtype=float)
    labels = np.asarray(truth)
    if (
        p.shape != labels.shape
        or p.ndim != 1
        or not len(p)
        or not 0 < min_precision <= 1
        or min_hits < 1
        or not np.isin(labels, [0, 1]).all()
        or not np.isfinite(p).all()
        or (p < 0).any()
        or (p > 1).any()
    ):
        raise ValueError("阈值校准数据不合法。")
    eligible = []
    total = int(labels.sum())
    for v in np.arange(0.1, 0.991, 0.025):
        selected = p >= v
        count = int(selected.sum())
        hit = int(labels[selected].sum())
        if hit >= min_hits and hit / count >= min_precision:
            eligible.append(AlertThreshold(round(float(v), 4), hit, count - hit, total))
    if not eligible:
        return AlertThreshold(None, 0, 0, total)
    return max(eligible, key=lambda z: (z.hits - 0.9 * z.false_alarms, -z.minimum))


def grouped_folds(source_ids, folds):
    """Return train/held indices. No view of the same original may cross this boundary."""
    keys = set(source_ids)
    assigned = [k for subset in folds for k in subset]
    if (
        len(folds) < 2
        or not all(folds)
        or set(assigned) != keys
        or len(assigned) != len(keys)
        or not all(isinstance(k, str) and k.strip() for k in keys)
    ):
        raise ValueError("每份原始录音应且只能属于一个留出组。")
    return [
        (
            [i for i, k in enumerate(source_ids) if k not in held],
            [i for i, k in enumerate(source_ids) if k in held],
        )
        for held in folds
    ]


def alerts(names, values, thresholds):
    """This is a cue list for a listener, never an automatic replacement list."""
    if (
        len(names) != len(set(names))
        or set(thresholds) != set(names)
        or len(values) != len(names)
    ):
        raise ValueError("词表与检测分数不一致。")
    out = []
    for label, score in zip(names, values, strict=True):
        cut = thresholds[label].minimum
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("专名检测分数越界。")
        if cut is not None and score >= cut:
            out.append((label, float(score)))
    return sorted(out, key=lambda x: (-x[1], x[0]))


def make_detector(size):
    import torch
    from torch import nn

    if size < 1:
        raise ValueError("需要至少一个历史词项。")

    class Detector(nn.Module):
        def __init__(self):
            super().__init__()
            self.proj = nn.Sequential(
                nn.LayerNorm(2048, elementwise_affine=False),
                nn.Dropout(0.27),
                nn.Linear(2048, 96),
                nn.GELU(),
                nn.LayerNorm(96),
            )
            self.temporal = nn.Sequential(
                nn.Dropout(0.18),
                nn.Conv1d(96, 96, 5, padding=2),
                nn.GELU(),
                nn.Conv1d(96, 48, 5, padding=2),
                nn.GELU(),
            )
            self.final = nn.Sequential(
                nn.LayerNorm(48), nn.Dropout(0.15), nn.Linear(48, size)
            )

        def forward(self, frames, mask):
            projected = self.proj(frames) * mask[:, :, None]
            y = self.temporal(projected.transpose(1, 2)).transpose(1, 2)
            scores = self.final(y).masked_fill(~mask[:, :, None], -100.0)
            return (
                torch.logsumexp(scores * 2.0, dim=1) * 0.5
                - 0.5 * mask.sum(1).float().log()[:, None]
            )

    return Detector()


def _batch(batch):
    import torch

    lengths = torch.tensor([len(v) for v in batch])
    if not int(lengths.min()):
        raise ValueError("检测片段不能为空。")
    x = torch.nn.utils.rnn.pad_sequence(batch, batch_first=True).float()
    if x.ndim != 3 or x.shape[-1] != 2048 or not torch.isfinite(x).all():
        raise ValueError("发音特征无效。")
    return x, torch.arange(x.shape[1])[None, :] < lengths[:, None]


def train_detector(views, labels, *, seed=20261217, epochs=10):
    """One item per original utterance, one randomly sampled view per epoch."""
    import torch
    from torch.nn import functional as f

    if (
        not views
        or len(views) != len(labels)
        or not all(views)
        or not 1 <= epochs <= 100
    ):
        raise ValueError("训练集与标注不符。")
    truth = torch.as_tensor(labels, dtype=torch.float32)
    if truth.ndim != 2 or not ((truth == 0) | (truth == 1)).all():
        raise ValueError("每个词项的出现标注必须为 0 或 1。")
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        model = make_detector(truth.shape[1])
        optimizer = torch.optim.AdamW(
            model.parameters(), lr=0.00145, weight_decay=0.035
        )
        weight = (
            ((len(views) - truth.sum(0)) / truth.sum(0).clamp_min(1))
            .sqrt()
            .clamp_max(8)
        )
        model.train()
        for epoch in range(epochs):
            rng = random.Random(seed + epoch)
            order = list(range(len(views)))
            rng.shuffle(order)
            for offset in range(0, len(order), 32):
                indexes = order[offset : offset + 32]
                rows = []
                for index in indexes:
                    data = views[index]
                    x = torch.as_tensor(data[rng.randrange(len(data))])
                    left = rng.randint(0, 2) if len(x) > 13 else 0
                    right = len(x) - (rng.randint(0, 1) if len(x) > 12 else 0)
                    rows.append(x[left:right])
                score = model(*_batch(rows))
                loss = f.binary_cross_entropy_with_logits(
                    score, truth[indexes], pos_weight=weight
                )
                if not torch.isfinite(loss):
                    raise ValueError("专名训练损失无效。")
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.5)
                optimizer.step()
    return model.eval()


def detect(model, views):
    """Mean across speeds of the same utterance; they do not get separate votes."""
    import torch

    if not views or not all(views) or len({len(x) for x in views}) != 1:
        raise ValueError("各条待测语音的速度分组必须一致。")
    model.eval()
    results = []
    with torch.inference_mode():
        for i in range(0, len(views), 32):
            subset = views[i : i + 32]
            values = [
                model(*_batch([torch.as_tensor(w[j]) for w in subset]))
                .sigmoid()
                .numpy()
                for j in range(len(subset[0]))
            ]
            results.append(np.stack(values, axis=1).mean(axis=1))
    return np.concatenate(results)
