"""Local forced alignment of a finished script. Only the timecodes come from OneAsr."""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import unicodedata
from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from . import align
from .domestic.manuscript import decode_text

_TIME = r"\d{1,4}:[0-5]\d:[0-5]\d[,.]\d{3}"
_STAMP = re.compile(rf"(?m)^[ \t]*({_TIME})([ \t]*-->[ \t]*)({_TIME})[^\r\n]*")
_TAG = re.compile(
    r"</?(?:font|b|i|u|s|span|ruby|rt|br)\b[^>]*>|\{\\[^}]*\}", re.IGNORECASE
)


def _parts(text):
    # Old timecodes may overlap, be placeholders or even be out of order.
    rows = []
    for block in re.split(r"\r?\n[ \t]*\r?\n", text.strip("\r\n")):
        if not block.strip():
            continue
        lines = block.strip("\r\n").splitlines()
        first = int(lines[0].strip().isdigit())
        stamp = _STAMP.fullmatch(lines[first]) if first < len(lines) else None
        if not stamp or len(_STAMP.findall(block)) != 1 or len(lines) <= first + 1:
            raise ValueError(f"请检查第 {len(rows) + 1} 条字幕的时间格式和空行。")
        rows.append((stamp[1], stamp[3], "\n".join(lines[first + 1 :])))
    if not rows or len(rows) != len(_STAMP.findall(text)):
        raise ValueError("没有读到完整的 SRT 字幕。")
    return rows


def _spoken(text):
    return " ".join(html.unescape(_TAG.sub(" ", text)).replace("\\N", " ").split())


def _letters(text):
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    )


@dataclass(frozen=True)
class Draft:
    path: Path
    digest: str
    source: str
    lines: list[str]


def read_draft(path):
    path = Path(path).resolve(strict=True)
    ext = path.suffix.casefold()
    if ext not in (".srt", ".txt") or not path.is_file():
        raise ValueError("请选择 SRT 字幕或 TXT 文稿。")
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("稿件超过 16 MB，请按录制分集处理。")
    data = path.read_bytes()
    text = decode_text(data)
    if "\x00" in text or "\ufffd" in text:
        raise ValueError("稿件有乱码，请另存为 UTF-8 后重试。")
    if ext == ".srt":
        lines = [row[2] for row in _parts(text)]
    else:
        if _STAMP.search(text):
            raise ValueError("这份 TXT 含有时间码，请以 SRT 格式打开。")
        lines = [s for s in text.splitlines() if s.strip()]
    if not lines:
        raise ValueError("没有可对齐的文字。")
    for i, line in enumerate(lines, 1):
        if not _letters(_spoken(line)):
            raise ValueError(f"第 {i} 条只有符号或样式，请核对这条字幕。")
    return Draft(path, hashlib.sha256(data).hexdigest(), text, lines)


def _ms(stamp):
    h, m, s, ms = map(int, re.split("[:,.]", stamp))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _clocks(draft, response, duration_ms):
    """Map the aligner's one-line cues back onto the original (possibly multi-line) cues."""
    rows = _parts(response)
    if len(rows) != len(draft.lines):
        raise ValueError(
            f"原稿 {len(draft.lines)} 条，对轴只返回了 {len(rows)} 条。为防错位，未导出。"
        )
    previous = 0
    times = []
    for i, ((a, b, text), original) in enumerate(zip(rows, draft.lines), 1):
        start, end = _ms(a), _ms(b)
        if not previous <= start < end <= duration_ms + 100:
            raise ValueError(f"第 {i} 条没有可靠的时间，请核对音轨和文稿顺序。")
        if _letters(_spoken(text)) != _letters(_spoken(original)):
            raise ValueError(f"第 {i} 条文字与原稿不符，为防错位，未导出。")
        times.append((start, min(end, duration_ms)))
        previous = end
    return times


def restore(draft, clocks):
    from .captions import timestamp

    times = []
    previous = 0
    for start, end in clocks:
        if not previous <= start < end:
            raise ValueError("无法确认对轴后的字幕顺序，未导出。")
        times.append((timestamp(start / 1000), timestamp(end / 1000)))
        previous = end
    if draft.path.suffix.casefold() == ".srt":
        pairs = iter(times)

        def replace(m):
            a, b = next(pairs)
            return (
                m[0][: m.start(1) - m.start()]
                + a
                + m[2]
                + b
                + m[0][m.end(3) - m.start() :]
            )

        output = _STAMP.sub(replace, draft.source)
    else:
        output = (
            "\r\n\r\n".join(
                f"{i}\r\n{a} --> {b}\r\n{line}"
                for i, ((a, b), line) in enumerate(zip(times, draft.lines), 1)
            )
            + "\r\n"
        )
    if [r[2] for r in _parts(output)] != draft.lines:
        raise ValueError("原文或换行校验失败，未导出。")
    return output, previous / 1000


def _check_stop(stopped):
    if stopped():
        raise CancelledError


