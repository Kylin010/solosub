"""Local domestic beta launcher. No imports or calls into external AI agents."""

from __future__ import annotations

import argparse
from concurrent.futures import CancelledError
import hashlib
import importlib.util
import os
import re
import sys
from dataclasses import replace
from pathlib import Path

from .. import speaker
from ..align import check_runtime
from ..distribution import OUTPUT
from ..interchange import DEFAULT_GAP_MS, MAX_GAP_MS
from .intake import DEFAULT_LOCAL, Settings
from .keys import get
from . import models
from .pipeline import run
from .providers import ServiceError

DEST = OUTPUT


def split_terms(value):
    return tuple(
        dict.fromkeys(
            x.strip() for x in re.split(r"[，,、;；\n]", value or "") if x.strip()
        )
    )


def suggested_output(path, base=DEST, *, track=1):
    p = Path(path).resolve()
    # Same filename in two recording folders must never overwrite another video.
    tag = hashlib.sha256(str(p).casefold().encode("utf8")).hexdigest()[:9]
    folder = Path(base).resolve() / (p.stem[:45] + "-" + tag)
    return folder if track == 1 else folder / f"音轨-{track:02d}"


def installed_local(path=DEFAULT_LOCAL):
    return bool(
        path
        and (path / "model.int8.onnx").is_file()
        and (path / "tokens.txt").is_file()
        and importlib.util.find_spec("sherpa_onnx")
    )


def health(local, routes=None, *, web=True, auto=True):
    flags = {}
    roles = models.roles_in_use(models.resolve(routes), web, auto)
    if any(r.vendor == "Neon" for r in roles.values()):
        flags["Neon CLI"] = bool(models.agy_path())
    for name in dict.fromkeys(r.secret for r in roles.values() if r.secret):
        try:
            flags[name] = bool(get(name))
        except (ValueError, OSError):
            flags[name] = False
    try:
        check_runtime()
    except (ValueError, OSError, RuntimeError):
        flags["本地时间轴"] = False
    else:
        flags["本地时间轴"] = True
    if local:
        flags["SenseVoice"] = installed_local(local)
    return flags


def error_message(error):
    from .connection import NetworkPause

    if isinstance(error, NetworkPause):
        return str(error) + " 已保存进度，可用相同设置继续。"
    if isinstance(error, CancelledError):
        return "已停止后续任务，保留已完成的进度。"
    if isinstance(error, ServiceError):
        return str(error)[:210]
    if isinstance(error, (ValueError, RuntimeError)) and re.search(
        "[一-龥]", str(error)
    ):
        safe = re.sub(
            r"(?i)(?:sk-|Bearer\s*)[\w.-]{8,}|[A-Za-z0-9_\-]{22,}", "[隐藏]", str(error)
        )
        return safe[:180]
    if isinstance(error, FileNotFoundError):
        return "找不到输入文件，检查本地路径。"
    if isinstance(error, PermissionError):
        return "文件可能被占用，检查写入权限。"
    return "处理未完成（" + type(error).__name__ + "），已保存完成的进度。"


