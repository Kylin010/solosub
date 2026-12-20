"""Local preprocessing only for selected review clips; no persistent waveform files."""

from __future__ import annotations

import io
import subprocess
import wave
from pathlib import Path
from threading import Lock

import numpy as np

from ..align import child_env, ffmpeg
from ..cli import blob_at
from .intake import SR, checksum


class NarrowAudio:
    def __init__(self, model=None):
        self.lock = Lock()
        self.denoiser = None
        self.model = Path(model) if model else None
        self.method = "afftdn"
        self.signature = "afftdn-nr8-tn1-v1"
        if model:
            if not self.model.is_file():
                raise ValueError("降噪模型路径无效。")
            self.method = "DPDFNet"
            self.signature = "dpdfnet-" + checksum(self.model)

    def _denoise(self, x):
        import sherpa_onnx as so

        with self.lock:
            if self.denoiser is None:
                cfg = so.OfflineSpeechDenoiserConfig()
                cfg.model.dpdfnet.model = str(self.model)
                cfg.model.num_threads = 1
                self.denoiser = so.OfflineSpeechDenoiser(cfg)
            result = self.denoiser.run(x, SR)
            out = np.asarray(result.samples, dtype=np.float32)
        if not np.isfinite(out).all() or abs(len(out) - len(x)) > SR // 8:
            raise ValueError("本地降噪输出异常。")
        if len(out) < len(x):
            out = np.pad(out, (0, len(x) - len(out)))
        # Retain some dry signal so a suppressed consonant can still be heard.
        return (0.87 * out[: len(x)] + 0.13 * x).astype("float32")

    def clip(self, wav, samples, start, end):
        if not 0 <= start < end <= samples:
            raise ValueError("窄窗时间越界。")
        # Context on both sides is only used for the local denoiser's noise estimate.
        left = max(0, start - 2 * SR)
        raw = blob_at(wav, left, min(samples, end + 2 * SR))
        with wave.open(io.BytesIO(raw)) as f:
            pcm = (
                np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(
                    np.float32
                )
                / 32768
            )
        if self.model:
            pcm = self._denoise(pcm)
        chain = [] if self.model else ["afftdn=nr=8:nf=-32:tn=1:gs=3"]
        chain.extend(
            [
                f"atrim=start_sample={start - left}:end_sample={end - left}",
                "asetpts=PTS-STARTPTS",
                "atempo=0.75",
            ]
        )
        cmd = [
            str(ffmpeg()),
            "-nostdin",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(SR),
            "-i",
            "pipe:0",
            "-af",
            ",".join(chain),
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            str(SR),
            "pipe:1",
        ]
        z = subprocess.run(
            cmd,
            input=pcm.astype("<f4").tobytes(),
            capture_output=True,
            timeout=45,
            env=child_env(),
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        n = len(z.stdout) // 2
        if n < 1 or abs(n - (end - start) / 0.75) > SR * 0.18:
            raise ValueError("降噪后片段时长异常。")
        b = io.BytesIO()
        with wave.open(b, "wb") as out:
            out.setparams((1, 2, SR, 0, "NONE", "not compressed"))
            out.writeframes(z.stdout)
        return b.getvalue()
