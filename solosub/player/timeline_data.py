"""Compact amplitude envelope from the selected local PCM. No raw audio in the HTML."""

import wave

import numpy as np


def envelope(audio, rate=25):
    with wave.open(str(audio), "rb") as f:
        if f.getsampwidth() != 2 or f.getnchannels() != 1 or f.getframerate() % rate:
            return {}
        stride = f.getframerate() // rate
        peaks = []
        while raw := f.readframes(stride * 1000):
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            if len(samples) % stride:
                samples = np.pad(samples, (0, stride - len(samples) % stride))
            rms = np.sqrt(np.mean(samples.reshape(-1, stride) ** 2, axis=1))
            peaks.append(rms)
        if not peaks:
            return {}
    data = np.concatenate(peaks)
    cap = max(128.0, float(np.percentile(data, 98)))
    bars = np.minimum(15, np.round(15 * np.sqrt(data / cap))).astype(np.uint8)
    return {"rate": rate, "bars": "".join(f"{i:x}" for i in bars)}
