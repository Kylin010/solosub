"""Export a selected subtitle track with optional gap bridging and unchanged onsets."""

from __future__ import annotations

import math
import os
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import sidecar
from .captions import dump, parse_srt

# The first two profiles intentionally use the same interoperable SRT format.
PROFILES = {
    "srt": ("通用 SRT · Premiere / 剪映 / 达芬奇 / Final Cut", "srt", "utf-8-sig"),
    "utf8": ("兼容 SRT · UTF-8 无 BOM", "srt", "utf-8"),
    "vtt": ("WebVTT · 网页与视频平台", "vtt", "utf-8"),
    "ass": ("ASS · 保留上屏位置和样式", "ass", "utf-8-sig"),
    "txt": ("纯文字稿 · 不含时间码", "txt", "utf-8-sig"),
}


DEFAULT_GAP_MS = 500
MAX_GAP_MS = 5000


def checked_gap(value):
    if type(value) is not int or not 0 <= value <= MAX_GAP_MS:
        raise ValueError(f"字幕延长上限应为 0 到 {MAX_GAP_MS} 毫秒的整数。")
    return value


def bridge(rows, gap_ms=DEFAULT_GAP_MS):
    """Fill only short positive gaps, on copies and at integer SRT resolution."""
    checked_gap(gap_ms)
    result = [list(row) for row in rows]
    for i in range(1, len(result)):
        start, end = result[i][0], result[i - 1][1]
        if 0 < round(start * 1000) - round(end * 1000) <= gap_ms:
            result[i - 1][1] = start
    return result


def check_rows(rows):
    if not rows:
        raise ValueError("这条字幕是空的。")
    last = 0
    for i, (start, stop, text) in enumerate(rows, 1):
        if not math.isfinite(start) or not math.isfinite(stop):
            raise ValueError(f"第 {i} 条时间无效。")
        a, b = round(start * 1000), round(stop * 1000)
        if a < last or b <= a or start < 0:
            raise ValueError(f"第 {i} 条时间重叠或时长不足 1 毫秒。")
        if (
            "\x00" in text
            or "\r" in text
            or not all(s.strip() for s in text.split("\n"))
        ):
            raise ValueError(f"第 {i} 条含空行或无效文字。")
        last = b


def read_track(source):
    try:
        cues = parse_srt(Path(source).read_text("utf-8-sig"))
    except (UnicodeError, AssertionError, TypeError, ValueError):
        # Imported SRT can retain nonconsecutive indices and position metadata.
        # Keep the strict internal parser for generated captions.
        from .premiere_picker import read_cues

        cues = [list(row) for row in read_cues(Path(source))]
    check_rows(cues)
    return cues


def render(rows, profile="srt", position=sidecar.DEFAULT_POSITION):
    check_rows(rows)
    _, ext, encoding = PROFILES[profile]
    if ext == "vtt":
        text = dump([(a, b, escape(t, quote=False)) for a, b, t in rows], vtt=True)
    elif ext == "txt":
        text = "\n".join(t.replace("\n", " ") for _, _, t in rows) + "\n"
    elif ext == "ass":
        text = sidecar.render(rows, *position)
    else:
        text = dump(rows)
        if parse_srt(text) != [list(v) for v in rows]:
            raise ValueError("SRT 毫秒时间校验失败。")
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode(encoding)


def export_rows(source, *, gap_ms=DEFAULT_GAP_MS, original=None,
                sentence_breaks=None, double_stops=None, original_gap_ms=DEFAULT_GAP_MS):
    # An existing file may have been edited by hand after the review was made.
    # Recover the unbridged clock only if it still reproduces the entire file.
    rows = read_track(source)
    tracked = original and (original == rows or bridge(original, original_gap_ms) == rows)
    result = bridge(original if tracked else rows, gap_ms)
    if tracked and isinstance(sentence_breaks, dict) and type(double_stops) is bool:
        for i, row in enumerate(result):
            indices = sentence_breaks.get(str(i))
            if not indices or not isinstance(indices, list):
                continue
            letters = list(row[2])
            for j in indices:
                if type(j) is int and 0 < j < len(letters) - 1 and letters[j] in ("。", "\u3000"):
                    letters[j] = "。" if double_stops else "\u3000"
            row[2] = "".join(letters)
    return result


def export(
    source,
    destination,
    profile="srt",
    *,
    position=sidecar.DEFAULT_POSITION,
    gap_ms=DEFAULT_GAP_MS,
    original=None,
    sentence_breaks=None,
    double_stops=None,
    original_gap_ms=DEFAULT_GAP_MS,
):
    source, destination = Path(source), Path(destination)
    ext = PROFILES[profile][1]
    if destination.suffix.lower() != "." + ext:
        raise ValueError("扩展名和所选格式不同。")
    if destination.resolve() in (
        source.resolve(),
        source.with_suffix(".ass").resolve(),
    ):
        raise ValueError("请选择新的文件名，以保留原稿。")
    rows = export_rows(source, gap_ms=gap_ms, original=original,
                       sentence_breaks=sentence_breaks, double_stops=double_stops,
                       original_gap_ms=original_gap_ms)
    contents = render(rows, profile, position)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=destination.parent, prefix=".export-", delete=False
    ) as temp:
        path = Path(temp.name)
        try:
            temp.write(contents)
        except Exception:
            temp.close()
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path, destination)
    finally:
        path.unlink(missing_ok=True)
    return len(rows)
