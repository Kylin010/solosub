"""Opt-in CPU inference for a small, locally trained residual CTC speaker head.

The ordinary recognizer and aligner remain unchanged. Callers supply frame
features and phonetic log probabilities from the same frozen encoder used for
training. A model never takes an input transcript, video frames, or reference
subtitles at prediction time.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from .acoustic_rank import ctc_support

FEATURES = 2048
SYMBOLS = 440
HIDDEN = 160
_SHAPES = {
    "up.2.weight": (HIDDEN, FEATURES),
    "up.2.bias": (HIDDEN,),
    "up.4.weight": (HIDDEN,),
    "up.4.bias": (HIDDEN,),
    "context.1.weight": (HIDDEN, HIDDEN, 5),
    "context.1.bias": (HIDDEN,),
    "out.0.weight": (HIDDEN,),
    "out.0.bias": (HIDDEN,),
    "out.2.weight": (SYMBOLS, HIDDEN),
    "out.2.bias": (SYMBOLS,),
}


def _normalize(x):
    y = x - x.mean(-1, keepdims=True)
    return y / np.sqrt(np.mean(y * y, axis=-1, keepdims=True) + 1e-5)


def _gelu(x):
    # Exact GELU, including the same normalization as the training implementation.
    # Common precomputed values are unnecessary for these small, local chunks.
    y = (x * np.float32(1 / math.sqrt(2))).reshape(-1)
    erf = np.fromiter(map(math.erf, y), dtype=np.float32, count=y.size)
    return x * (0.5 + 0.5 * erf.reshape(x.shape))


def _log_softmax(x):
    peak = x.max(axis=-1, keepdims=True)
    shifted = x - peak
    return shifted - np.log(np.exp(shifted).sum(axis=-1, keepdims=True))


def check_sources(training: Sequence[str], targets: Sequence[str]) -> None:
    """Split by original recording. Unknown identities must never be silently accepted."""
    if not training or not targets:
        raise ValueError("训练和验证都需要原始录音的指纹。")
    keys = []
    for group in (training, targets):
        if isinstance(group, str):
            raise TypeError("录音指纹应按来源分组。")
        fingerprints = set()
        for digest in group:
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in digest)
            ):
                raise ValueError("录音指纹需要 SHA-256。")
            fingerprints.add(digest.lower())
        keys.append(fingerprints)
    if keys[0] & keys[1]:
        raise ValueError("训练集和验证集含有相同原始录音。")


class VoiceAdapter:
    """Inference for local experiments. The caller must opt into applying the weights."""

    def __init__(self, weights, *, scale: float, mix: float):
        if not (0 < scale <= 2 and 0 <= mix <= 1.5):
            raise ValueError("发音校准参数超出范围。")
        if set(weights) != set(_SHAPES):
            raise ValueError("发音模型结构不匹配。")
        self.w = {}
        for key, shape in _SHAPES.items():
            p = np.asarray(weights[key])
            if p.shape != shape or p.dtype.kind != "f" or not np.isfinite(p).all():
                raise ValueError("发音模型权重异常。")
            value = np.array(p, dtype=np.float32, copy=True)
            if not np.isfinite(value).all():
                raise ValueError("发音模型超出数值范围。")
            value.flags.writeable = False
            self.w[key] = value
        self.mix = float(mix)
        self.scale = float(scale)

    @classmethod
    def load(cls, path: Path, *, digest: str, scale: float, mix: float):
        path = Path(path)
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("发音模型文件过大。")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("发音模型指纹不匹配。")
        with np.load(path, allow_pickle=False) as arrays:
            return cls(arrays, scale=scale, mix=mix)

    def _offset(self, features):
        p = self.w
        x = _normalize(features)
        x = _gelu(x @ p["up.2.weight"].T + p["up.2.bias"])
        x = _normalize(x) * p["up.4.weight"] + p["up.4.bias"]
        padded = np.pad(x, ((2, 2), (0, 0)))
        z = np.broadcast_to(p["context.1.bias"], x.shape).copy()
        for i in range(5):
            w = p["context.1.weight"][:, :, i].T.copy()
            z += padded[i : i + len(x)] @ w
        x = _normalize(x + _gelu(z))
        x = x * p["out.0.weight"] + p["out.0.bias"]
        return x @ p["out.2.weight"].T + p["out.2.bias"]

    def predict(self, features, logp, *, chunk=768):
        x = np.asarray(features)
        p = np.asarray(logp)
        if (
            x.ndim != 2
            or x.shape[1] != FEATURES
            or p.shape != (len(x), SYMBOLS)
            or type(chunk) is not int
            or chunk <= 0
        ):
            raise ValueError("声学特征与原始概率的帧数或维度不匹配。")
        output = np.empty(p.shape, dtype=np.float32)
        for lo in range(0, len(x), chunk):
            hi = min(len(x), lo + chunk)
            # Include the two neighboring frames required by the temporal kernel.
            start = max(0, lo - 2)
            stop = min(len(x), hi + 2)
            frames = np.asarray(x[start:stop], dtype=np.float32)
            probs = np.asarray(p[lo:hi], dtype=np.float32)
            if not np.isfinite(frames).all() or not np.isfinite(probs).all():
                raise ValueError("声学输入中存在无效帧。")
            if not self.mix:
                output[lo:hi] = _log_softmax(probs)
                continue
            offset = self._offset(frames)[lo - start : hi - start]
            z = probs * (1 + (self.scale - 1) * self.mix) + offset * self.mix
            output[lo:hi] = _log_softmax(z)
        if not np.isfinite(output).all():
            raise ValueError("发音校准未正常完成。")
        return output

    def support(self, features, logp, readings):
        return ctc_support(self.predict(features, logp), readings)
