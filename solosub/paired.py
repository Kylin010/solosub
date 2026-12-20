"""Optional, one-wave/two-transcript CTC worker. Each draft keeps its own alignment."""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

from . import align, dialogue, runs

REVISION = "c126e6418c70507a3ddefbda32eb2d7ab157df22"
FOLDER = align.ROOT / ".tools" / "paired-ctc"
MODEL = "omniASR-CTC-300M-v2-hf"


def worker():
    """Custom aligner setups and machines without a verified build keep OneAsr."""
    if os.getenv("SOLOSUB_PAIRED_ALIGNMENT", "").strip().lower() in (
        "0",
        "false",
        "off",
    ):
        return None
    if (align.one / "settings.json").exists() or align.one != align.default_engine():
        return None
    return bundled()


def bundled():
    """Packaged apps use the same verified worker for one or two transcripts."""
    exe = FOLDER / ("solosub_pair.exe" if os.name == "nt" else "solosub_pair")
    try:
        if not exe.is_file():
            return None
        info = align.read(FOLDER / "worker.json")
        if (
            isinstance(info, dict)
            and info.get("protocol") == 1
            and (not (align.PORTABLE or os.name != "nt") or info.get("single") == 1)
            and (os.name == "nt" or os.access(exe, os.X_OK))
            and info.get("revision") == REVISION
            and align.sha(exe) == info.get("sha256")
        ):
            return exe, info["sha256"]
    except (ValueError, OSError):
        pass
    return None


def _valid(tracks, duration):
    if not isinstance(tracks, list) or len(tracks) != 2:
        return False
    for item in tracks:
        words = item.get("words") if isinstance(item, dict) else None
        if not isinstance(words, list) or not words:
            return False
        previous = -1
        for token in words:
            if (
                not isinstance(token, dict)
                or not isinstance(token.get("text"), str)
                or not token["text"].strip()
            ):
                return False
            a, b = token.get("start"), token.get("end")
            if not all(type(n) in (int, float) and math.isfinite(n) for n in (a, b)):
                return False
            if not 0 <= a <= b <= duration + 0.1 or a < previous:
                return False
            previous = a
    return True


def two_tracks(binary, folder, audio, drafts, duration):
    """Cache both results together, keyed on audio and the two ordered inputs.

    Return None on worker failure, short output or an unsupported input. The
    caller can then use the same two separate fallback calls as before.
    """
    texts = [align.alignment_text(t) for t in drafts]
    if not all(texts) or len(texts) != 2 or not 0 < duration <= 65:
        return None
    exe, build_hash = binary
    stamp = dialogue.signature([build_hash, hashlib.sha256(audio).hexdigest(), texts])
    cache = folder / "pair.json"
    if cache.is_file():
        try:
            item = align.read(cache)
            if (
                isinstance(item, dict)
                and item.get("input") == stamp
                and _valid(item.get("tracks"), duration)
                and item.get("digest") == dialogue.signature(item["tracks"])
            ):
                return [row["words"] for row in item["tracks"]]
        except (ValueError, OSError):
            pass
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (
            tempfile.TemporaryDirectory(dir=folder) as tmp,
            runs.model_call("align", "OmniASR CTC"),
        ):
            wav = Path(tmp) / "speech.wav"
            pair = Path(tmp) / "drafts.json"
            wav.write_bytes(audio)
            pair.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run(
                [str(exe), str(align.one / "models" / MODEL), str(wav), str(pair)],
                check=False,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=500,
                env=align.child_env(),
            )
            if result.returncode:
                return None
            payload = json.loads(result.stdout)
        if not isinstance(payload, dict) or payload.get("v") != 1:
            return None
        tracks = payload.get("tracks")
        if not _valid(tracks, duration):
            return None
        dialogue.save(
            cache,
            {"input": stamp, "tracks": tracks, "digest": dialogue.signature(tracks)},
        )
        return [row["words"] for row in tracks]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
