"""Local attachment chips for a user-initiated chat. Nothing is sent on paste."""

from __future__ import annotations

import base64
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..live import clean

IMAGES = {".jpeg", ".jpg", ".png", ".bmp", ".webp"}
AUDIO = {".wav", ".flac", ".mp3", ".m4a", ".ogg", ".aac", ".opus"}
TEXT = {".txt", ".md", ".docx", ".srt", ".vtt"}
MAX_BYTES = 24 * 1024 * 1024


@dataclass(frozen=True)
class File:
    name: str
    ext: str
    path: Path | None = field(default=None, repr=False)
    blob: bytes = field(default=b"", repr=False)

    @property
    def size(self):
        return self.path.stat().st_size if self.path else len(self.blob)


def allowed(route):
    kinds = set(TEXT)
    if (
        route.vendor in ("Doubao", "Qwen", "MiMo", "Astra")
        and "asr" not in route.model.lower()
    ):
        kinds.update(IMAGES | AUDIO)
    return kinds


def from_path(path):
    p = Path(path)
    if str(p).startswith(("//", "\\\\")) or not p.is_absolute() or not p.is_file():
        raise ValueError("请选择本机文件。")
    if p.is_symlink() or p.stat().st_size > MAX_BYTES:
        raise ValueError("请选择不超过 24 MB 的本机原文件。")
    return File(p.name, p.suffix.lower(), p)


def validate(route, files):
    if any(x.ext not in allowed(route) for x in files):
        raise ValueError("当前模型不支持这个文件格式。")
    if sum(x.size for x in files) > MAX_BYTES:
        raise ValueError("附件合计请控制在 24 MB 以内。")


def image_file(image):
    from PySide6.QtCore import QBuffer, QIODevice

    if image.isNull():
        raise ValueError("图片无法读取。")
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not image.save(buf, "PNG"):
        raise ValueError("图片编码失败。")
    return File("粘贴的图片.png", ".png", blob=bytes(buf.data()))


def _text(f):
    from .manuscript import read_document

    if f.size > 2 * 1024 * 1024:
        raise ValueError("本次文字附件较长，请只选需要对照的部分。")
    if f.ext == ".docx":
        raw = read_document(f.path)
    else:
        raw = f.path.read_text("utf-8-sig")
    if len(raw) > 48000:
        raise ValueError("单个文字附件超过 48000 字。")
    return clean(raw)


def parts(route, files, question):
    """Build the chosen provider's input schema on the chat thread, not the UI thread."""
    from .. import speaker
    from .intake import normal_wave

    validate(route, files)
    body = []
    words = []
    for f in files:
        if f.ext in TEXT:
            words.append("附件文字\n" + _text(f))
        elif f.ext in IMAGES:
            from PySide6.QtGui import QImage, QImageReader

            if f.path:
                reader = QImageReader(str(f.path))
                reader.setAutoTransform(True)
                image = reader.read()
            else:
                image = QImage.fromData(f.blob)
            raw = image_file(image).blob
            if len(raw) > MAX_BYTES:
                raise ValueError("图片解码后太大，请缩小图片。")
            data = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
            body.append(
                {"type": "image_url", "image_url": {"url": data}}
                if route.chat
                else {"type": "input_image", "image_url": data}
            )
        else:
            import av

            if not f.path:
                raise ValueError("音频文件不可用。")
            with av.open(str(f.path)) as source:
                if (
                    not source.streams.audio
                    or not source.duration
                    or source.duration / av.time_base > 300
                ):
                    raise ValueError("请选取 5 分钟以内的音频片段。")
            with tempfile.TemporaryDirectory(prefix="ss-chat-") as folder:
                path = Path(folder) / "voice.wav"
                normal_wave(f.path, path, 1)
                if path.stat().st_size > MAX_BYTES:
                    raise ValueError("音频太长，请选择更短的片段。")
                data = speaker.audio_part(
                    path.read_bytes(), qwen=route.vendor == "Qwen"
                )
            if route.chat:
                data = {
                    "type": "input_audio",
                    "input_audio": {"data": data["audio_url"], "format": "wav"},
                }
            body.append(data)
    text = "\n\n".join([*words, question])
    if not body:
        return text
    return [*body, {"type": "text" if route.chat else "input_text", "text": text}]
