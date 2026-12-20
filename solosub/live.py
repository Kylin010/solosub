"""A bounded, in-memory text monitor. No headers, attachments or provider state on disk."""

from __future__ import annotations

import json
import math
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from threading import RLock

LABELS = {
    "seed": "主听",
    "omni": "独立听写",
    "clock": "时间参考",
    "web": "联网检索",
    "text": "文字主审",
    "analysis": "全文分析",
    "local": "本地听写",
    "align": "本地对轴",
}
_SAFE_LIMIT = 96_000
_BINARY = re.compile(r"(?i)(?:data:[^,\s]{1,90};base64,)?[A-Za-z0-9+/=_-]{90,}")
_PRIVATE = re.compile(
    r"(?i)bearer\s+\S+|(?:sk-|sk_|ak-)[\w.-]{3,}|(?:api[_-]?key|authorization|access[_-]?token|密钥)"
    r"""[\s"':=]+[^\s",}\]]+|https?://[^\s"'<>]+|[a-z]:[\\/][^"\r\n<>]*|"""
    r"(?:/Users/|/home/|/mnt/|/tmp/)[^\r\n\"<>]+|[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,}"
)


def clean(value, key=""):
    if not isinstance(value, str):
        return ""
    if key:
        value = value.replace(key, "〔已隐藏〕")
    value = _BINARY.sub("〔附件〕", value)
    return _PRIVATE.sub("〔已隐藏〕", value).replace("\x00", "")[:_SAFE_LIMIT]


def reported(value):
    """A model ID may be absent. Never replace it with a guessed provider."""
    if (
        isinstance(value, str)
        and not re.search(r"(?i)sk-|bearer|://|token=|api_key", value)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:@/+-]{0,191}", value)
    ):
        return value
    return ""


def prompt_text(packet, key=""):
    """Select text by schema instead of serializing a potentially enormous request."""
    messages = packet.get("messages") or packet.get("input") or []
    if isinstance(messages, dict):
        messages = messages.get("messages") or []
    if isinstance(messages, str):
        return clean(messages, key)
    lines = []
    if isinstance(packet.get("instructions"), str):
        lines.append(packet["instructions"])
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        parts = msg.get("content", [])
        if isinstance(parts, str):
            lines.append(parts)
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict):
                    continue
                kind = part.get("type")
                if kind in ("input_text", "text") and isinstance(part.get("text"), str):
                    lines.append(part["text"])
                elif kind in ("audio", "input_audio", "audio_url"):
                    lines.append("〔音频片段〕")
                elif kind in ("input_image", "image_url", "video_url"):
                    lines.append("〔画面参考〕")
    return clean("\n".join(lines), key)


def _part_info(part):
    import base64

    kind = part.get("type")
    if kind in ("image_url", "input_image"):
        return "图片", "参考图片"
    if kind == "video_url":
        return "视频", "视频片段"
    if kind not in ("audio", "input_audio", "audio_url"):
        return None
    raw = part.get("audio_url") or part.get("input_audio") or part.get("data") or ""
    if isinstance(raw, dict):
        raw = raw.get("data", "")
    # A short RIFF header is sufficient for the duration. Never copy the payload.
    duration = ""
    if isinstance(raw, str):
        try:
            head = base64.b64decode(raw[:512].split(",")[-1][:336])
            if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
                speed = int.from_bytes(head[28:32], "little")
                mark = head.find(b"data", 36)
                if mark >= 36 and speed > 0:
                    seconds = (
                        int.from_bytes(head[mark + 4 : mark + 8], "little") / speed
                    )
                    if 0 < seconds < 60 * 60 * 12:
                        duration = f"  ·  {int(seconds) // 60:02d}:{seconds % 60:04.1f}"
        except (ValueError, TypeError):
            pass
    return "音频", "音频片段" + duration