def _run(cmd, folder, stopped, error, report=None):
    # Do not pass credentials, host plug-in settings or Python configuration to native tools.
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "SYSTEMDRIVE",
        "TMP",
        "TEMP",
        "LOCALAPPDATA",
        "USERPROFILE",
        "USERDOMAIN",
        "APPDATA",
        "PROGRAMDATA",
        "NUMBER_OF_PROCESSORS",
        "PATHEXT",
        "PATH",
        "OMP_NUM_THREADS",
        "RAYON_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "CUDA_VISIBLE_DEVICES",
    }
    env = {k: v for k, v in align.child_env().items() if k.upper() in allowed}
    events = folder / "worker-output.tmp"
    _check_stop(stopped)
    with (
        events.open("wb") as log,
        events.open("rb") as incoming,
        subprocess.Popen(
            cmd,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child,
    ):
        try:
            while child.poll() is None:
                _check_stop(stopped)
                if report:
                    for line in incoming:
                        try:
                            event = json.loads(line)
                        except (UnicodeError, ValueError):
                            continue
                        if isinstance(event, dict) and event.get("event") == "stage":
                            stage = {
                                "loading_aligner": (35, "正在加载本地对轴模型"),
                                "aligning": (50, "正在对齐原声与字幕"),
                                "exporting": (70, "正在核对时间码"),
                            }.get(event.get("key"))
                            if stage:
                                report(*stage)
                try:
                    child.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
        _check_stop(stopped)
        if child.returncode:
            raise ValueError(f"{error}（退出码 {child.returncode}）。")


def _save(folder, stem, content):
    folder.mkdir(parents=True, exist_ok=True)
    encoded = content.encode("utf-8-sig")
    for i in range(1, 10001):
        path = folder / (stem + ".已对轴" + (f"-{i}" if i > 1 else "") + ".srt")
        try:
            stream = path.open("xb")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(encoded)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return path
    raise ValueError("同名副本过多，请换一个输出目录。")


def run(
    media,
    script,
    *,
    track=1,
    destination=None,
    expected=None,
    digest=None,
    report=lambda *args: None,
    stopped=lambda: False,
):
    """Use the selected 1-based audio stream and keep its leading silence."""
    from .domestic.intake import wave_command

    _check_stop(stopped)
    draft = read_draft(script)
    if digest is not None and draft.digest != digest:
        raise ValueError("稿件已经变化，请重新选择文件。")
    media = Path(media).resolve(strict=True)
    if not media.is_file() or type(track) is not int or track < 1:
        raise ValueError("请重新选择原声和音轨。")
    source_stat = media.stat()
    align.check_runtime()
    folder = Path(destination) if destination else draft.path.parent
    with TemporaryDirectory(prefix="solosub-retime-") as tmp:
        scratch = Path(tmp)
        wav = scratch / "voice.wav"
        txt = scratch / "draft.txt"
        report(8, "正在读取所选音轨")
        _run(
            wave_command(media, wav, track, local_only=True),
            scratch,
            stopped,
            "无法解码所选音轨，请检查原声",
        )
        from . import retime_guard

        energy, samples = retime_guard.levels(wav, lambda: _check_stop(stopped))
        ms = round(samples / 16)
        if expected is not None and abs(ms - expected * 1000) > max(
            300, expected * 0.1
        ):
            raise ValueError("PR 导出时长与所选范围不符，请刷新序列后重试。")
        report(22, f"准备对齐 {len(draft.lines)} 条字幕")
        txt.write_text(
            "\n".join(map(_spoken, draft.lines)) + "\n", "utf-8", newline="\n"
        )
        _run(
            align.command(wav, txt, scratch),
            scratch,
            stopped,
            "本地对轴失败，请检查稿件与模型",
            report,
        )
        aligned = scratch / "voice.aligned.srt"
        if not aligned.is_file():
            raise ValueError("没有生成时间码，请检查原声和文稿是否对应。")
        clocks = _clocks(draft, aligned.read_text("utf-8-sig"), ms)
        report(72, "本地核对停顿与字音")

        def scores(cmd):
            _run(cmd, scratch, stopped, "本地读音核对失败")
            return (scratch / "worker-output.tmp").read_bytes()

        issues, sampled = retime_guard.check(
            wav,
            clocks,
            [_spoken(s) for s in draft.lines],
            energy,
            samples,
            scores,
            progress=lambda f: report(72 + round(f * 24), "正在核对整轨字音"),
        )
        report(97, "逐条核对原文和换行")
        content, end = restore(draft, clocks)
    _check_stop(stopped)
    current = media.stat()
    if (current.st_size, current.st_mtime_ns) != (
        source_stat.st_size,
        source_stat.st_mtime_ns,
    ):
        raise ValueError("对轴时原声文件已变化，请重新处理。")
    if (
        draft.path.stat().st_size > 16 * 1024 * 1024
        or hashlib.sha256(draft.path.read_bytes()).hexdigest() != draft.digest
    ):
        raise ValueError("对轴时稿件已变化，请重新处理。")
    _check_stop(stopped)
    output = _save(folder, draft.path.stem, content)
    return {
        "path": str(output),
        "count": len(draft.lines),
        "end": end,
        "issues": issues,
        "sampled": sampled,
    }
