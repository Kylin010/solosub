"""Identify a model's introductory instructions without stripping spoken narration.

Only inspect a separate leading paragraph. Removing it requires both a distinctive
instruction pattern and an independent transcript supporting the start of the
remaining speech. An ambiguous introduction stays unchanged and is flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .captions import letters


@dataclass(frozen=True)
class Inspection:
    text: str
    status: str = "unchanged"
    removed_chars: int = 0


_RESPONSE_HEADER = re.compile(
    r"(?m)^\s*(?:#{1,6}\s*|\*\*)?(?:最终答案|最终转写|听写结果|转写正文|字幕正文|转录结果|以下为转写结果)"
    r"\s*(?:\*\*)?\s*[：:]?\s*(?:\r?\n|$)"
)
_DIRECTIVE = re.compile(
    r"逐句(?:核听|核对|转写|对照)|按原声辨音|(?:我会|我将|请|需要)(?:根据|按照|按要求|逐字|完整|保留)"
    r"|解题步骤|任务要求|转写要求|0[.．]87\s*倍(?:副本|慢放)"
)
_TOPIC = re.compile(
    r"原声|重复|转写|口误|语气词|听写|主讲|慢放|副本|配乐|音效|时间戳|按键|字幕|录音"
)
_ACTION = re.compile(
    r"保留|忽略|不写|排除|不添加|核对|仅输出|只输出|不执行|不补|不要|不得|只返回"
)
_MARKUP = re.compile(r"(?m)^\s*(?:#{1,6}\s+|\*\*|[1-9]\s*[.、）)]\s*)")
_AGENT_FAILURE = re.compile(
    r"(?im)^[ \t\ufeff]*⚠\ufe0f?[ \t]*agent[ \t]+executor[ \t]+error\s*:"
    r"|(?i:\A\s*agent executor error:\s*generating and executing:)"
)


def require_transcript(text: str) -> None:
    """Reject an ACP failure carried as normal assistant text, even with end_turn.

    Never insert the service message or silently convert it to a quiet segment.
    Call before caching a reply and again before using an existing cache.
    """
    if not isinstance(text, str):
        raise TypeError("听稿必须为文字。")
    if _AGENT_FAILURE.search(text):
        raise ValueError("语音服务返回了执行错误，此段需要重新听写。")


def _overlap(left: str, right: str) -> int:
    """Longest consecutive overlap. Normalization is done by the caller."""
    return SequenceMatcher(a=left, b=right, autojunk=False).find_longest_match().size


def inspect_intro(
    text: str, supporting: list[str] | tuple[str, ...] = ()
) -> Inspection:
    require_transcript(text)
    header = _RESPONSE_HEADER.search(text, 0, 390)
    blank = re.search(r"\r?\n[ \t]*\r?\n", text[:380])
    if not header and not blank:
        return Inspection(text)
    split = header.end() if header else blank.end()
    intro, body = text[:split].strip(), text[split:].lstrip()
    action_count = len(set(_ACTION.findall(intro)))
    structured = bool(_MARKUP.search(intro))
    signal = bool(_DIRECTIVE.search(intro))
    topics = len(set(_TOPIC.findall(intro)))
    if not (signal or header or (structured and action_count >= 2 and topics >= 3)):
        return Inspection(text)
    strong = (
        signal
        and topics >= 2
        and action_count
        and (structured or header or topics >= 3)
    ) or (header and structured and len(letters(intro)) <= 8)
    norm = letters(body)
    if not strong or len(norm) < 6 or not letters(intro):
        return Inspection(text, "review")
    witnesses = [letters(other)[:105] for other in supporting if isinstance(other, str)]
    witnesses = [w for w in witnesses if len(w) >= 5]
    before = letters(intro)
    if not witnesses or any(
        _overlap(before, w) >= min(4, len(before)) for w in witnesses
    ):
        return Inspection(text, "review")
    if not any(_overlap(norm[:22], w[:48]) >= 5 for w in witnesses):
        return Inspection(text, "review")
    return Inspection(body, "isolated", len(text) - len(body))
