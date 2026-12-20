"""One local Premiere sequence job. The panel sends JSON over stdin, never a key."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from concurrent.futures import CancelledError
from pathlib import Path
from threading import Lock

from .domestic import intake, launch, manuscript, models, pipeline
from .domestic.connection import NetworkPause
from .domestic.diagnostics import NOTICE, call_label
from .interchange import DEFAULT_GAP_MS, checked_gap, read_track

STAGES = {
    "prepare": (5, 20),
    "hear": (20, 60),
    "align": (60, 74),
    "check": (74, 95),
    "export": (95, 99),
}


_output_lock = Lock()


def send(event, **fields):
    with _output_lock:
        print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


class Progress:
    def __init__(self, folder):
        self.folder = folder
        self.percent = 5
        self.message = "准备生成"
        self.active = Counter()
        self.last_returned = None
        self.lock = Lock()

    def prior_receipts(self, work):
        """Offer only a paused sibling's matching receipts, never its audio or outputs."""
        root = self.folder.parent
        if (
            root.name != "Premiere"
            or not re.fullmatch(r"job-[a-zA-Z0-9]{6}", self.folder.name)
            or not re.fullmatch(r"进度-[0-9a-f]{16}", work.name)
            or work.parent != self.folder / "字幕"
        ):
            return None
        try:
            candidates = []
            for folder in root.glob("job-??????"):
                if folder == self.folder:
                    continue
                previous = folder / "字幕" / work.name
                if not previous.is_dir() or previous.resolve() != previous:
                    continue
                candidates.extend(previous.glob("用量-*.json"))
            if not candidates:
                return None
            last = max(candidates, key=lambda f: f.stat().st_mtime_ns)
            if last.resolve() != last:
                return None
            report = json.loads(last.read_text("utf8"))
            if (
                report.get("status") != "failed"
                or report.get("error_type") != "NetworkPause"
            ):
                return None
            calls = last.parent / "calls"
            if calls.is_dir() and calls.resolve() == calls:
                return calls
        except (OSError, ValueError, AttributeError):
            # Unrelated or inaccessible project folders are never modified.
            return None
        return None

    def __call__(self, _message):
        # Do not expose the engine's verbose log or prompt text on the panel.
        pass

    def progress(self, phase, fraction, message, **fields):
        a, b = STAGES.get(phase, (5, 99))
        with self.lock:
            self.percent = max(
                self.percent, round(a + (b - a) * min(1, max(0, fraction)))
            )
            self.message = message
            self.stats = {
                k: fields[k]
                for k in ("cost", "usd", "unmetered", "terms", "searches")
                if k in fields
            }
            self.emit()

    def emit(self):
        send(
            "progress",
            percent=self.percent,
            message=self.message,
            models=list(self.active),
            returned_model=self.last_returned,
            **getattr(self, "stats", {}),
        )

    def model_response(self, role, model):
        with self.lock:
            self.last_returned = call_label(role=role,model=model)
            self.emit()

    def model_activity(self, role, model, delta):
        label = call_label(role=role, model=model)
        with self.lock:
            self.active[label] += delta
            if self.active[label] <= 0:
                self.active.pop(label, None)
            self.emit()

    def stopped(self):
        return (self.folder / "cancel.request").is_file()

    def network(self, offline):
        with self.lock:
            self.message = "网络中断，等待恢复" if offline else "连接恢复，继续生成"
            self.emit()


BOOLEAN_OPTIONS = (
    "production",
    "auto_terms",
    "game_library",
    "store",
    "semantic",
    "name_review",
    "final_audit",
    "neon_audit",
    "frame_reference",
    "extended_search",
    "selective_review",
    "single_line",
    "double_stops",
)


def export_options(cfg, destination, profile_path=None):
    """Only configuration and local references, never keys or voice samples."""
    data = {key: getattr(cfg, key) for key in BOOLEAN_OPTIONS}
    data.update(
        speech=cfg.speech,
        strong=list(cfg.strong),
        efforts=cfg.efforts,
        caption_x=cfg.caption_x,
        caption_y=cfg.caption_y,
        caption_lengths=cfg.caption_lengths,
        gap_ms=cfg.gap_ms,
        routes=models.export(cfg.routes),
        folder=str(destination),
        profile_path=str(profile_path or "") if cfg.profile else "",
        voice_examples=bool(cfg.profile and any(a for _, a in cfg.profile.examples)),
    )
    return data