def incoming(packet, key="", routes=None):
    """Extract visible message types & origins without copying attachments into the feed."""
    messages = packet.get("messages") or packet.get("input") or []
    if isinstance(messages, dict):
        messages = messages.get("messages") or []
    if isinstance(messages, str):
        messages = [{"content": messages}]
    items = []

    def text(source, value):
        if not isinstance(value, str) or not value.strip():
            return
        value = clean(value, key)
        if value.lstrip().startswith("{"):
            try:
                doc = json.loads(value)
            except (ValueError, RecursionError):
                doc = None
            if isinstance(doc, dict) and isinstance(doc.get("本次待改"), list):
                tracks = {}
                for row in doc["本次待改"]:
                    if (
                        not isinstance(row, list)
                        or len(row) < 3
                        or not isinstance(row[2], list)
                    ):
                        continue
                    chunks = [("待改稿", row[1])] + [
                        v for v in row[2] if isinstance(v, list) and len(v) == 2
                    ]
                    for tag, line in chunks:
                        if not isinstance(tag, str) or not isinstance(line, str):
                            continue
                        labels = []
                        for lane in tag.split(","):
                            role = lane.lstrip("复").replace("asr", "clock")
                            route = (routes or {}).get(role)
                            name = route.name if route else role
                            if role == "clock":
                                name += " ASR"
                            labels.append(
                                name + ("复听" if lane.startswith("复") else "")
                            )
                        tracks.setdefault(" / ".join(labels), []).append(
                            f"#{row[0]}  {line}"
                        )
                items.extend(("文字", k, "\n".join(v)) for k, v in tracks.items())
                remaining = {k: v for k, v in doc.items() if k != "本次待改"}
                items.append(
                    (
                        "文字",
                        "主审资料",
                        json.dumps(remaining, ensure_ascii=False, indent=1),
                    )
                )
                return
            if isinstance(doc, dict):
                value = json.dumps(doc, ensure_ascii=False, indent=1)
        items.append(("文字", source, value))

    text("任务", packet.get("instructions"))
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        source = {
            "system": "任务指令",
            "developer": "任务指令",
            "assistant": "上轮回复",
        }.get(msg.get("role"), "SoloSub")
        parts = msg.get("content")
        if isinstance(parts, str):
            text(source, parts)
        elif isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict):
                    continue
                info = _part_info(part)
                if info:
                    items.append((info[0], source, info[1]))
                elif part.get("type") in ("input_text", "text"):
                    text(source, part.get("text"))
    return items


def public_output(reply, vendor):
    """Provider-visible text only. Never open opaque state or private reasoning blocks."""
    output = reply.get("output")
    content, summary = [], []
    first = (reply.get("choices") or [{}])[0]
    message = first.get("message") or {}
    if isinstance(output, dict):
        message = (output.get("choices") or [{}])[0].get("message") or message
        content.append(output.get("text") or (output.get("sentence") or {}).get("text"))
    body = message.get("content")
    if isinstance(body, str):
        content.append(body)
    elif isinstance(body, list):
        content.extend(
            b.get("text")
            for b in body
            if isinstance(b, dict) and b.get("type") in (None, "text", "output_text")
        )
    if vendor == "DeepSeek":
        summary.append(message.get("reasoning_content"))
    if isinstance(output, list):
        for item in output:
            if item.get("type") == "message":
                content.extend(
                    p.get("text")
                    for p in item.get("content", ())
                    if p.get("type") == "output_text"
                )
            if item.get("type") == "reasoning":
                summary.extend(
                    p.get("text")
                    for p in item.get("summary", ())
                    if p.get("type") == "summary_text"
                )

    def combine(seq):
        return "\n".join(t for t in seq if isinstance(t, str) and t)

    return combine(content) or reply.get("output_text", "") or reply.get(
        "text", ""
    ), combine(summary)


@dataclass
class Turn:
    number: int
    role: str
    model: str
    vendor: str
    stage: str
    prompt: str = field(repr=False)
    started: float = field(default_factory=time.monotonic)
    answer: str = field(default="", repr=False)
    thought: bool = False
    thought_units: int = 0
    state: str = "等待返回"
    elapsed: float | None = None
    tokens: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_input: int = 0
    estimated_output: int = 0
    thought_begin: float | None = None
    answer_begin: float | None = None
    compressed: tuple[int, int] = (0, 0)
    shared: bool = False
    response_model: str = ""
    route_key: tuple = field(default_factory=tuple)
    media: bool = False
    chat: bool = False
    cached: bool = False
    partial: bool = False
    revision: int = 0
    inputs: list = field(default_factory=list, repr=False)

    @property
    def display_model(self):
        return self.response_model or self.model

    @property
    def model_label(self):
        if self.response_model:
            return "返回  " + self.response_model
        return ("缓存  " if self.cached else "请求  ") + self.model

    @property
    def active(self):
        return self.elapsed is None

    @property
    def task(self):
        if self.chat:
            return "追问"
        if self.stage.startswith("judge-") and self.role in ("seed", "omni"):
            return "复听"
        return LABELS.get(self.role, "模型调用")


