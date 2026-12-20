"""Optional, explicit short pronunciation examples for one speaker.

Only locally prepared, identified WAV files accompany requests. Neither the
model nor a transcript can supply a path. A text-only run loads no audio.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import subprocess
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path

from .align import child_env, ffmpeg


class InvalidProfile(ValueError):
    """The profile on disk does not conform to the saved file format."""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _wav(pcm):
    data = io.BytesIO()
    with wave.open(data, "wb") as dst:
        dst.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        dst.writeframes(pcm)
    return data.getvalue()


def _read_example(path, item):
    name = item.get("file")
    if (
        not isinstance(name, str)
        or Path(name).name != name
        or not name.endswith(".wav")
    ):
        raise ValueError("发音示例必须是档案同目录中的 WAV 文件。")
    clip = (path.parent / name).resolve(strict=True)
    if clip.parent != path.parent or clip.stat().st_size > 16 * 32000 + 4096:
        raise ValueError("请用短语音重新生成发音示例。")
    raw = clip.read_bytes()
    if _sha(raw) != item.get("sha256"):
        raise ValueError("发音示例已经变更，请重新标注或使用纯文字模式。")
    try:
        with wave.open(io.BytesIO(raw)) as src:
            if (src.getframerate(), src.getnchannels(), src.getsampwidth()) != (
                16000,
                1,
                2,
            ):
                raise ValueError("发音示例需要 16 kHz 单声道 PCM16。")
            data = src.readframes(src.getnframes())
            if len(data) != src.getnframes() * 2 or not 3200 <= len(data) <= 16 * 32000:
                raise ValueError("示例过短、过长或不完整。")
    except (wave.Error, EOFError) as exc:
        raise ValueError("发音示例无法读取。") from exc
    # Strip unrelated chunks or metadata before passing any audio to a provider.
    return _wav(data)


def _rate(value):
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not 0.65 <= value <= 1
    ):
        raise ValueError("复听速度应在 0.65 到 1 之间。")
    return float(value)


def _line(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("发音档案包含空的例句或词条。")
    return text.strip()


@dataclass(frozen=True, repr=False)
class Profile:
    name: str
    terms: tuple[str, ...]
    notes: str
    rate: float | None
    examples: tuple[tuple[str, bytes | None], ...]
    source: Path | None = field(default=None, compare=False, repr=False)

    @property
    def stamp(self):
        signature = [
            "voice-1",
            self.name,
            self.terms,
            self.notes,
            self.rate,
            [(text, _sha(wav) if wav else None) for text, wav in self.examples],
        ]
        return _sha(json.dumps(signature, ensure_ascii=False).encode())

    def scene(self, data):
        scene = VoiceScene(data)
        scene.profile = self
        scene["speaker_stamp"] = self.stamp
        scene["keywords"] = list(
            dict.fromkeys([self.name, *self.terms, *data.get("keywords", [])])
        )
        scene["examples"] = list(
            dict.fromkeys(
                [text for text, _ in self.examples] + list(data.get("examples", []))
            )
        )
        scene["scene"] = "\n".join(
            filter(None, [data.get("scene", ""), "主讲人 " + self.name, self.notes])
        )
        return scene


class VoiceScene(dict):
    """JSON serialization contains the profile hash and display text, never audio."""

    profile: Profile


def load(path, *, text_only=False):
    path = Path(path).resolve(strict=True)
    data = json.loads(path.read_text("utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("无法识别发音档案版本。")
    if not isinstance(data.get("terms", []), list) or not isinstance(
        data.get("examples", []), list
    ):
        raise InvalidProfile("词表和例句必须是列表。")
    if not isinstance(data.get("notes", ""), str):
        raise InvalidProfile("发音说明必须是文本。")
    samples = []
    for item in data.get("examples", []):
        if not isinstance(item, dict):
            raise InvalidProfile("发音示例格式无效。")
        text = _line(item.get("text"))
        wav = None if text_only or "file" not in item else _read_example(path, item)
        samples.append((text, wav))
    return Profile(
        _line(data.get("name")),
        tuple(map(_line, data.get("terms", []))),
        data.get("notes", "").strip(),
        _rate(data.get("rate")),
        tuple(samples),
        source=path,
    )


def audio_part(raw, *, qwen=False):
    value = {
        "type": "input_audio",
        "audio_url": "data:audio/wav;base64," + base64.b64encode(raw).decode("ascii"),
    }
    if qwen:
        value["format"] = "wav"
    return value


def reference_parts(scene, *, qwen=False):
    profile = getattr(scene, "profile", None)
    if profile is None:
        return []
    parts = []
    for text, wav in profile.examples:
        if wav is None:
            continue
        parts.append(
            {
                "type": "input_text",
                "text": "历史发音样例，仅用于辨音，禁止写进新字幕。对应文字 " + text,
            }
        )
        parts.append(audio_part(wav, qwen=qwen))
    if parts:
        parts.append(
            {
                "type": "input_text",
                "text": "样例到此结束。请只转写接下来的目标录音，未听到时不要添加示例中的字词。",
            }
        )
    return parts


def speed(scene):
    rate = getattr(getattr(scene, "profile", None), "rate", None)
    if rate is None and scene and scene.get("listen_first"):
        return .87
    return rate


def slowed(wav, rate):
    hz = round(_rate(rate) * 16000)
    result = subprocess.run(
        [
            str(ffmpeg()),
            "-v",
            "error",
            "-nostdin",
            "-i",
            "pipe:0",
            "-af",
            f"asetrate={hz},aresample=16000",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=wav,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        capture_output=True,
        timeout=45,
        env=child_env(),
        check=True,
    )
    return _wav(result.stdout)


def extra_pass(scene, wav, *, qwen=False):
    rate = speed(scene)
    if rate is None or rate == 1:
        return []
    return [
        {
            "type": "input_text",
            "text": "接下来是目标片段的低速副本，用于辨音。同一内容只写一份。",
        },
        audio_part(slowed(wav, rate), qwen=qwen),
    ]


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        buf = Path(tmp.name)
        tmp.write(data)
    try:
        os.replace(buf, path)
    finally:
        buf.unlink(missing_ok=True)


def add(path, name, media, start, end, text, *, track=1, rate=None):
    """Append one explicitly marked utterance. This operation is offline."""
    text = _line(text)
    name = _line(name)
    rate = _rate(rate)
    if (
        not all(map(math.isfinite, (start, end)))
        or start < 0
        or not 0.1 <= end - start <= 16
        or track < 1
    ):
        raise ValueError("请给出正确音轨和 0.1 至 16 秒的示例起止时间。")
    path = Path(path).resolve()
    if path.suffix.casefold() != ".json":
        raise ValueError("发音档案路径必须以 .json 结尾。")
    if path.exists():
        profile = load(path)
        if profile.name != name:
            raise ValueError("这份档案属于另一位主讲人。")
        data = json.loads(path.read_text("utf-8-sig"))
    else:
        data = {"version": 1, "name": name, "examples": []}
    source = Path(media).resolve(strict=True)
    if source == path:
        raise ValueError("档案路径不能指向原始媒体。")
    result = subprocess.run(
        [
            str(ffmpeg()),
            "-nostdin",
            "-v",
            "error",
            "-ss",
            str(start),
            "-i",
            str(source),
            "-t",
            str(end - start),
            "-map",
            f"0:a:{track - 1}",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        capture_output=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        env=child_env(),
    )
    pcm = result.stdout
    if len(pcm) < 3200 or abs(len(pcm) / 32000 - (end - start)) > 0.065:
        raise ValueError("示例范围超出实际录音。")
    raw = _wav(pcm[: 16 * 32000])
    fingerprint = _sha(raw)
    path.parent.mkdir(exist_ok=True, parents=True)
    clip = path.with_name("voice-" + fingerprint + ".wav")
    if clip.exists():
        if clip.is_symlink() or _sha(clip.read_bytes()) != fingerprint:
            raise ValueError("示例文件已被修改。")
    else:
        _write(clip, raw)
    rows = data.setdefault("examples", [])
    rows[:] = [r for r in rows if r.get("sha256") != fingerprint]
    rows.append({"file": clip.name, "sha256": fingerprint, "text": text})
    if rate is not None:
        data["rate"] = rate
    _write(path, json.dumps(data, ensure_ascii=False, indent=2).encode())
    return load(path)


def add_from_srt(path, name, media, srt, rows, *, track=1, rate=None):
    """Add only the user's chosen, corrected subtitle rows, using the original recording."""
    from .captions import parse_srt

    path = Path(path).resolve()
    srt = Path(srt).resolve(strict=True)
    if path == srt or path == Path(media).resolve() or path.suffix.lower() != ".json":
        raise ValueError("请为发音档案指定单独的 JSON 文件。")
    try:
        cues = parse_srt(srt.read_text("utf-8-sig"))
    except (ValueError, IndexError, AssertionError) as exc:
        raise ValueError("请使用序号连续且时间码正确的 UTF-8 SRT。") from exc
    ids = list(dict.fromkeys(rows))
    if not ids or any(type(i) is not int or i <= 0 or i > len(cues) for i in ids):
        raise ValueError("请填写要加入档案的有效字幕序号，首句序号为 1。")
    stored = {"version": 1, "name": _line(name), "examples": []}
    if path.exists():
        old = load(path)
        if old.name != _line(name):
            raise ValueError("这份档案属于另一位主讲人。")
        stored = json.loads(path.read_text("utf-8-sig"))
    path.parent.mkdir(parents=True, exist_ok=True)
    # Check all marked intervals first, then publish a single updated manifest.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".samples-") as tmp:
        part = Path(tmp) / "clips.json"
        for i in ids:
            a, b, text = cues[i - 1]
            add(part, name, media, a, b, text.replace("\n", ""), track=track, rate=rate)
        incoming = json.loads(part.read_text("utf-8-sig"))
        additions = incoming["examples"]
        for item in additions:
            target = path.parent / item["file"]
            if target.is_symlink() or (
                target.exists() and _sha(target.read_bytes()) != item["sha256"]
            ):
                raise ValueError("已有语音样例不匹配，请核对发音档案。")
        for item in additions:
            target = path.parent / item["file"]
            if not target.exists():
                _write(target, (part.parent / item["file"]).read_bytes())
        updated = {item["sha256"] for item in additions}
        stored["examples"] = [
            item
            for item in stored.get("examples", [])
            if item.get("sha256") not in updated
        ] + additions
        if rate is not None:
            stored["rate"] = _rate(rate)
        _write(path, json.dumps(stored, ensure_ascii=False, indent=2).encode())
    return load(path)


