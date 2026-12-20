"""Long digital blanks in a rendered edit. No VAD threshold, no concatenation."""

from __future__ import annotations

import wave

import numpy as np


def sound_ranges(wav, check=None):
    """Keep original sample coordinates, even for a recording far from 00:00."""
    with wave.open(str(wav), "rb") as src:
        sr = src.getframerate()
        if src.getnchannels() != 1 or src.getsampwidth() != 2 or sr != 16000:
            raise ValueError("请先转换成 16 kHz 单声道音频。")
        total = src.getnframes()
        # Locate candidate gaps cheaply in 10 ms blocks. Refine the two edges
        # to the actual sample, including very quiet (±1) audio. The 48 kHz
        # to 16 kHz filter may extend each edge by about 1 ms.
        block = sr // 100
        margin = 40
        gap = 4 * sr - 2 * (sr // 1000)
        offset = 0
        ranges = []
        while chunk := src.readframes(sr * 20):
            if check:
                check()
            data = np.frombuffer(chunk, "<i2")
            if data.size % block:
                data = np.pad(data, (0, block - data.size % block))
            blocks = data.reshape(-1, block)
            indices = np.flatnonzero(blocks.any(axis=1))
            if indices.size:
                for group in np.split(
                    indices, np.flatnonzero(np.diff(indices) >= gap // block) + 1
                ):
                    first, last = int(group[0]), int(group[-1])
                    start = (
                        offset + first * block + int(np.flatnonzero(blocks[first])[0])
                    )
                    end = (
                        offset
                        + last * block
                        + int(np.flatnonzero(blocks[last])[-1])
                        + 1
                    )
                    if ranges and start - ranges[-1][1] < gap:
                        ranges[-1][1] = end
                    else:
                        ranges.append([start, end])
            offset += data.size
        if not ranges:
            raise ValueError(
                "所选音轨和范围完全静音，未提交模型。请检查音轨、独奏 S 与入出点。"
            )
        return [
            (
                max(0, (a // block - margin) * block),
                min(total, ((b + block - 1) // block + margin) * block),
            )
            for a, b in ranges
        ]