class Feed:
    """One per video, shared by its worker threads. The UI polls, never blocks the job."""

    def __init__(self, plan=None, settings=None, project=None, clip_key=""):
        from .project_session import preferences

        self.settings = preferences(settings)
        self.plan = plan or {}
        self.project = project
        self.clip_key = clip_key
        self.context = project.snapshot(clip_key, self.plan) if project else {}
        self.lock = RLock()
        self.turns = OrderedDict()
        # Separate from Turn: never replay these provider display fields as chat,
        # subtitles, API request history, usage records, or cached receipts.
        self._visible_reasoning: dict[int, str] = {}
        self.revision = self.serial = 0
        self.debates = []
        self.chat_cost = {}
        self.chat_unknown = 0
        self.completed = False
        self.streaming = self.settings["stream"]

    def begin(
        self, operation, packet, *, key="", chat=False, cached=False, compression=(0, 0)
    ):
        stage, role, vendor, model = operation
        prompt = prompt_text(packet, key)
        with self.lock:
            self.serial += 1
            turn = Turn(
                self.serial,
                role,
                model or packet.get("model", ""),
                vendor or "",
                stage or "",
                prompt,
                chat=chat,
                cached=cached,
            )
            from .project_session import tokens

            turn.inputs = incoming(packet, key, self.plan) if not chat else []
            turn.media = (
                any(k in ("音频", "视频", "图片") for k, _, _ in turn.inputs)
                or "〔音频片段〕" in prompt
                or "〔画面参考〕" in prompt
            )
            requested = self.plan.get(role)
            turn.route_key = (
                turn.vendor,
                requested.model
                if requested and requested.vendor == turn.vendor
                else turn.model,
            )
            turn.estimated_input = 0 if cached else tokens(prompt)
            turn.compressed = compression
            turn.shared = bool(self.project and role != "clock")
            self.turns[turn.number] = turn
            self.revision += 1
            return turn

    def reasoning(self, turn):
        """Only the public DeepSeek reasoning_content field for this live request."""
        if turn.vendor != "DeepSeek" or turn.cached:
            return ""
        with self.lock:
            raw = self._visible_reasoning.get(turn.number, "")
        return clean(raw)

    def delta(self, t, field, value):
        if (
            not isinstance(value, str)
            or not value
            or field not in ("answer", "thought")
        ):
            return
        with self.lock:
            if not t.active:
                return
            if field == "thought" and t.thought_begin is None:
                t.thought_begin = time.monotonic()
            if field == "answer" and t.answer_begin is None:
                t.answer_begin = time.monotonic()
            if field == "thought":
                if t.vendor == "DeepSeek" and not t.cached:
                    current = self._visible_reasoning.get(t.number, "")
                    self._visible_reasoning[t.number] = (current + value)[-_SAFE_LIMIT:]
                t.thought = True
                t.thought_units += sum(5 if c.isascii() else 18 for c in value)
            else:
                t.answer = (t.answer + value)[:_SAFE_LIMIT]
            t.state = "正在思考" if field == "thought" else "正在输出"
            t.revision += 1
            self.revision += 1

    def finish(self, t, reply, status="ok", *, key="", seconds=None):
        try:
            body, summary = public_output(reply, t.vendor)
            usage = reply.get("usage") or {}
            tokens = int(
                usage.get("output_tokens") or usage.get("completion_tokens") or 0
            )
        except (TypeError, AttributeError, ValueError, IndexError):
            body, summary, tokens = "", "", 0
        with self.lock:
            if not t.active:
                return
            t.response_model = reported(reply.get("model")) or t.response_model
            t.elapsed = seconds if seconds is not None else time.monotonic() - t.started
            t.partial = status != "ok" or reply.get("status") in (
                "incomplete",
                "failed",
            )
            choices = reply.get("choices") if isinstance(reply, dict) else None
            if (
                isinstance(choices, list)
                and choices
                and isinstance(choices[0], dict)
                and choices[0].get("finish_reason") == "length"
            ):
                t.partial = True
            t.state = "未完成" if t.partial else "已复用" if t.cached else "已返回"
            t.answer = clean(body or t.answer, key)
            t.thought = bool(summary or t.thought)
            if t.vendor == "DeepSeek" and not t.cached and t.thought:
                visible = summary or self._visible_reasoning.get(t.number, "")
                self._visible_reasoning[t.number] = clean(visible, key)
            from .project_session import tokens as estimate

            t.tokens = tokens
            t.estimated_output = estimate(t.answer) + max(
                estimate(summary), math.ceil(t.thought_units / 18)
            )
            usage = reply.get("usage") or {}
            self.usage(t, usage)
            t.revision += 1
            self.revision += 1
            # Keep the most recent context for each model, including long jobs.
            size, seen = 0, set()
            for old in reversed(self.turns.values()):
                size += (
                    len(old.prompt)
                    + len(self._visible_reasoning.get(old.number, ""))
                    + len(old.answer)
                    + sum(len(s) for _, _, s in old.inputs)
                )
                if (
                    size > 4_000_000
                    and not old.active
                    and not old.chat
                    and old.model in seen
                ):
                    self._visible_reasoning.pop(old.number, None)
                    old.prompt = old.prompt[:420]
                    old.inputs = [
                        (kind, who, line[:380]) for kind, who, line in old.inputs[:5]
                    ]
                    old.answer = old.answer[:1150]
                seen.add(old.model)

    def usage(self, turn, usage):
        if not isinstance(usage, dict):
            return
        with self.lock:
            first = usage.get("input_tokens", usage.get("prompt_tokens"))
            last = usage.get("output_tokens", usage.get("completion_tokens"))
            if type(first) is int:
                turn.input_tokens = first
            if type(last) is int:
                turn.output_tokens = last
            turn.revision += 1
            self.revision += 1

    def cached(self, stage, result, plan, *, historical=False):
        if not isinstance(result, dict) or not result.get("model"):
            return
        model = result["model"]
        names = [k for k in plan if plan[k].model == model]
        role = next(
            (
                k
                for k in names
                if stage == k or stage.startswith((k + "-", "judge-" + k))
            ),
            None,
        )
        if not role:
            if stage.endswith(("-web", "-site", "-search")) or stage == "glossary":
                role = "web"
            elif stage.startswith(("audit-", "prep-")):
                role = "analysis"
            elif stage.startswith(("final-", "judge-")):
                role = "text"
            if role not in names:
                role = names[0] if len(names) == 1 else ""
        if not role:
            return
        body = result.get("text") or result.get("data") or result.get("answers")
        if not body:
            return
        t = self.begin((stage, role, plan[role].vendor, model), {}, cached=True)
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        self.finish(
            t,
            {
                "text": text,
                "usage": result.get("usage"),
                "model": result.get("response_model"),
            },
            seconds=result.get("elapsed", 0),
        )
        if historical:
            t.state = "历史回执"

    def snapshot(self):
        with self.lock:
            return list(self.turns.values())

    def result(self, disputes):
        with self.lock:
            self.debates = list(disputes)
            self.completed = True
            self.revision += 1