def main():
    p = argparse.ArgumentParser(
        description="离线添加一条本人确认过的短语音和正确文字。时间单位为秒。"
    )
    p.add_argument("profile", type=Path)
    p.add_argument("media", type=Path)
    p.add_argument("--name", required=True)
    p.add_argument("--start", type=float)
    p.add_argument("--end", type=float)
    p.add_argument("--text")
    p.add_argument("--from-srt", type=Path, help="已校正的 UTF-8 字幕")
    p.add_argument(
        "--rows", type=int, nargs="+", help="只导入这些已确认的行号，例 3 8 21"
    )
    p.add_argument("--track", type=int, default=1)
    p.add_argument("--rate", type=float)
    args = p.parse_args()
    single = (args.start, args.end, args.text)
    if args.from_srt or args.rows:
        if not (args.from_srt and args.rows) or any(v is not None for v in single):
            p.error("按行选取请同时使用 --from-srt 与 --rows，省略起止和文字。")
        result = add_from_srt(
            args.profile,
            args.name,
            args.media,
            args.from_srt,
            args.rows,
            track=args.track,
            rate=args.rate,
        )
    else:
        if any(v is None for v in single):
            p.error("手工标注需要 --start、--end、--text。")
        result = add(
            args.profile,
            args.name,
            args.media,
            *single,
            track=args.track,
            rate=args.rate,
        )
    print(f"已保存 {len(result.examples)} 条样例，本次没有联网。")


if __name__ == "__main__":
    main()
