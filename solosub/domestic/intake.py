"""Read one selected track, collect independent hypotheses, and persist per-call receipts."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import wave
from concurrent.futures import CancelledError, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from .. import dialogue, lessons, qwen, runs, transcript_guard, webcheck
from ..align import check_runtime, child_env, ffmpeg
from ..cli import blob_at, inspect, windows
from ..distribution import RESOURCES
from ..interchange import DEFAULT_GAP_MS, checked_gap
from . import library, reasoning
from .diagnostics import NOTICE, STEPS, ReceiptError, call_label
from .keys import Credentials
from .providers import (
    SEED_MODEL,
    VERSION,
    Domestic,
    ServiceError,
    Truncated,
    clean_text,
)

SR = 16000
DEFAULT_LOCAL = RESOURCES / "sensevoice"
PROMPT_LIMIT = 10_000


def prompt_warning(count):
    if count <= PROMPT_LIMIT:
        return ""
    return (
        f"提示词超出 {count - PROMPT_LIMIT:,} 个字符。"
        "请精简内容，或把长稿放进「全文稿」。"
    )


def title_codes(title):
    """Preserve literal alphanumeric names already supplied in an explicit title."""
    chunks = re.findall(
        r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9-]{1,15}(?![A-Za-z0-9-])", title
    )
    return list(
        dict.fromkeys(
            s
            for s in chunks
            if any(c.isdigit() for c in s)
            and any(c.isalpha() for c in s)
            and not re.fullmatch(
                r"(?i)BV[a-z0-9]{10}|[0-9]{3,4}p|[0-9]{1,3}fps|p[0-9]{1,3}|mp[34]|h26[45]|v[0-9]+|[0-9]+[Kk]",
                s,
            )
        )
    )[:12]


@dataclass
class Settings:
    title: str = ""
    tags: str = ""
    category: str = ""
    mode: str = "auto"
    track: int = 1
    terms: tuple = ()
    strong: tuple = ()
    examples: tuple = ()
    store: bool = True
    web: bool = True
    domains: tuple = ()
    audio_reason: bool = False
    text_reason: bool = True
    speech: str = "keep"
    threads: int = 3
    profile: object = field(default=None, repr=False)
    local: Path | None = DEFAULT_LOCAL
    caches: bool = True
    cached_only: bool = False
    game_library: bool = True
    auto_terms: bool = False
    focus_review: bool = False
    production: bool = False
    model_editor: bool | None = None
    semantic: bool = False
    final_audit: bool = False
    neon_audit: bool = True
    frame_reference: bool = False
    frame_mask_bottom: int = 0
    review_reason: bool = False
    selective_review: bool = False
    search_reason: bool | None = False
    efforts: dict = field(default_factory=dict)
    caption_x: int = 50
    caption_y: int = 4
    single_line: bool = False
    double_stops: bool = False
    gap_ms: int = DEFAULT_GAP_MS
    monitor: dict = field(default_factory=dict)
    caption_lengths: dict = field(default_factory=dict)
    extended_search: bool = False
    denoise_model: Path | None = None
    prompt: str = ""
    use_title: bool = False
    sparse_timeline: bool = False
    routes: dict | None = field(default=None, repr=False)
    name_review: bool | None = None
    manuscript: str = field(default="", repr=False)

    def credentials(self):
        return Credentials.local(
            self.routes,
            web=self.web,
            auto=self.auto_terms and (self.web or self.production),
        )

    def scene(self, path):
        if self.manuscript and (
            not self.production or self.focus_review or self.model_editor is False
        ):
            raise ValueError("参考全文稿需要开启正式制作与文字主审。")
        from ..sidecar import position

        position(self.caption_x, self.caption_y)
        checked_gap(self.gap_ms)
        if type(self.frame_mask_bottom) is not int or not 0 <= self.frame_mask_bottom <= 90:
            raise ValueError("画面底部遮挡比例应为 0 到 90 的整数。")
        name = self.title or path.stem
        if (
            self.auto_terms
            and not self.use_title
            and (not self.title or self.title == path.stem)
        ):
            name = self.tags.strip() or "未命名"
        if self.use_title and not self.title:
            name = self.tags.strip() or "未命名"
        story = self.mode == "scripted" or (
            self.mode == "auto"
            and bool(
                re.search(
                    r"角色\s*(?:演示|预告)|(?<![a-z])pv(?![a-z])|剧情短片|动画短片|宣传片|预告片",
                    name + " " + self.category,
                    re.I,
                )
            )
        )
        theme = self.category or ("中文剧情对白" if story else "单人中文口播")
        if (
            self.track < 1
            or self.mode not in ("scripted", "commentary", "auto")
            or self.speech not in ("clean", "keep")
        ):
            raise ValueError("请检查音轨序号、口语模式和视频类型。")
        if not 1 <= self.threads <= 6:
            raise ValueError("并发数需为 1 至 6。")
        if len(self.strong) > 50:
            raise ValueError("强热词最多 50 个。")
        terms = list(dict.fromkeys([*self.strong, *self.terms]))
        if self.title and (
            self.use_title or (self.auto_terms and self.title != path.stem)
        ):
            terms = list(dict.fromkeys([*terms, *title_codes(self.title)]))
        d = qwen.scene(name, self.tags, theme, terms, list(self.examples))
        if self.prompt.strip():
            d["scene"] = clean_text(self.prompt)
        profile = self.profile
        if profile:
            d = profile.scene(d)
        policy = lessons.make_policy(name, self.tags, theme, d["keywords"])
        policy.apply(d)
        if story:
            d["editor_guide"] = (
                "保留前景角色间对话和台词中的专名，不从上下文臆造未念部分。"
            )
        d["scripted"] = story
        if "voice_stamp" not in d:
            d["voice_stamp"] = getattr(profile, "stamp", "")
        clean_text(json.dumps(d, ensure_ascii=False))
        return d


def checksum(f):
    h = hashlib.sha256()
    with open(f, "rb") as src:
        for b in iter(lambda: src.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def wave_command(media, wav, track, *, local_only=False):
    return [
        str(ffmpeg()),
        "-v",
        "error",
        "-nostdin",
        "-n",
        *(["-protocol_whitelist", "file,pipe"] if local_only else []),
        "-i",
        str(media),
        "-map",
        f"0:a:{track - 1}",
        "-vn",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        "-af",
        "aresample=async=1:first_pts=0",
        "-rf64",
        "never",
        str(wav),
    ]


def normal_wave(media, wav, track):
    p = subprocess.run(
        wave_command(media, wav, track),
        env=child_env(),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if p.returncode:
        raise ValueError("无法解码所选音轨。")
    with wave.open(str(wav), "rb") as r:
        if r.getparams()[:3] != (1, 2, SR) or r.getnframes() < 1600:
            raise ValueError("解码结果无有效声音。")
        return r.getnframes()


def atomic_text(path, value, encoding="utf8"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(value, encoding=encoding, newline="\n")
    tmp.replace(path)


class Job:
    def __init__(
        self,
        path: Path,
        out: Path,
        options: Settings,
        credentials: Credentials,
        report=print,
    ):
        self.path = Path(path).resolve(strict=True)
        self.root = Path(out).resolve()
        self.opts = options
        self.model_editor = False
        self.name_review = False
        self.credentials = credentials
        self.report = report
        self.checkpoint = getattr(report, "checkpoint", None)
        self.metadata_path = (
            Path(self.checkpoint.record["source"]) if self.checkpoint else self.path
        )
        self.scene = options.scene(self.metadata_path)
        from . import models

        self.plan = models.resolve(options.routes)
        self.levels = reasoning.resolve(self.plan, options)
        if self.plan != models.preset():
            self.scene["_models"] = models.export(self.plan)
        self.domains = webcheck.domains(options.domains)
        self.cache_hits = 0
        self.prior_calls = None
        self.resumed_calls = 0
        self.alerts = []
        self.repaired = []
        self.partial_timing = []
        self.final = {}
        self.transitions = []
        self.web = {}
        self.prep = {}
        self.probe = {}
        if len(inspect(self.path)) < options.track:
            raise ValueError("该文件没有所选音轨。")
        check_runtime()

    def tell(self, message):
        if self.report:
            self.report(f"[{self.path.stem[:24]}] {self.task_label(message)}")

    def task_label(self, message):
        return message.replace("DeepSeek", self.plan["analysis"].name).replace(
            "千问", self.plan["web"].name
        )

    def advance(self, phase, fraction, message, **details):
        checkpoint = getattr(self, "checkpoint", None)
        if checkpoint:
            checkpoint.advanced(phase)
        self.check_stopped()
        consumer = getattr(self.report, "progress", None)
        if consumer:
            ledger = getattr(self, "ledger", None)
            stats = ledger.totals() if ledger else {}
            if phase in ("prepare", "check"):
                message = self.task_label(message)
            consumer(
                phase,
                fraction,
                message,
                cost=stats.get("current_cny", 0),
                usd=stats.get("current_usd", 0),
                unmetered=stats.get("unmetered", 0),
                **details,
            )

    def check_stopped(self):
        stopped = getattr(self.report, "stopped", None)
        if stopped and stopped():
            raise CancelledError("已停止后续请求，已完成的进度会保留。")

    def configure(self, wav, *, lookup_only=False):
        opt = self.opts
        self.advance("prepare", 0, "正在读取所选音轨")
        self.wav = Path(wav)
        self.samples = normal_wave(self.path, wav, opt.track)
        self.duration = self.samples / SR
        self.spans = [(0, self.samples)]
        if opt.sparse_timeline:
            from .sparse import sound_ranges

            self.spans = sound_ranges(wav, self.check_stopped)
        self.audio_hash = checksum(wav)
        self.advance("prepare", 0.09, "匹配项目资料库")
        if opt.production:
            self.scene["production"] = "studio-1"
            if opt.search_reason is not False:
                self.scene["search_reason"] = opt.search_reason
        # Editorial choices must not invalidate the original audio receipts.
        upfront = {
            k: v
            for k, v in opt.efforts.items()
            if k in ("seed", "omni", "web", "analysis")
        }
        if upfront:
            self.scene["_efforts"] = upfront
        if opt.auto_terms:
            from .research import VERSION as term_revision

            self.scene["term_revision"] = term_revision
        if opt.focus_review:
            self.scene["focus_review"] = True
            self.scene["term_revision"] = "focus-1"
        checkpoint = self.checkpoint
        if checkpoint:
            # Local lookup data may have been refreshed since the crash. Only
            # restore the previous copy for exactly the same input and plan.
            basis = dialogue.signature([
                VERSION, self.audio_hash, self.scene, opt.track, opt.game_library, opt.strong,
                opt.web, self.domains, opt.store, opt.audio_reason, opt.use_title,
                SEED_MODEL, dialogue.QWEN_MODEL, qwen.ASR_MODEL,
            ])
            frozen = checkpoint.vocabulary(basis)
        else:
            frozen = None
        self.vocabulary = frozen if frozen is not None else (
            library.resolve(
                self.scene, online=opt.web and not opt.cached_only, domains=self.domains
            )
            if opt.game_library
            else {"status": "disabled", "terms": []}
        )
        self.character_names = self.vocabulary.pop("names", [])
        if self.character_names:
            self.vocabulary["name_count"] = len(self.character_names)
            self.tell(f"已载入 {len(self.character_names)} 个角色名，供本地辨音核对。")
        if (
            opt.auto_terms
            and opt.title
            and (opt.use_title or opt.title != self.metadata_path.stem)
        ):
            self.scene["search_title"] = opt.title
        self.user_terms = tuple(self.scene["keywords"])
        if opt.game_library:
            self.scene["keywords"] = list(
                dict.fromkeys([*self.scene["keywords"], *self.vocabulary["terms"]])
            )
            self.scene["glossary_revision"] = "2"
            if opt.title and opt.title != self.metadata_path.stem:
                self.scene["search_title"] = opt.title
            if self.vocabulary["terms"]:
                self.tell(
                    f"已加载作品资料库中的 {len(self.vocabulary['terms'])} 个词条。"
                )
        from . import models

        # A local-only clock does not change the requests used for research
        # and dictation. Keep the real plan on the job and in the usage file.
        input_scene = self.scene
        if models.listening_plan(self.plan) != self.plan:
            input_scene = {k: v for k, v in self.scene.items() if k != "_models"}
        cfg = [
            VERSION,
            self.audio_hash,
            input_scene,
            SEED_MODEL,
            dialogue.QWEN_MODEL,
            qwen.ASR_MODEL,
            opt.strong,
            opt.web,
            self.domains,
            opt.store,
            opt.audio_reason,
        ]
        feed = getattr(self.report, "model_feed", None)
        if feed and getattr(feed, "project", None):
            cfg.append([feed.project.uid, dialogue.signature(feed.context)])
        self.identity = dialogue.signature(cfg)
        if opt.efforts:
            self.scene["_efforts"] = dict(opt.efforts)
        self.work = self.root / ("进度-" + self.identity[:16])
        if checkpoint:
            checkpoint.bind(self, basis)
        else:
            self.work.mkdir(parents=True, exist_ok=True)
        # Premiere exports a fresh WAV per click. Only consider another run
        # after deriving the same normalized audio and recognition settings.
        find_prior = getattr(self.report, "prior_receipts", None)
        if opt.caches and not opt.cached_only and find_prior:
            self.prior_calls = find_prior(self.work)
        # Keep old completed comparison runs reproducible, with no charge for changed questions.
        saved_plan = self.work / "复听计划.json"
        self.context_review = not (
            opt.caches
            and saved_plan.is_file()
            and not json.loads(saved_plan.read_text("utf8")).get(
                "context_review", False
            )
        )
        self.ledger = runs.current()
        self.ledger.model_activity = getattr(self.report, "model_activity", None)
        self.ledger.model_feed = getattr(self.report, "model_feed", None)
        self.ledger.model_response = getattr(self.report,"model_response",None)
        if opt.production and not opt.cached_only:
            from .connection import Connection

            def notify(offline):
                if hasattr(self.report, "network"):
                    self.report.network(offline)
                else:
                    self.tell(
                        "网络中断，等待自动重连…"
                        if offline
                        else "网络已恢复，继续当前任务。"
                    )

            self.ledger.connection = Connection(
                self.check_stopped, notify, interactive=hasattr(self.report, "stopped")
            )
        self.ledger.configure(
            self.work,
            reasoning=opt.text_reason,
            web_search=opt.web,
            primary=self.plan["seed"].model,
            audio_model=self.plan["omni"].model,
            asr_model=self.plan["clock"].model,
            voice_reasoning=opt.audio_reason,
            review_reasoning=opt.review_reason if opt.production else opt.audio_reason,
            selective_review=opt.selective_review,
            search_reasoning=opt.search_reason,
            efforts=self.levels,
            frame_reference=opt.frame_reference,
            frame_mask_bottom=opt.frame_mask_bottom if opt.frame_reference else 0,
            text_only=self.plan["text"].model,
            store=opt.store,
            mode="configured" if self.scene.get("_models") else "domestic",
            auto_terms=opt.auto_terms,
            focus_review=opt.focus_review,
            track=opt.track,
        )
        initial = Domestic(
            self.credentials,
            self.work,
            self.scene,
            store=opt.store,
            audio_reason=opt.audio_reason,
            text_reason=opt.text_reason,
        )
        if opt.auto_terms and opt.web:
            from .research import prepared

            if opt.production and opt.model_editor is not False:
                initial.efforts = {**initial.efforts, "analysis": self.levels["analysis"]}

            self.prep, self.web = prepared(self, initial)
            if opt.production and opt.game_library:
                from .term_evidence import catalog

                catalog(self, publish=True)
            if self.prep.get("works"):
                self.scene["work_clues"] = self.prep["works"]
            self.scene["keywords"] = list(
                dict.fromkeys([*self.scene["keywords"], *self.web["terms"]])
            )
        elif opt.web:
            self.advance("prepare", 0.3, "千问正在联网核对专名")
            self.tell("核对作品专名，优先复用已有回执。")
            try:
                self.web = self.call(
                    "glossary",
                    [self.identity, opt.text_reason],
                    lambda: initial.glossary(self.domains),
                )
                self.scene["keywords"] = list(
                    dict.fromkeys([*self.scene["keywords"], *self.web["terms"]])
                )
                self.tell(
                    f"检索 {self.web['requests']} 次，核实候选 {len(self.web['terms'])} 个"
                )
                if self.web["status"] == "rejected":
                    self.alerts.append("检索来源未通过验证，本轮未采纳联网词条。")
            except ReceiptError:
                raise
            except (ServiceError, ValueError):
                route = self.plan["web"]
                source = call_label(stage="glossary", vendor=route.vendor, model=route.model)
                self.alerts.append(f"{NOTICE}{source} 不可用，沿用用户和本地词表。")
                self.web = {"status": "unavailable", "terms": [], "requests": 0}
                self.tell(self.alerts[-1])
        self.advance(
            "prepare",
            1,
            "查词完成" if opt.web else "已载入本地词表",
            terms=self.scene["keywords"],
            searches=self.web.get("requests", 0),
        )
        if lookup_only:
            return
        if opt.production:
            self.scene["review_reason"] = opt.review_reason
            self.scene["keywords"] = list(
                dict.fromkeys(
                    [
                        *self.user_terms,
                        *self.web.get("terms", ()),
                        *self.scene["keywords"],
                    ]
                )
            )
        self.client = Domestic(
            self.credentials,
            self.work,
            self.scene,
            store=opt.store,
            audio_reason=opt.audio_reason,
            text_reason=opt.text_reason,
        )
        self.window_key = self.client.voice_key
        # Receipts from pre-editor projects remain usable completely offline.
        # New GUI and CLI productions use the contextual editor by default.
        self.model_editor = (
            opt.production
            and not opt.focus_review
            and opt.model_editor is not False
            and (
                not opt.cached_only
                or opt.model_editor is True
                or (self.work / "模型主审.json").is_file()
            )
        )
        if opt.manuscript and not self.model_editor:
            raise ValueError("这份历史任务没有主审记录，无法离线添加全文稿。")
        self.name_review = (
            self.model_editor
            and opt.name_review is not False
            and (
                not opt.cached_only
                or opt.name_review is True
                or (self.work / "片内专名复核.json").is_file()
            )
        )
        if self.model_editor:
            self.client.efforts = {**self.client.efforts, "analysis": self.levels["analysis"],
                                   "text": self.levels["text"]}
        self.cuts = self.audio_windows(44 if self.scene["scripted"] else 54, ("seed", "omni"))
        self.small = self.audio_windows(20, ("clock",))
        self.tell(
            f"分类为{self.scene['category']}，{self.duration:.2f} 秒，{len(self.cuts)} 组原声"
        )

    def audio_windows(self, limit, lanes):
        if self.spans == [(0, self.samples)]:
            return list(windows(self.wav, maxsec=limit))
        # Preserve the original clip extent only for completed legacy calls.
        # Never submit an all-zero clip and never close gaps in the sequence.
        if self.prior_calls and all(self.plan[k].vendor != "Local" for k in lanes):
            old = list(windows(self.wav, maxsec=limit))
            occupied = [
                (a, b) for a, b in old if any(a < end and b > start for start, end in self.spans)
            ]
            if all(
                self.has_receipt(f"{lane}-{j}", [self.window_key, a, b])
                for j, (a, b) in enumerate(occupied)
                for lane in lanes
            ):
                return occupied
        return [
            cut for span in self.spans for cut in windows(self.wav, maxsec=limit, span=span)
        ]

    def _receipt(self, label, stamp):
        stage_effort = {
            "judge-seed": "review_seed",
            "judge-omni": "review_omni",
            "judge-text": "text",
            "final-text": "text",
            "layout": "text",
            "final-frame": "review_seed",
        }.get(label)
        if (stage_effort in self.opts.efforts
                or (stage_effort == "text" and self.model_editor)):
            stamp = [stamp, stage_effort, self.levels[stage_effort]]
        digest = dialogue.signature([label, stamp])
        path = self.work / "calls" / (label + "-" + digest[:18] + ".json")
        return digest, path

    def has_receipt(self, label, stamp):
        """Probe the exact request path. Only call() can validate and consume a receipt."""
        path = self._receipt(label, stamp)[1]
        return self.opts.caches and self._cached_path(path).is_file()

    def _cached_path(self, path):
        if getattr(self, "prior_calls", None) is not None and not path.exists():
            other = self.prior_calls / path.name
            if other.is_file() and other.resolve() == other:
                return other
        return path

    def call(self, label, stamp, task):
        self.check_stopped()
        digest, path = self._receipt(label, stamp)
        saved = self._cached_path(path) if self.opts.caches else path
        if self.opts.caches and saved.is_file():
            cause = f"{STEPS.get(label, '任务续跑')}的已保存片段校验失败，拒绝使用。"
            try:
                entry = json.loads(saved.read_text("utf8"))
            except (OSError, ValueError) as exc:
                raise ReceiptError(cause) from exc
            if (
                isinstance(entry, dict) and entry.get("key") == digest
                and "result" in entry
                and entry.get("sha") == dialogue.signature(entry["result"])
            ):
                if saved != path:
                    dialogue.save(path, entry)
                    self.resumed_calls += 1
                self.cache_hits += 1
                feed = getattr(getattr(self, "ledger", None), "model_feed", None)
                if feed is not None:
                    feed.cached(label, entry["result"], self.plan)
                return entry["result"]
            raise ReceiptError(cause)
        if self.opts.cached_only:
            raise ServiceError(f"{label} 缺少回执，离线重放不会联网。")
        stage = label.split("-")[0]
        if label.startswith(("judge-", "prep-", "audit-", "final-")):
            stage = "-".join(label.split("-")[:2])
        checkpoint = getattr(self, "checkpoint", None)
        with runs.stage(stage), runs.receipt(checkpoint, digest):
            value = task()
        dialogue.save(
            path, dict(key=digest, result=value, sha=dialogue.signature(value))
        )
        if checkpoint:
            checkpoint.settled(digest)
        return value

    def listen(self, provider, ready=None):
        if self.plan[provider].vendor == "Local":
            return []
        cuts = self.small if provider == "clock" else self.cuts

        def one(j):
            a, b = cuts[j]

            def run():
                wav = blob_at(self.wav, a, b)
                if provider == "clock":
                    return self.client.clock(wav, self.opts.strong)
                demo = self.opts.profile
                examples = demo.examples[:3] if demo else ()
                recover = (
                    self.work / "calls" / (provider + "-recover-" + str(j) + ".json")
                )
                stamp = dialogue.signature([self.window_key, a, b])
                if not (
                    recover.exists()
                    and json.loads(recover.read_text("utf-8"))["key"] == stamp
                ):
                    try:
                        answer = self.client.listen(
                            provider,
                            wav,
                            examples=examples,
                            speed=(getattr(demo, "rate", None) or 0.87),
                        )
                        if len(answer["text"]) <= (b - a) * 14 / SR + 46:
                            return answer
                    except Truncated:
                        pass
                    dialogue.save(recover, dict(key=stamp))
                self.tell(f"{provider} 第 {j + 1} 段返回异常，切为短段复听。")
                result = []
                pieces = []
                for start in range(a, b, 12 * SR):
                    end = min(b, start + 12 * SR)
                    reply = self.call(
                        provider + "-recover",
                        [stamp, start, end],
                        lambda start=start, end=end: self.client.short(
                            provider, blob_at(self.wav, start, end)
                        ),
                    )
                    if len(reply["text"]) > (end - start) * 14 / SR + 46:
                        raise ServiceError("短句出现异常重复，停止写入。")
                    pieces.append(dict(start=start, end=end, text=reply["text"]))
                    result.append(reply["text"])
                return dict(
                    model=reply["model"],
                    text="".join(result),
                    pieces=pieces,
                    usage={},
                    rescue=True,
                )

            item = self.call(provider + "-" + str(j), [self.window_key, a, b], run)
            transcript_guard.require_transcript(item["text"])
            return {**item, "a": a, "b": b, "index": j}

        found = {}
        # A single parent is shared by all turns from one service for this recording.
        with runs.Pool(max_workers=self.opts.threads) as pool:
            pending = {pool.submit(one, j): j for j in range(len(cuts))}
            for f in as_completed(pending):
                j = pending[f]
                try:
                    found[j] = f.result()
                except ReceiptError:
                    raise
                except (ServiceError, RuntimeError, ValueError) as error:
                    if provider != "clock":
                        for p in pending:
                            p.cancel()
                        raise
                    route = self.plan["clock"]
                    source = call_label(stage="clock", vendor=route.vendor, model=route.model)
                    code = re.search(r"\b(ReadTimeout|Timeout|ChunkedEncodingError|\d{3})$", str(error))
                    cause = f"（{code[1]}）" if code else ""
                    self.alerts.append(
                        f"{NOTICE}{source} 第 {j + 1} 段 ASR 时间线不可用{cause}，继续本地对轴。"
                    )
                    self.tell(self.alerts[-1])
                if ready is not None and j in found:
                    ready(provider, found[j])
                label = self.plan[provider].name + (
                    " ASR" if provider == "clock" else ""
                )
                self.tell(f"{label} {len(found)}/{len(cuts)}")
                self.advance(
                    "hear",
                    len(found) / len(cuts),
                    f"{label} · {len(found)} / {len(cuts)} 段",
                    lane=provider,
                    done=len(found),
                    total=len(cuts),
                )
        return [found[j] for j in sorted(found)]

    def hear_all(self):
        intro = "正在分段听写"
        if self.opts.sparse_timeline:
            retained = sum(b - a for a, b in self.spans) / SR
            if retained < self.duration - 0.5:
                intro = f"跳过静音，保留原时间码 · 听写范围 {retained:.1f} / {self.duration:.1f} 秒"
        self.advance(
            "hear",
            0,
            intro,
            totals=dict(
                seed=len(self.cuts),
                omni=len(self.cuts),
                clock=0 if self.plan["clock"].vendor == "Local" else len(self.small),
            ),
        )
        from . import timeline, work_terms

        with timeline.during_listening(self) as ready, runs.Pool(max_workers=4) as pool:
            references = pool.submit(work_terms.load, self)
            tasks = {
                key: pool.submit(self.listen, key, ready) for key in ("seed", "omni", "clock")
            }
            data = {k: f.result() for k, f in tasks.items()}
            self.references = references.result()
            if self.references:
                self.vocabulary["references"] = self.references
                self.tell(f"已核对 {len(self.references['cards'])} 份作品资料和"
                          f" {len(self.references['aliases'])} 个公开简称。")
        self.transitions = sorted(
            {
                cut
                for lane in ("seed", "omni")
                for r in data[lane]
                for cut in [r["a"], *(p["start"] for p in r.get("pieces", ()))]
                if 0 < cut < self.samples
            }
        )
        dialogue.save(
            self.work / "初听完成.json",
            dict(
                audio=self.audio_hash,
                metadata=self.scene,
                windows=self.cuts,
                heard={
                    k: [dialogue.signature([r["a"], r["b"], r["text"]]) for r in z]
                    for k, z in data.items()
                },
            ),
        )
        return data