def stream_kind(url, vendor, body):
    """Opt in only for the audited front-ends. Other routes keep packet delivery."""
    if body.get("stream") is not False:
        return ""
    if vendor == "DeepSeek" and url == "https://api.deepseek.com/chat/completions":
        return "chat"
    if (
        vendor == "Doubao"
        and url == "https://ark.cn-beijing.volces.com/api/v3/responses"
    ):
        return "responses"
    return ""


def packets(response):
    lines = []
    for raw in response.iter_lines(chunk_size=256):
        if not raw:
            if lines:
                yield b"\n".join(lines).decode("utf8")
                lines = []
        elif raw.startswith(b"data:"):
            lines.append(raw[5:].lstrip())
    if lines:
        yield b"\n".join(lines).decode("utf8")


def assemble(response, kind, emit):
    """An unfinished stream is never a successful subtitle or a reusable receipt."""
    fields, output = {}, []
    for payload in packets(response):
        if payload == "[DONE]":
            if kind == "chat" and fields.get("finish"):
                return {
                    "id": fields.get("id"),
                    "model": fields.get("model"),
                    "usage": fields.get("usage", {}),
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": fields["finish"],
                            "message": {
                                "role": "assistant",
                                "content": "".join(output),
                            },
                        }
                    ],
                }
            break
        data = json.loads(payload)
        name = reported(data.get("model") or (data.get("response") or {}).get("model"))
        if name:
            emit("model", name)
        if data.get("usage"):
            emit("usage", data["usage"])
        if data.get("error") or data.get("type") in ("error", "response.failed"):
            raise ValueError("incomplete model response")
        if kind == "responses":
            tag = data.get("type")
            if tag == "response.output_text.delta":
                emit("answer", data.get("delta"))
            if tag == "response.reasoning_summary_text.delta":
                emit("thought", data.get("delta"))
            if tag in ("response.completed", "response.incomplete"):
                final = data.get("response")
                if isinstance(final, dict) and final.get("status") in (
                    "completed",
                    "incomplete",
                ):
                    return final
                break
            continue
        for key in ("id", "model", "usage"):
            if data.get(key):
                fields[key] = data[key]
        for ch in data.get("choices", []):
            if ch.get("index", 0) != 0:
                continue
            delta = ch.get("delta") or {}
            if delta.get("reasoning_content"):
                emit("thought", delta["reasoning_content"])
            if delta.get("content"):
                output.append(delta["content"])
                emit("answer", delta["content"])
            if ch.get("finish_reason"):
                fields["finish"] = ch["finish_reason"]
    raise ValueError("truncated stream")