def options(payload):
    from .domestic import reasoning
    from .domestic.studio import TYPES
    from .typeset import profile

    if not isinstance(payload, dict) or not isinstance(
        payload.get("settings", {}), dict
    ):
        raise TypeError("面板配置格式错误。")
    settings = payload.get("settings", {})

    def text(key, limit):
        value = payload.get(key, "")
        if key == "prompt" and isinstance(value, str) and len(value) > limit:
            raise ValueError(intake.prompt_warning(len(value)))
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError("请检查序列标题、项目与提示词。")
        return value.strip()

    kind = text("kind", 60) or "自动判断"
    mode, category = TYPES.get(kind, ("commentary", kind))
    title = text("title", 300) or "剪辑序列"
    project = text("project", 200)
    web = payload.get("web", True)
    clock = payload.get("cloud_clock", False)
    if type(web) is not bool or type(clock) is not bool:
        raise ValueError("请检查联网和对轴选项。")
    routes = models.resolve(settings.get("routes"))
    if not clock:
        routes["clock"] = models.route("clock", "Local")
    elif routes["clock"].vendor == "Local":
        routes["clock"] = models.route("clock", "Qwen")
    values = {"production": True, "auto_terms": True}
    for key in BOOLEAN_OPTIONS:
        if key not in settings or (key == "name_review" and settings[key] is None):
            continue
        if type(settings[key]) is not bool:
            raise ValueError("请检查转写设置。")
        values[key] = settings[key]
    if values.get("frame_reference"):
        values["final_audit"] = True
    values["gap_ms"] = checked_gap(settings.get("gap_ms", DEFAULT_GAP_MS))
    strong = settings.get("strong", [])
    if (
        not isinstance(strong, list)
        or len(strong) > 50
        or not all(isinstance(v, str) and 1 <= len(v) <= 80 for v in strong)
    ):
        raise ValueError("请检查强热词，每个词独立填写，最多 50 个。")
    for key, default in (("caption_x", 50), ("caption_y", 4)):
        v = settings.get(key, default)
        if type(v) is not int or not 0 <= v <= 100:
            raise ValueError("请检查字幕位置。")
        values[key] = v
    speech = settings.get("speech", "keep")
    efforts = settings.get("efforts", {})
    if speech not in ("keep", "clean") or not isinstance(efforts, dict):
        raise ValueError("请检查卡顿与推理档位。")
    voice = None
    if settings.get("profile_path"):
        from . import speaker

        voice = speaker.load(
            settings["profile_path"],
            text_only=settings.get("voice_examples") is not True,
        )
    if kind == "口播转文字" and not project:
        title = ""
        web = False
    cfg = intake.Settings(
        **values,
        title=title,
        use_title=True,
        tags=project,
        category=category,
        mode=mode,
        prompt=text("prompt", intake.PROMPT_LIMIT),
        web=web,
        speech=speech,
        strong=tuple(dict.fromkeys(strong)),
        manuscript=manuscript.clean(payload.get("manuscript", "")),
        profile=voice,
        local=intake.DEFAULT_LOCAL if launch.installed_local() else None,
        routes=routes,
        sparse_timeline=True,
        efforts=efforts,
        caption_lengths=profile(
            settings.get("caption_lengths") or {"solo": [2, 14, 18]}
        ),
    )
    reasoning.resolve(routes, cfg)
    return cfg


def execute(audio, payload, *, runner=None):
    cfg = options(payload)
    audio = Path(audio).resolve(strict=True)
    if audio.suffix.lower() not in (".wav", ".mp4"):
        raise ValueError("请选择 Premiere 导出的音频或参考视频。")
    if cfg.frame_reference and audio.suffix.lower() != ".mp4":
        raise ValueError("画面复核需要 PR 导出参考视频。")
    import av

    with av.open(str(audio)) as media:
        if not media.streams.audio:
            raise ValueError("序列没有可解码的音频。")
        stream = media.streams.audio[0]
        duration = (
            float(stream.duration * stream.time_base)
            if stream.duration
            else float(media.duration or 0) / av.time_base
        )
    expected = float(payload.get("seconds", 0))
    if duration <= 0 or not math.isfinite(expected) or expected < 0:
        raise ValueError("请检查序列声音和时长。")
    if expected and abs(duration - expected) > max(0.3, expected * 0.0001):
        raise ValueError(
            "导出音频时长与所选序列范围不符，已停止提交。请刷新范围后重试。"
        )
    target = audio.parent / "字幕"
    # Build both layouts for the panel. Its selected lane controls insertion.
    cfg.single_line = False
    info = (runner or pipeline.run)(audio, target, cfg, report=Progress(audio.parent))
    return delivery(audio, target, info, duration)


