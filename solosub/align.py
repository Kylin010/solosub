"""Local word alignment. No frames or API credentials reach the aligner."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import imageio_ffmpeg

from .distribution import PORTABLE, RESOURCES, UNIX_BUNDLE

ROOT = Path(__file__).resolve().parent.parent
def default_engine():
    return ((RESOURCES if PORTABLE or UNIX_BUNDLE else ROOT / ".tools") / "oneasr").resolve()


one = Path(os.environ.get("SOLOSUB_ONEASR", str(default_engine()))).resolve()


def ffmpeg():
    return Path(imageio_ffmpeg.get_ffmpeg_exe())


def engine():
    if (PORTABLE or os.name != "nt") and one == default_engine():
        from . import paired
        integrated = paired.bundled()
        if integrated:
            return integrated[0]
        if PORTABLE or UNIX_BUNDLE:
            # Do not accidentally run a left-over external executable in the resource directory.
            raise RuntimeError("本地对轴程序未通过校验，请重新安装应用。")
    return one / ("oneasr-cli.exe" if os.name=="nt" else "oneasr-cli")


def check_runtime():
    paths = [
        engine(),
        one / "models" / "omniASR-CTC-300M-v2-hf" / "model.safetensors",
        ffmpeg(),
    ]
    complete = all(p.is_file() for p in paths)
    if complete and (PORTABLE or UNIX_BUNDLE) and one == default_engine():
        from .resource_install import available
        complete = available()
    if not complete:
        raise RuntimeError(
            "本地对轴模型未就绪。请在「使用向导 → 本地模型」下载或导入资源。"
        )


def read(p):
    return json.loads(p.read_text("utf8"))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def child_env():
    env = dict(os.environ)
    if PORTABLE:
        # Standalone tools need the VC runtime on a clean Windows machine.
        env["PATH"]=os.pathsep.join((str(ROOT/"runtime"),str(ROOT/"runtime"/"Lib"/"site-packages"/"PySide6"),env.get("PATH","")))
    for name in (
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "QWEN_API_KEY",
        "DASHSCOPE_API_KEY",
        "DOUBAO_API_KEY",
        "ARK_API_KEY",
        "MIMO_API_KEY",
        "OPENROUTER_API_KEY",
    ):
        env.pop(name, None)
    env.update(
        RAYON_NUM_THREADS="7",
        OMP_NUM_THREADS="7",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="7",
        CUDA_VISIBLE_DEVICES="-1",
    )
    return env


def alignment_text(text):
    return "\n".join(
        w.strip()
        for s in text.splitlines()
        for w in re.split("(?<=[。！？；，…、])", s.strip())
        if any(x.isalnum() for x in w)
    )


def command(audio, text, output):
    """Shared OneAsr entry point. Use the supplied text as the transcript."""
    exe = engine()
    if exe.name in ("solosub_pair", "solosub_pair.exe"):
        from .paired import MODEL
        return [str(exe), "--single", str(one/"models"/MODEL), str(audio),str(text),str(output)]
    return [
        str(exe), "align",
        "--audio", str(audio), "--text", str(text),
        "--app-root", str(one), "--data-root", str(one),
        "--language", "zh", "--backend", "cpu",
        "--output-dir", str(output), "--events=json",
    ]


def align_one(home, data, text):
    """Publish only a complete timeline. Interrupted work stays outside the cache."""
    home = home.resolve()
    home.mkdir(exist_ok=True, parents=True)
    timeline = home / "block.aligned.timeline.json"
    content = alignment_text(text)
    if not content:
        return 0.0
    ok = home / "ok.json"
    if ok.is_file() and timeline.is_file():
        try:
            meta = read(ok)
            if (
                meta["input"] == hashlib.sha256(data).hexdigest()
                and meta["text"] == hashlib.sha256(content.encode("utf8")).hexdigest()
                and meta["timeline"] == sha(timeline)
            ):
                return 0.0
        except (ValueError, KeyError):
            pass
    from .runs import model_call
    with tempfile.TemporaryDirectory(prefix="align-", dir=home) as name, model_call("align", "OmniASR CTC" if PORTABLE or UNIX_BUNDLE else "OneASR"):
        return _align(home, Path(name), data, content)


def _align(home, scratch, data, content):
    tmp = scratch / "block.wav"
    txt = scratch / "block.txt"
    f = scratch / "block.aligned.json"
    side = scratch / "block.aligned.timeline.json"
    txt.write_text(content, "utf8", newline="\n")
    tmp.write_bytes(data)
    cmd = command(tmp, txt, scratch) + ["--output-json", "--timeline"]
    t = time.monotonic()
    try:
        pr = subprocess.run(
            cmd,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=500,
            env=child_env(),
        )
        elapsed = round(time.monotonic() - t, 3)
        if pr.returncode or not f.exists() or not side.exists():
            (home / "error.txt").write_bytes(pr.stdout[-1800:])
            return -1.0
        d = read(f)
        words = read(side)["words"]
        if not words or any(w["end"] < w["start"] for w in words):
            return -1.0
        (scratch / "ok.json").write_text(
            json.dumps(
                dict(
                    elapsed=elapsed,
                    words=len(words),
                    duration=d["duration"],
                    input=sha(tmp),
                    text=sha(txt),
                    timeline=sha(side),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                )
            ),
            "utf8",
        )
        side.replace(home / side.name)
        (scratch / "ok.json").replace(home / "ok.json")
        return elapsed
    finally:
        if tmp.exists() and tmp.resolve().parent == scratch.resolve():
            tmp.unlink()