def batch(media, options, root=DEST, *, report=print, executor=None):
    executor = executor or run
    files = list(dict.fromkeys(Path(p).resolve() for p in media))
    results = []
    for i, path in enumerate(files, 1):
        dest = suggested_output(path, root, track=options.track)
        report(f"任务 {i}/{len(files)}　{path.name}")
        try:
            stat = executor(path, dest, replace(options), report=report)
            results.append(dict(input=path, output=dest, stats=stat))
        except Exception as e:
            msg = error_message(e)
            report(msg)
            results.append(dict(input=path, output=dest, error=msg))
    return results


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="solosub --domestic",
        description="solosub 国产联合 · 本地内测。豆包与千问听写，DeepSeek 只看文字。",
    )
    p.add_argument("files", nargs="*", type=Path)
    p.add_argument(
        "--manuscript",
        type=Path,
        metavar="稿件.txt",
        help="导入当前素材的参考全文稿（TXT、MD、DOCX）。只向文字主审提供匹配片段。",
    )
    p.add_argument(
        "--interactive", action="store_true", help="打开本地内测窗口，确认后再发起请求"
    )
    p.add_argument(
        "--check", action="store_true", help="离线检查环境与密钥配置，不发起网络请求"
    )
    p.add_argument("--track", type=int, default=1)
    p.add_argument(
        "--caption-x", type=int, default=50, help="字幕横向位置 0–100，默认居中"
    )
    p.add_argument("--caption-y", type=int, default=4, help="字幕纵向位置 0–100，默认上方")
    p.add_argument("--single-chars", type=int, default=14, metavar="10..22", help="单行建议字数")
    p.add_argument("--double-chars", type=int, default=18, metavar="12..22", help="双行每行建议字数")
    p.add_argument("--track-a-chars", type=int, default=16, metavar="10..22", help="复听页双轨 A 每行字数（默认双行）")
    p.add_argument("--track-b-chars", type=int, default=18, metavar="10..24", help="复听页双轨 B 字数")
    p.add_argument(
        "--gap-ms", type=int, default=DEFAULT_GAP_MS, metavar=f"0..{MAX_GAP_MS}",
        help=f"字幕延长上限（毫秒），默认 {DEFAULT_GAP_MS}。0 保留原间隙，不提前下一条",
    )
    p.add_argument(
        "--double-stops",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="仅双行排版显示句间句号，默认用全角空格，行尾省略",
    )
    p.add_argument(
        "--single-line",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="单行排版，短语可适度加长，长句按原声分屏，不增加模型调用",
    )
    p.add_argument(
        "--production",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="正式制作，启用局部证据复核。旧实验流程用 --no-production",
    )
    p.add_argument(
        "--model-editor",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="由文字模型综合听稿、复听及资料直接定稿。--no-model-editor 仅用于旧版对照。",
    )
    p.add_argument(
        "--name-review",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="文字主审后，逐处对比本片专名与原声。新任务默认开启，无额外 API 请求。",
    )
    p.add_argument(
        "--semantic",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="额外使用文字裁决模型整理标点和断句，日常档关闭",
    )
    p.add_argument(
        "--final-audit",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="合并后额外通读全文，核对疑难词和漏句，日常档关闭",
    )
    p.add_argument(
        "--neon-audit",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="仅在已选 Neon 的方案中，使用 agy CLI 担任终审",
    )
    p.add_argument(
        "--frame-reference",
        "--screenshot-review",
        action="store_true",
        help="仅在正式终审时从导入视频取少量画面与对应原声，交给所选多模态听写服务。默认关闭",
    )
    p.add_argument(
        "--frame-mask-bottom", type=int, default=0,
        help="仅遮挡送审画面底部的指定百分比，避免原片硬字幕泄露答案。0 到 90，默认不遮挡。",
    )
    p.add_argument(
        "--review-reasoning",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="复听时启用语音推理，与初听独立，日常档关闭",
    )
    p.add_argument(
        "--selective-review",
        action="store_true",
        help="保留双路复听，仅让对照模型对高风险分歧深度推理",
    )
    p.add_argument(
        "--effort",
        action="append",
        default=[],
        metavar="STAGE=LEVEL",
        help="指定单项推理档，可重复。阶段 seed、omni、review_seed、review_omni、web、analysis、text",
    )
    p.add_argument(
        "--search-reasoning",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="联网检索推理。日常档默认关闭检索推理，保持联网",
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--plan",
        choices=("domestic", "premium", "saved"),
        help="国产、Astra + Neon 或工作台已保存方案",
    )
    group.add_argument(
        "--model-config", type=Path, help="指定仅含服务、模型 ID 与地址的 JSON 方案"
    )
    p.add_argument("--title", default="")
    p.add_argument("--tags", default="")
    p.add_argument("--category", default="")
    p.add_argument(
        "--mode",
        choices=("auto", "commentary", "scripted"),
        default="auto",
        help="自动识别、单人讲解、剧情对白",
    )
    p.add_argument("--keywords", default="")
    p.add_argument("--prompt", default="", help="可选的自然语言提示，只作转写背景")
    p.add_argument("--hotwords", default="")
    p.add_argument("--examples", default="")
    p.add_argument("--speaker-profile", type=Path)
    p.add_argument("--text-examples-only", action="store_true")
    p.add_argument("--web-search", "--web", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--search-domain", action="append", default=[])
    p.add_argument(
        "--extended-search",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="增强检索，按片段所在的作品查证人名、曲目、术语。需启用联网核词，可能额外计费。",
    )
    p.add_argument(
        "--focus-review",
        action="store_true",
        help="实验模式，原速初听、整片关联和少量降噪慢听。",
    )
    p.add_argument(
        "--denoise-model", type=Path, help="实验复听可选的本地 DPDFNet ONNX 模型路径"
    )
    p.add_argument(
        "--auto-terms",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="只用填写的题材、名称与自定义标题，忽略文件名。联网时自动备词和通读核词。",
    )
    p.add_argument(
        "--reasoning",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="日常档只在文字主审使用低推理。可通过 --effort text=high 单独提高。",
    )
    p.add_argument(
        "--audio-reasoning",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="原声模型深度推理，耗时、用量更高",
    )
    p.add_argument("--no-store", action="store_true", help="关闭云端会话引用")
    p.add_argument("--no-library", action="store_true")
    p.add_argument(
        "--cached-only", action="store_true", help="只使用已有回执，缺失时不联网"
    )
    p.add_argument("--disfluencies", choices=("keep", "clean"), default="keep")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument(
        "--out", type=Path, default=DEST, help="输出根目录，每条视频独立子目录"
    )
    v = p.add_mutually_exclusive_group()
    v.add_argument(
        "--sense-model",
        type=Path,
        help="可选的本地 SenseVoice 目录，含 model.int8.onnx 与 tokens.txt",
    )
    v.add_argument("--no-sense", action="store_true")
    args = p.parse_args(argv)
    if os.getenv("SOLOSUB_CALLER"):
        caller = Path(os.environ["SOLOSUB_CALLER"])
        args.files = [caller / p for p in args.files]
        args.out = caller / args.out
        if args.model_config:
            args.model_config = caller / args.model_config
        if args.sense_model:
            args.sense_model = caller / args.sense_model
        if args.speaker_profile:
            args.speaker_profile = caller / args.speaker_profile
        if args.denoise_model:
            args.denoise_model = caller / args.denoise_model
    local = (
        None
        if args.no_sense
        else args.sense_model or (DEFAULT_LOCAL if installed_local() else None)
    )
    if args.model_config:
        routes = models.load(args.model_config)
    elif args.plan == "saved" or (
        args.plan is None and (args.interactive or (not args.files and not args.check))
    ):
        routes = models.load()
    else:
        routes = models.preset(args.plan or "domestic")
    if args.check:
        report = health(
            local, routes, web=args.web_search, auto=args.auto_terms is not False
        )
        for key, ok in report.items():
            print(key, "已就绪" if ok else "缺失")
        if local is None:
            print("未启用可选的本地 SenseVoice 辅助识别。")
        return 0 if all(report.values()) else 2
    if len(args.files) > 1 and args.title:
        p.error("同时选择多个文件时请使用文件名，或在窗口中逐条填写标题。")
    manuscript = ""
    if args.manuscript:
        if len(args.files) != 1:
            p.error("--manuscript 需要指定一条对应素材。批量任务请在工作台逐条设置。")
        if args.focus_review or args.production is False or args.model_editor is False:
            p.error("全文稿需要正式制作与文字主审。")
        from .manuscript import read_document

        try:
            manuscript = read_document(args.manuscript)
        except (OSError, ValueError) as exc:
            p.error(f"无法读取全文稿：{exc}")
    if args.text_examples_only and not args.speaker_profile:
        p.error("--text-examples-only 需要 --speaker-profile")
    if not (0 <= args.caption_x <= 100 and 0 <= args.caption_y <= 100):
        p.error("字幕位置需要 0 到 100 之间的整数")
    if args.production and args.focus_review:
        p.error("--focus-review 是单独的实验流程，不能与 --production 一起使用")
    from ..typeset import profile as caption_profile
    lengths = {
        "solo": [1 if args.single_line else 2, args.single_chars, args.double_chars],
        "a": [2, 14, args.track_a_chars],
        "b": [1, args.track_b_chars, 18],
    }
    if not 0 <= args.gap_ms <= MAX_GAP_MS:
        p.error(f"字幕延长上限应为 0 到 {MAX_GAP_MS} 毫秒的整数。")
    if caption_profile(lengths) != lengths:
        p.error("字幕字数超出范围，请查看 --help 中各项允许的字数。")
    if not 0 <= args.frame_mask_bottom <= 90 or (args.frame_mask_bottom and not args.frame_reference):
        p.error("--frame-mask-bottom 需要开启 --frame-reference，取值 0 到 90。")
    if args.frame_reference and (
        args.focus_review or args.production is False or args.final_audit is False
    ):
        p.error("参考画面需要开启正式制作与全文终审。")
    profile = (
        speaker.load(args.speaker_profile, text_only=args.text_examples_only)
        if args.speaker_profile
        else None
    )
    from . import reasoning

    settings = Settings(
        title=args.title,
        tags=args.tags,
        category=args.category,
        mode=args.mode,
        track=args.track,
        terms=split_terms(args.keywords),
        strong=split_terms(args.hotwords),
        examples=tuple(x.strip() for x in args.examples.split("/") if x.strip()),
        store=not args.no_store,
        web=args.web_search,
        domains=tuple(args.search_domain),
        audio_reason=args.audio_reasoning,
        text_reason=args.reasoning,
        threads=args.workers,
        speech=args.disfluencies,
        profile=profile,
        local=local,
        cached_only=args.cached_only,
        game_library=not args.no_library,
        focus_review=args.focus_review,
        production=not args.focus_review
        if args.production is None
        else args.production,
        caption_x=args.caption_x,
        caption_y=args.caption_y,
        single_line=args.single_line,
        double_stops=args.double_stops,
        gap_ms=args.gap_ms,
        caption_lengths=lengths,
        extended_search=args.extended_search,
        model_editor=args.model_editor,
        name_review=args.name_review,
        semantic=args.semantic,
        final_audit=bool(args.final_audit or args.frame_reference),
        neon_audit=args.neon_audit,
        frame_reference=args.frame_reference,
        frame_mask_bottom=args.frame_mask_bottom,
        review_reason=args.selective_review
        if args.review_reasoning is None
        else args.review_reasoning,
        selective_review=args.selective_review,
        efforts=reasoning.parse(args.effort),
        search_reason=args.search_reasoning,
        denoise_model=args.denoise_model,
        auto_terms=args.auto_terms
        if args.auto_terms is not None
        else bool(
            args.production is not False
            or args.interactive
            or not args.files
            or args.focus_review
        ),
        prompt=args.prompt,
        manuscript=manuscript,
        use_title=bool(args.title),
        routes=routes,
    )
    reasoning.resolve(routes, settings)
    if args.interactive or not args.files:
        from .studio import show

        show(args.files, settings, args.out)
        return 0
    if local is not None and not installed_local(local):
        p.error("本地模型缺失。请指定有效目录或使用 --no-sense。")
    if not args.cached_only:
        settings.credentials()
    print(
        "听写服务  "
        + "、".join(
            dict.fromkeys(
                r.name
                for k, r in routes.items()
                if k in ("seed", "omni", "clock") and r.vendor != "Local"
            )
        )
        if not args.cached_only
        else "离线重放，不新增云端调用。",
        flush=True,
    )
    result = batch(args.files, settings, args.out)
    return 1 if any("error" in k for k in result) else 0


def entrypoint(argv):
    try:
        return main(argv)
    except Exception as exc:
        print(error_message(exc), file=sys.stderr)
        return 1