def delivery(audio, target, info, duration):
    from types import SimpleNamespace

    from .domestic.preview import doubts

    main = target / info["subtitle_file"]
    single = main.with_name(main.stem + " · 单行.srt")
    variants = {}
    for lane, file in (("dual", main), ("single", single)):
        if file.is_file():
            rows = read_track(file)
            if rows[-1][1] > duration + 0.1:
                raise ValueError("成稿超过序列时长，已保留输出供检查。")
            variants[lane] = {"path": str(file), "count": len(rows), "end": rows[-1][1]}
    if "dual" not in variants:
        raise ValueError("没有生成可导入的 SRT。")
    return {
        "tracks": variants,
        "folder": str(target),
        "media": str(audio),
        "terms": info.get("approved_terms", [])[:50],
        "problems": doubts(SimpleNamespace(stats=info,result=main)),
        "review": str(target / "打开字幕复听.html")
        if (target / "打开字幕复听.html").is_file()
        else "",
        "script": str(target / "口播文稿.txt")
        if (target / "口播文稿.txt").is_file()
        else "",
        "warnings": [str(v)[:200] for v in info.get("alerts", [])][:4],
        "elapsed": info.get("elapsed", 0),
        "usd": info.get("current", {}).get("current_usd", 0),
        "unmetered": info.get("current", {}).get("unmetered", 0),
        "reference": info.get("quality", {}).get("editor", {}).get("manuscript"),
        "amount": info.get("current", {}).get("current_cny"),
        "alerts": len(info.get("alerts", [])),
        "api_warning": next(
            (
                alert
                for alert in info.get("alerts", ())
                if isinstance(alert, str) and alert.startswith(NOTICE)
            ),
            "",
        ),
        "resumed": info.get("resumed_calls", 0),
    }


def align_only(audio, payload):
    """Use only the WAV rendered by Premiere. Never resolve a cloud model or API key."""
    from . import retime

    audio = Path(audio).resolve(strict=True)
    if audio.suffix.lower() != ".wav" or not audio.is_file():
        raise ValueError("仅对轴需要 PR 导出的 WAV 音轨。")
    seconds = payload.get("seconds")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("请重新确认 PR 导出范围。")
    script, digest = payload.get("script"), payload.get("digest")
    if not isinstance(script, str) or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("请重新选择用于对轴的 SRT 或 TXT。")

    def progress(percent, text):
        send("progress", percent=percent, message=text, models=["本地 · OmniASR CTC"])

    srt = retime.run(
        audio, script, expected=seconds, digest=digest, destination=audio.parent,
        stopped=Progress(audio.parent).stopped, report=progress,
    )
    return {"srt": srt}


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-manuscript", action="store_true")
    mode.add_argument("--align-only", action="store_true")
    parser.add_argument("audio", type=Path)
    args = parser.parse_args()
    try:
        if args.read_manuscript:
            if args.audio.suffix.casefold() not in (".txt", ".md", ".docx"):
                raise ValueError("请选择 TXT、MD 或 DOCX。")
            send("draft", text=manuscript.read_document(args.audio))
            return 0
        payload = json.load(sys.stdin)
        result = (align_only if args.align_only else execute)(args.audio, payload)
        send("ready", **result)
    except CancelledError:
        if args.align_only:
            send("ready", cancelled=True)
            return 0
        send("error", message="已停止生成，保留已完成的进度。")
        return 1
    except NetworkPause as exc:
        send("error", message=launch.error_message(exc), resumable=True)
        return 1
    except Exception as exc:  # noqa: BLE001 - only return sanitized messages through the process boundary
        send("error", message=launch.error_message(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
