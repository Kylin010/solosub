"""CLI and resumable Chinese transcription workflow."""

import argparse
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime
from pathlib import Path

import av
import numpy as np

from . import (
    dialogue,
    disfluencies,
    endings,
    feedback,
    intonation,
    lessons,
    onsets,
    overlap,
    qwen,
    reading,
    ready,
    runs,
    semantic_layout,
    sidecar,
    speaker,
    text_review,
    timing_context,
    transcript_guard,
    voicebank,
    webcheck,
)
from .align import align_one, check_runtime, child_env, ffmpeg
from .api import ASTRA_EFFORT, ASTRA_OUTPUT_LIMIT, MODEL, asr, deepseek_key, estimate, identify, review_audio
from .captions import (
    Lev,
    compose,
    display_years,
    dump,
    letters,
    parse_srt,
    projection,
    validate,
    width,
)

ROOT = Path(__file__).resolve().parent.parent


def inspect(path):
    with av.open(str(path)) as f:
        return [
            (s.index, s.codec.name, s.channels, s.rate, s.metadata.get("title", ""))
            for s in f.streams.audio
        ]


def windows(wav, maxsec=52, *, span=None):
    with wave.open(str(wav), "rb") as f:
        sr = f.getframerate()
        assert sr == 16000 and f.getnchannels() == 1 and f.getsampwidth() == 2
        lo, total = span if span is not None else (0, f.getnframes())
        if span is not None and not 0 <= lo < total <= f.getnframes():
            raise ValueError("选取的音频范围超出音轨。")
        while lo < total:
            if total - lo < sr * (maxsec + 10):
                hi = total
            else:
                mid = lo + sr * (maxsec - 7)
                f.setpos(mid)
                x = np.frombuffer(f.readframes(sr * 12), "<i2").astype("float32")
                e = (x.reshape(-1, 160) ** 2).mean(axis=1)
                v = np.convolve(e, np.hanning(21), "valid")
                hi = mid + (int(np.argmin(v)) + 10) * 160
            yield (lo, hi)
            lo = hi


def blob_at(wav, a, b):
    mem = io.BytesIO()
    with wave.open(str(wav), "rb") as src:
        src.setpos(a)
        with wave.open(mem, "wb") as dst:
            dst.setparams(src.getparams())
            dst.writeframes(src.readframes(b - a))
    return mem.getvalue()


def write(f, obj):
    tmp = f.with_suffix(".new")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf8")
    tmp.replace(f)


def get(f):
    return json.loads(f.read_text("utf-8-sig"))


def review_cuts(wav, directory, scene, rows, seq, cuts, workers, qkey):
    """Keep the main audio, ASR cache and export untouched if a secondary call fails."""
    root = directory / "跨段复听"
    root.mkdir(exist_ok=True, parents=True)
    model = dialogue.QWEN_MODEL if qkey else MODEL
    total = cuts[-1][1]
    protected = scene.get("keywords", [])

    def check(cut):
        a, b = overlap.interval(cut, total)
        clip = blob_at(wav, a, b)
        signature = ready.signed(
            [
                overlap.VERSION,
                model,
                scene,
                hashlib.sha256(clip).hexdigest(),
                dialogue.enabled(),
            ]
        )
        try:
            data = ready.reuse(
                root / f"{cut}.json",
                signature,
                lambda: overlap.listen(clip, scene, qkey),
            )
        except (ValueError, RuntimeError, subprocess.SubprocessError, OSError):
            return cut, {}, None
        return (
            cut,
            overlap.differences(seq, cut / 16000, data["text"], protected),
            data.get("usage", {}),
        )

    records = []
    usage = []
    failures = 0
    with runs.Pool(max_workers=workers) as pool:
        for cut, suggestions, info in pool.map(check, [start for start, _ in cuts[1:]]):
            if info is None:
                failures += 1
                continue
            usage.append(info)
            for i in overlap.mark(rows, suggestions):
                records.append(
                    {
                        "cut": cut / 16000,
                        "cue": i + 1,
                        "start": seq[i][0],
                        "end": seq[i][1],
                        "original": seq[i][2],
                        "suggestion": suggestions[i],
                    }
                )
    payload = {
        "model": model,
        "cuts": len(cuts) - 1,
        "failed": failures,
        "suggestions": records,
    }
    return payload, usage


def alignment_slots():
    if os.name != "nt" or (os.cpu_count() or 1) < 18:
        return 1
    import ctypes as c
    import struct

    stats = c.create_string_buffer(64)
    struct.pack_into("I", stats, 0, 64)
    if not c.windll.kernel32.GlobalMemoryStatusEx(stats):
        return 1
    free = struct.unpack_from("Q", stats, 16)[0]
    commit = struct.unpack_from("Q", stats, 32)[0]
    return 2 if min(free, commit) > 14 * 1024**3 else 1


def pack_review(wav, path, d, rows, seconds, key):
    from .player.build import render

    mp = path.with_suffix(".mp3")
    page = path.with_suffix(".html")
    if not mp.is_file():
        tmp = wav.with_suffix(".mp3")
        subprocess.run(
            [
                str(ffmpeg()),
                "-nostdin",
                "-loglevel",
                "error",
                "-i",
                str(wav),
                "-ar",
                "24000",
                "-ac",
                "1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                str(tmp),
            ],
            check=True,
            env=child_env(),
        )
        tmp.replace(mp)
    data = dict(
        id="my" + key,
        name=d["title"][:28],
        title=d["title"],
        category=d["category"],
        audio=mp.name,
        file=path.name,
        duration=seconds,
        cues=rows,
    )
    design = render(dict(videos=[data]))
    if not page.exists() or page.read_text("utf8") == design:
        page.write_text(design, "utf8")
    else:
        page = page.with_name(
            page.stem + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".html"
        )
        page.write_text(design, "utf8")
    return page


@runs.measured
def run(
    path,
    out,
    title,
    tags,
    topic,
    hints,
    examples,
    track,
    ds=False,
    workers=3,
    review_page=True,
    polish=False,
    suggest=False,
    speech="keep",
    use_qwen=False,
    speech_regions=None,
    speaker_profile=None,
    check_edges=False,
    library=None,
    text_only=False,
    hotwords=(),
    source_id=None,
    comma_restarts=False,
    learned_checks=None,
    use_lessons=True,
    web_search=False,
    reasoning=None,
    search_domains=(),
    smart_layout=False,
    tone_review=False,
    listen_first=False,
    save_word_times=False,
):
    if speech not in ("keep", "clean"):
        raise ValueError("请选择保留改口或清理卡顿。")
    if suggest:
        polish = True
    if polish:
        ds = True
    if use_qwen and polish:
        raise ValueError(
            "千问模式请用 --qwen 或 --qwen --dual。--polish 与 --suggest 使用 GPT。"
        )
    if speaker_profile and library:
        raise ValueError("请选择固定发音档案或检索标注库其中一种。")
    if hotwords and (not use_qwen or len(hotwords) > 50):
        raise ValueError("即时热词用于 --qwen 模式，每次最多 50 个。")
    check_runtime()
    qkey = os.getenv("QWEN_API_KEY") if use_qwen else None
    if use_qwen and not qkey:
        raise RuntimeError("千问模式需要 QWEN_API_KEY。")
    if not use_qwen and not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("本机环境变量 OPENAI_API_KEY 未就绪")
    # 'ds' is retained for compatibility with existing Python callers of run().
    # It selects a second draft, never an audio endpoint at DeepSeek.
    domestic_pair = bool(ds and use_qwen)
    domestic_dual = domestic_pair and not listen_first
    reasoning = (not use_qwen or domestic_pair) if reasoning is None else bool(reasoning)
    allowed = webcheck.domains(search_domains)
    if allowed and not web_search:
        raise ValueError("指定检索域名时请同时启用 --web-search。")
    astra_effort = ASTRA_EFFORT if reasoning else "low"
    omni_effort = "xhigh" if reasoning else "none"
    if not use_qwen and not reasoning:
        print("Astra 不接受 none，本次使用最低推理档 low。", flush=True)
    dk = deepseek_key() if domestic_dual or smart_layout else None
    if smart_layout and not dk:
        raise RuntimeError("语义断句使用 DeepSeek Flash，需要配置 DEEPSEEK_API_KEY。")
    if domestic_dual and not dk:
        raise RuntimeError("国内双稿的文字校对需要 DEEPSEEK_API_KEY。仅用千问可选 --qwen。")
    streams = inspect(path)
    if track < 1 or track > len(streams):
        raise ValueError("选定的音轨不存在")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    policy = None
    if use_lessons:
        declared = list(hints or ()) + list(hotwords)
        if speaker_profile:
            declared.extend(speaker_profile.terms)
        if library:
            declared.extend(library.profile.terms)
        policy = lessons.make_policy(title, tags, topic, declared, learned_checks)
    tag = json.dumps(
        [
            path.stat().st_size,
            path.stat().st_mtime_ns,
            title,
            tags,
            topic,
            hints,
            examples,
            track,
            bool(ds),
            "audio-routing-v2",
            *(["independent-audio-v1", .87] if listen_first else []),
            *([qwen.ASR_MODEL] if domestic_pair and listen_first else []),
            *([text_review.MODEL, text_review.REVISION, qwen.ASR_MODEL] if domestic_dual else []),
            *(["second-gpt-transcribe-087"] if ds and not use_qwen else []),
            dialogue.QWEN_MODEL if use_qwen else MODEL,
            *([omni_effort] if use_qwen else [astra_effort, ASTRA_OUTPUT_LIMIT]),
            *([policy.stamp] if policy else []),
            "sv3",
            *([library.stamp, text_only, source_id or path.stem] if library else []),
            *([feedback.instructions(learned_checks)] if learned_checks else []),
            *([qwen.ASR_MODEL, list(hotwords)] if hotwords else []),
            *(
                [
                    speaker_profile.stamp,
                    "personal-2" if not (ds or use_qwen) else "multi-1",
                ]
                if speaker_profile
                else []
            ),
        ],
        ensure_ascii=False,
    )
    source_key = hashlib.sha256(tag.encode()).hexdigest()[:12]
    key = source_key + ("-精校建议" if suggest else "-精校" if polish else "")
    if web_search:
        key += "-联网-" + dialogue.signature([webcheck.VERSION,allowed])[:6]
    if use_qwen:
        key += "-千问双稿" if ds else "-千问"
    if listen_first:
        key += "-独立听写"
    if speech == "clean":
        key += "-清理卡顿"
    if check_edges:
        key += "-跨段复听"
    if comma_restarts:
        key += "-停顿标点"
    if smart_layout:
        key += "-语义断句"
    if tone_review:
        key += "-语气复听"
    common = out / ("进度-" + source_key)
    work = common / ready.VERSION if polish else common
    work.mkdir(exist_ok=True, parents=True)
    ledger = runs.current()
    ledger.configure(
        work, reasoning=reasoning, web_search=web_search,
        primary=dialogue.QWEN_MODEL if use_qwen else MODEL,
        speech_effort=omni_effort if use_qwen else astra_effort,
        final_search_effort=(("low" if reasoning else "none") if use_qwen else astra_effort) if web_search else None,
        text_review_effort=("high" if reasoning else "none") if domestic_dual else None,
        smart_layout=bool(smart_layout),
        listen_first=bool(listen_first),
        tone_review=bool(tone_review),
        layout_model=text_review.MODEL if smart_layout else None,
        search_domain_count=len(allowed), dual=bool(ds), polish=polish, check_edges=check_edges,
    )
    cfg = common / "场景.json"
    start = time.monotonic()
    if not cfg.exists():
        describe = qwen.scene if use_qwen else identify
        write(cfg, describe(title, tags, topic, hints, examples))
    d = get(cfg)
    if policy:
        policy.apply(d)
    elif learned_checks:
        d["scene"]="\n".join(filter(None,[d.get("scene",""),"以往标注发现的常见问题。"+feedback.instructions(learned_checks)]))
    if use_qwen:
        d["omni_effort"] = omni_effort
    if listen_first:
        d["listen_first"] = True
        print("已启用独立听写，初次听原声时隐藏目标段候选稿，后续复核另计。", flush=True)
    if library:
        d = library.profile.scene(d)
        print(
            "使用本机标注库",
            library.profile.name,
            "共",
            len(library.samples),
            "条，每段最多取两条",
            flush=True,
        )
    if hotwords:
        d["keywords"] = list(dict.fromkeys([*hotwords, *d["keywords"]]))
    if speaker_profile:
        d = speaker_profile.scene(d)
        count = sum(wav is not None for _, wav in speaker_profile.examples)
        print(
            "主讲人",
            speaker_profile.name,
            "· 随目标音频提供",
            count,
            "条语音示例",
            flush=True,
        )
    print(
        "场景",
        d["category"],
        "·",
        len(d["keywords"]),
        "个候选词，音轨",
        track,
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="voice-", dir=work) as td:
        wav = Path(td) / "input.wav"
        args = [
            str(ffmpeg()),
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(path),
            "-map",
            "0:a:" + str(track - 1),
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
        process = subprocess.run(args, capture_output=True, env=child_env())
        if process.returncode:
            raise ValueError("无法解出该音轨")
        cuts = (
            list(windows(wav, maxsec=25))
            if (speaker_profile or library or hotwords)
            else list(windows(wav))
        )
        assert cuts

        def step(row):
            i, (a, b) = row
            f = common / f"{i:04}.json"
            blob = blob_at(wav, a, b)
            sha = hashlib.sha256(blob).hexdigest()
            if f.is_file():
                saved = get(f)
                if saved["sha"] == sha:
                    if polish and library:
                        chosen = library.restore(
                            saved["examples_used"], text_only=text_only
                        )
                        return ready.enhanced(work, blob, chosen.scene(d), saved)
                    return ready.enhanced(work, blob, d, saved) if polish else saved
            st = time.monotonic()
            local_scene = d
            evidence = []
            unavailable = False
            with runs.Pool(max_workers=3) as pair:
                first = None
                if not use_qwen:
                    first = pair.submit(asr, blob)
                elif not library:
                    first = pair.submit(qwen.listen, qkey, blob, d)
                secondary = (
                    pair.submit(lambda: asr(speaker.slowed(blob, 0.87)))
                    if ds and not use_qwen else None
                )
                accent = (
                    pair.submit(qwen.hot_draft, qkey, blob, hotwords, terms=d["keywords"])
                    if hotwords or domestic_pair
                    else None
                )
                candidates = [secondary.result()] if secondary else []
                if accent:
                    try:
                        candidates.append(accent.result())
                    except (RuntimeError, ValueError):
                        unavailable = True
                        print(
                            f"第 {i + 1} 段热词初稿不可用，保留其他听写结果。",
                            flush=True,
                        )
                main = first.result() if first else None
                if library:
                    queries = [v["text"] for v in candidates]
                    if main:
                        queries.append(main["text"])
                    chosen, evidence = library.select(
                        blob,
                        queries,
                        exclude=[path.stem, path.name, source_id or path.stem],
                        text_only=text_only,
                    )
                    local_scene = chosen.scene(d)
                if main is None:
                    main = qwen.listen(qkey, blob, local_scene)
                sources = [main, *candidates]
            if listen_first and use_qwen:
                # Omni's call already included the original and its slower copy.
                # Preserve its bill in sources; comparisons never count twice.
                reply = dict(main, usage={}, reused_initial=True)
            elif domestic_dual:
                reply = text_review.review(dk, local_scene, sources)
            elif use_qwen:
                reply = qwen.review(qkey, blob, local_scene, sources)
            else:
                reply = review_audio(blob, local_scene, [] if listen_first else sources)
            data = dict(
                i=i,
                a=a,
                b=b,
                sha=sha,
                elapsed=round(time.monotonic() - st, 3),
                sources=sources,
                final=reply,
                examples_used=evidence,
                hotword_unavailable=unavailable,
            )
            if use_qwen and (len(sources) > 1 or domestic_dual):
                data["initial"] = sources[0]
            write(f, data)
            return ready.enhanced(work, blob, local_scene, data) if polish else data

        print("共", len(cuts), "段，处理中", flush=True)
        seq = []
        starts, ends = [], []
        timing = 0
        full = []
        rows = []
        token_totals = {"input": 0, "cached": 0, "output": 0}
        background_sections = 0
        extra_tokens = 0
        missed_hotwords = 0
        omissions = []
        intro_events = []
        independent_words = []
        usd = estimate(d["usage"])
        yuan = 0

        slots = alignment_slots()
        print("本机时间轴并发数", slots, flush=True)
        if polish:
            print(
                "已启用成片精校。独立复听、校正句意，再按实际时间轴核验。", flush=True
            )

        def align_after(job):
            r = job.result()
            if polish:
                recovered = disfluencies.restore(
                    r["final"]["text"],
                    r["initial"]["text"],
                    r["second"]["text"],
                    [src["text"] for src in r["sources"]],
                )
                if recovered != r["final"]["text"]:
                    r["final"] = {
                        **r["final"],
                        "model_text": r["final"]["text"],
                        "text": recovered,
                    }
            if policy:
                # Raw provider records are already saved. A copied primary
                # result cannot serve as its own independent confirmation.
                raw = r["final"]["text"]
                support = [
                    src["text"] for n, src in enumerate(r["sources"])
                    if not (n == 0 and r["final"].get("reused_initial") and src["text"] == raw)
                ]
                guard = transcript_guard.inspect_intro(raw, support)
                if guard.status != "unchanged":
                    r["intro_event"] = dict(piece=r["i"], status=guard.status,
                                            removed_chars=guard.removed_chars)
                if guard.status == "isolated":
                    r["final"] = {**r["final"], "text":guard.text, "before_intro_guard":raw}
                    r["sources"] = [
                        {**src, "text":guard.text} if src["text"] == raw else src
                        for src in r["sources"]
                    ]
            marked = disfluencies.mark_restarts(
                r["final"]["text"], commas=comma_restarts
            )
            if marked != r["final"]["text"]:
                r["final"].setdefault("model_text", r["final"]["text"])
                r["final"]["text"] = marked
            if not letters(r["final"]["text"]):
                return r, 0
            home = work / "timing" / str(r["i"])
            target = r["final"]["text"]
            drafts = [source["text"] for source in r["sources"]]
            drafts.extend(
                r[name]["text"] for name in ("initial", "second") if name in r
            )
            timing_text = timing_context.prepare(target, drafts)
            clip = blob_at(wav, r["a"], r["b"])
            elapsed = align_one(home, clip, timing_text.text)
            if elapsed < 0 and timing_text.visible is not None:
                timing_text = timing_context.TimingText(target)
                elapsed = align_one(home, clip, target)
            if elapsed < 0:
                raise ValueError("对齐失败。进度已保存，检查 " + str(home))
            duration = (r["b"] - r["a"]) / 16000
            words = get(home / "block.aligned.timeline.json")["words"]
            x, e, _ = timing_text.extract(target, words, duration)
            r["timing_context"] = timing_text.visible is not None
            r["letter_times"] = x, e
            if polish:
                r["lines"] = compose(r["final"]["text"], x, e, duration, d["keywords"])
                r["audit"] = ready.check_lines(
                    work, r["i"], blob_at(wav, r["a"], r["b"]), r["lines"], duration, d
                )
                if suggest:
                    r["suggestions"] = ready.suggestions(
                        work,
                        r["i"],
                        blob_at(wav, r["a"], r["b"]),
                        d,
                        r["lines"],
                        r["audit"],
                    )
            return r, elapsed

        with (
            runs.Pool(max_workers=workers) as pool,
            runs.Pool(max_workers=slots) as aligners,
        ):
            jobs = [pool.submit(step, part) for part in enumerate(cuts)]
            for i, (r, elapsed) in enumerate(aligners.map(align_after, jobs)):
                dialogue.index(work, d, r)
                if r.get("intro_event"):
                    intro_events.append(r["intro_event"])
                background_sections += int(r.get("timing_context", False))
                text = r["final"]["text"]
                a, b = r["a"], r["b"]
                full.append(text)
                for candidate in r["sources"]:
                    if candidate.get("model") == qwen.ASR_MODEL:
                        independent_words.extend(
                            dict(text=w["text"], start=w["start"]+a/16000, end=w["end"]+a/16000)
                            for w in candidate.get("words", [])
                            if 0 <= w["start"] < w["end"] <= (b-a)/16000 + .05
                        )
                if policy and (domestic_pair or listen_first):
                    gap = lessons.possible_omission(r["sources"], text, a / 16000, b / 16000)
                    if not gap and listen_first:
                        gap = lessons.partial_omission(r["sources"], text, a / 16000, b / 16000)
                    if gap:
                        omissions.append(gap)
                        print(
                            f"疑似漏听 {gap['start']:.2f}–{gap['end']:.2f} 秒，"
                            f"另一稿多出一段约 {gap['alternate_chars']} 字的内容。请核对原声。",
                            flush=True,
                        )
                if use_qwen:
                    yuan += sum(qwen.estimate(v["usage"]) for v in r["sources"])
                    if domestic_dual:
                        yuan += text_review.estimate(r["final"]["usage"])
                    elif len(r["sources"]) > 1:
                        yuan += qwen.estimate(r["final"]["usage"])
                    missed_hotwords += int(r.get("hotword_unavailable", False))
                    extra_tokens += sum(
                        z.get("usage", {}).get("total_tokens", 0)
                        for z in r["sources"]
                        if z.get("model") == qwen.ASR_MODEL
                    )
                else:
                    usd += estimate(r["final"]["usage"]) + sum(
                        estimate(v["usage"]) for v in r["sources"]
                    )
                for step_name in ("initial", "second", "final", "audit"):
                    info = r.get(step_name, {}).get("usage", {})
                    token_totals["input"] += info.get("input_tokens", info.get("prompt_tokens", 0))
                    token_totals["cached"] += info.get("input_tokens_details", {}).get(
                        "cached_tokens", 0
                    )
                    token_totals["output"] += info.get("output_tokens", info.get("completion_tokens", 0))
                if polish:
                    usd += (
                        estimate(r["initial"]["usage"])
                        + estimate(r["second"]["usage"])
                        + estimate(r.get("audit", {}).get("usage", {}))
                    )
                    for spot in r.get("suggestions", {}).values():
                        usd += estimate(spot["proposal"]["usage"]) + sum(
                            estimate(v["usage"]) for v in spot["votes"]
                        )
                if letters(text):
                    timing += elapsed
                    xs, xe = r["letter_times"]
                    starts.extend(a / 16000 + t for t in xs)
                    ends.extend(a / 16000 + t for t in xe)
                    if polish:
                        lines = r["lines"]
                        focused = ready.focus_lines(
                            lines, r["final"]["check"], r["audit"]
                        )
                    else:
                        duration = (b - a) / 16000
                        lines = compose(text, xs, xe, duration, d["keywords"])
                    variants = [
                        projection(text, lines, source["text"])
                        for source in (
                            [r["initial"], r["second"]] + r["sources"]
                            if polish
                            else r["sources"]
                        )
                    ]
                    repeated = policy is not None and lessons.new_repetition(
                        text, [q["text"] for q in r["sources"]]
                    )
                    for j, (u, v, s) in enumerate(lines):
                        a0 = round(a / 16000 + u, 3)
                        b0 = round(a / 16000 + v, 3)
                        seq.append([a0, b0, s])
                        diff = [
                            (Lev.distance(letters(s), letters(q[j])), q[j])
                            for q in variants
                        ]
                        alt = min(diff)[1] if min(diff)[0] > 0 else ""
                        checks = list(focused[j]) if polish else []
                        if j == 0 and r.get("intro_event"):
                            checks.append("已隔离模型开场说明，请核对起句"
                                          if r["intro_event"]["status"] == "isolated"
                                          else "疑似模型说明，证据不足，保留原文待核")
                        checks.extend(r["final"].get("reasons", []))
                        join = ""
                        if policy:
                            join = lessons.unobserved_join(s, [draft[j] for draft in variants])
                            if join:
                                checks.append(f"各初稿都没有连写“{join}”，复听是否拼错")
                            for distance, variant in diff:
                                if not distance:
                                    continue
                                reason = lessons.contrast(s, variant)
                                if reason and reason not in checks:
                                    checks.append(reason)
                                    if variant and not alt:
                                        alt = variant[:72]
                            if repeated:
                                checks.append("校稿出现初稿没有的整句重复，请对照原声")
                        if polish and checks:
                            alt = next(
                                (t for distance, t in diff if distance and t), ""
                            )
                        suggestion = r.get("suggestions", {}).get(j)
                        if (
                            suggestion
                            and suggestion["accept"]
                            and suggestion["candidate"][2]
                        ):
                            alt = suggestion["candidate"][2]
                            checks.append("两次复听均建议换用参考句")
                        if not polish and min(diff)[0] >= max(
                            2, math.ceil(len(letters(s)) * 0.18)
                        ):
                            checks.append("转写分歧")
                        if (
                            not polish
                            and len(diff) > 1
                            and diff[0][1] == diff[1][1]
                            and min(diff)[0] > 0
                        ):
                            checks.append("两份初稿用字一致")
                        if width(s) / max(0.1, b0 - a0) > 10.5:
                            checks.append("语速快")
                        if b0 - a0 < 0.55:
                            checks.append("时长偏短")
                        rows.append(
                            dict(
                                a=a0,
                                b=b0,
                                t=s,
                                flag=bool(checks),
                                priority=bool(
                                    join or (j == 0 and r.get("intro_event")) or any(c.startswith(("句尾发音有分歧", lessons.ONSET_REVIEW, lessons.KEY_REVIEW)) for c in checks)
                                    or r["final"].get("reasons") or polish
                                    and (
                                        not r["audit"]["reviewed"]
                                        or r["audit"]["rows"][j]["grade"] in ("C", "U")
                                    )
                                ),
                                alt=alt[:72],
                                reasons=checks,
                            )
                        )
                print(
                    "完成",
                    i + 1,
                    "/",
                    len(cuts),
                    "，累计",
                    len(seq),
                    "条字幕",
                    flush=True,
                )
        if omissions and not seq:
            write(work / "疑似漏听.json", omissions)
            raise ValueError("主稿全程空白，但另一路转写有候选。需复听的时间段已保存在进度目录。")
        if not seq:
            raise ValueError("选定音轨未识别到真人讲话。请检查音轨序号。")
        for z, w in zip(seq, seq[1:]):
            z[1] = min(z[1], w[0])
        assert letters("".join(full)) == letters("".join(x[2] for x in seq))
        seq, spans = reading.layout(seq, "".join(full), d["keywords"])
        rows = reading.regroup_rows(rows, seq, spans)
        layout_notes = None
        if smart_layout or tone_review:
            voice_marks, tone_receipts = {}, []
            if tone_review:
                print("正在用所选的语音模型复听有语气分歧的片段。", flush=True)
                voice_marks, tone_receipts = intonation.review(
                    wav, "".join(full), starts, ends, cuts[-1][1] / 16000,
                    qkey, work / "语气复听", reasoning,
                )
                for rec in tone_receipts:
                    cur, fee = runs.estimate(rec["model"], rec["usage"])
                    if cur == "CNY":
                        yuan += fee
                    elif cur == "USD":
                        usd += fee
            if smart_layout:
                print("语义断句已开启。Flash 只处理文本和停顿标记。", flush=True)
            seq, rows, layout_notes = semantic_layout.layout(
                "".join(full), starts, ends, cuts[-1][1] / 16000,
                d["keywords"], seq, rows, dk if smart_layout else None, work / "语义断句",
                voice_marks=voice_marks,
            )
            layout_notes["intonation"] = tone_receipts
            for part in layout_notes["parts"]:
                yuan += text_review.estimate(part["usage"])
            print(
                "语义断句", layout_notes["status"],
                "分组", len(layout_notes["parts"]),
                "复用", sum(p["cached"] for p in layout_notes["parts"]),
                "字幕", len(seq), flush=True,
            )
        removed = 0
        if speech == "clean":
            seq, rows, removed = disfluencies.cleanup(
                seq, rows, "".join(full), starts, ends
            )
        onset_changes = []
        if policy and independent_words:
            aligned, spans, onset_changes = onsets.repair(seq, independent_words)
            if onset_changes:
                seq = aligned
                rows = reading.regroup_rows(rows, seq, spans)
                adjusted = {r["row"] for r in onset_changes}
                adjusted.update(r["from_row"] for r in onset_changes if "from_row" in r)
                for row, (first, _) in zip(rows, spans, strict=True):
                    if first in adjusted:
                        row["priority"] = row["flag"] = True
                        row["reasons"].append("独立词时标支持把孤立的语气词移到后句，核对发声起点")
        if speech_regions is not None:
            seq, _ = endings.follow_speech(seq, speech_regions, cuts[-1][1] / 16000)
        # Local memory can flag a likely typo. It must not pre-empt the
        # listener or change the original draft before a model hears it.
        memory = lessons.TranscriptMemory(policy) if policy else None
        if memory:
            memory.apply(seq, rows, suggest_only=True)
        for row, line in zip(rows, seq, strict=True):
            row.update(a=line[0], b=line[1])
            if any(reason.startswith(lessons.ONSET_REVIEW) for reason in row["reasons"]):
                row["review_onset"] = True
        lessons.flag_omissions(rows, omissions)
        web_notes = None
        web_stats = {}
        if web_search:
            print("联网终审已开启，按原声核对专名。检索内容和工具调用会产生额外费用。", flush=True)
            web_notes = webcheck.final_pass(
                wav, seq, rows, d, qkey, {"reasoning":reasoning, "domains":allowed},
                work / "联网终审", cuts[-1][1]/16000, workers,
            )
            web_stats = webcheck.summary(web_notes["segments"])
            web_stats.update(web_notes["counts"])
            usd += web_stats.get("usd",0)
            yuan += web_stats.get("cny",0)
            print(
                "终审",web_stats.get("segments",0),"组，检索",web_stats.get("searches",0),
                "次（含历史），本地复用",web_stats.get("cached_segments",0),
                "组，自动核对",web_stats.get("applied",0),"处。", flush=True)
        outside_voice = lessons.flag_outside_voice(rows, speech_regions) if policy else 0
        stats = validate(seq, cuts[-1][1] / 16000)
        edge_notes = None
        if check_edges:
            edge_notes, usage = review_cuts(
                wav, common, d, rows, seq, cuts, workers, qkey
            )
            for info in usage:
                if use_qwen:
                    yuan += qwen.estimate(info)
                else:
                    usd += estimate(info)
                token_totals["input"] += info.get("input_tokens", 0)
                token_totals["output"] += info.get("output_tokens", 0)
                token_totals["cached"] += info.get("input_tokens_details", {}).get(
                    "cached_tokens", 0
                )
            stats["edge_suggestions"] = len(edge_notes["suggestions"])
            stats["edge_failures"] = edge_notes["failed"]
            print(
                "跨段复听建议",
                stats["edge_suggestions"],
                "条，失败",
                edge_notes["failed"],
                "段",
                flush=True,
            )
        # Format only the display layer; model caches and voice timing stay intact.
        year_changes = 0
        for cue, row in zip(seq, rows, strict=True):
            displayed = display_years(cue[2])
            if displayed != cue[2]:
                year_changes += 1
                row["t"] = cue[2] = displayed
        stats["year_format_cues"] = year_changes
        stats["intro_checks"] = intro_events
        stats["short_onset_changes"] = onset_changes
        stats["listen_first"] = bool(listen_first)
        stats["independent_rate"] = speaker.speed(d) if listen_first else None
        text = dump(seq)
        ass = sidecar.render(seq)
        word_times = None
        if save_word_times:
            from .column_layout import timeline

            word_times = timeline(seq, "".join(full), starts, ends, cuts[-1][1] / 16000)
        outpath = out / (path.stem + "-" + key + ".srt")
        if (save_word_times and outpath.with_suffix(".words.json").exists()) or any(
            f.exists() and f.read_text("utf-8-sig") != body
            for f, body in ((outpath, text), (outpath.with_suffix(".ass"), ass))
        ):
            outpath = out / (
                outpath.stem
                + "-"
                + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                + ".srt"
            )
        outpath.write_text(text, "utf-8-sig")
        if word_times is not None:
            write(outpath.with_suffix(".words.json"), word_times)
        if layout_notes is not None:
            dialogue.save(outpath.with_suffix(".layout.json"), layout_notes)
        if web_notes is not None:
            dialogue.save(outpath.with_suffix(".web.json"), web_notes)
        if edge_notes is not None:
            write(outpath.with_suffix(".edges.json"), edge_notes)
        outpath.with_suffix(".ass").write_text(ass, "utf-8-sig")
        assert parse_srt(outpath.read_text("utf-8-sig")) == seq
        stats.update(
            model=dialogue.QWEN_MODEL if use_qwen else MODEL,
            astra_effort=None if use_qwen else astra_effort,
            omni_effort=omni_effort if use_qwen else None,
            reasoning=reasoning,
            web_search=web_search,
            web_summary=web_stats,
            current_usage=ledger.totals(),
            audio_provider="qwen" if use_qwen else "openai",
            text_proofreader=text_review.MODEL if domestic_dual else None,
            applied_series=list(policy.series) if policy else [],
            term_changes=memory.changes if memory else 0,
            term_questions=memory.questions if memory else 0,
            smart_layout_status=layout_notes["status"] if layout_notes else "disabled",
            outside_voice=outside_voice,
            possible_omissions=omissions,
            review_tokens=token_totals,
            speech=speech,
            removed_characters=removed,
            marked=sum(r["flag"] for r in rows),
            estimated_usd=round(usd, 5),
            estimated_cny=round(yuan, 5),
        )
        if review_page:
            try:
                page = pack_review(wav, outpath, d, rows, cuts[-1][1] / 16000, key)
                print("本地校对页", page)
            except (ValueError, OSError, subprocess.CalledProcessError) as err:
                print("校对页未生成，SRT 已保留", type(err).__name__)
        print(
            "需复核",
            stats["marked"],
            "句。用量估算（Flash 按高峰价）" if domestic_dual else "句。全部用量估算",
            round(usd, 4),
            "美元和",
            round(yuan, 4),
            "元，重复运行复用的已有结果不重复计费。",
        )
        stats.update(
            hotword_asr_tokens=extra_tokens,
            hotword_unavailable=missed_hotwords,
            mode="suggest"
            if suggest
            else "publish"
            if polish
            else ("qwen-dual" if ds else "qwen")
            if use_qwen
            else ("dual" if ds else "openai"),
            total_elapsed=round(time.monotonic() - start, 2),
            align_elapsed=round(timing, 2),
            seconds=cuts[-1][1] / 16000,
            received_blocks=len(cuts),
            context_aligned_blocks=background_sections,
            align_workers=slots,
        )
        write(
            work / ("验收-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"), stats
        )
        ledger.effect = {
            k:stats[k] for k in ("seconds","cues","marked","outside_voice","term_changes",
                                  "term_questions","estimated_usd","estimated_cny","web_summary")
        }
        ledger.effect["possible_omissions"] = len(omissions)
        cost=ledger.totals()
        print(f"本次新增请求 {cost['requests']} 次，实际搜索 {cost['web_requests']} 次，"
              f"估算 ¥{cost['current_cny']:.6f} 和 USD {cost['current_usd']:.6f}，"
              f"无完整计费回执 {cost['unmetered']} 次。用量文件 {ledger.path.name}")
        print("已保存", outpath, "总用时", stats["total_elapsed"], "秒", flush=True)
        return outpath


def main():
    p = argparse.ArgumentParser(
        prog="solosub", description="单人中文口播和游戏实况转 SRT 及离线校对页。"
    )
    p.add_argument("media", nargs="?")
    runs.switches(p)
    p.add_argument("--title", default="")
    p.add_argument(
        "--smart-layout", action=argparse.BooleanOptionalAction, default=None,
        help="向 DeepSeek Flash 发送转写文本和停顿标记，恢复标点并校对换屏，不向它发送音频。",
    )
    p.add_argument(
        "--tone-review", action=argparse.BooleanOptionalAction, default=None,
        help="让当前选定的音频模型复听呼语、转述或强烈情绪片段，只给出标点建议。",
    )
    p.add_argument("--tags", default="")
    p.add_argument("--category", default="")
    p.add_argument("--keywords", default="")
    p.add_argument("--examples", default="")
    p.add_argument("--feedback",type=Path,help="加载匿名化的易错类型统计，用于提示听写模型。")
    p.add_argument(
        "--no-lessons", action="store_true",
        help="关闭默认经验提示与作品词表检查，便于独立对照。显式提供的词和反馈仍会使用。",
    )
    p.add_argument(
        "--voice-bank",
        type=Path,
        help="本机 SQLite 发音标注库。按片段选择最多两段示例，随目标声音提供给听写模型。",
    )
    p.add_argument("--source-id", help="当前录制代号。检索时跳过来自同一代号的示例。")
    p.add_argument(
        "--hotwords",
        default="",
        help="千问专用。用逗号分隔的强热词，额外调用千问 ASR 再交给 Omni 核对。",
    )
    p.add_argument(
        "--comma-restarts",
        action="store_true",
        help="为重复的连接词添加逗号，保留实际重复。",
    )
    p.add_argument(
        "--edge-check",
        action="store_true",
        help="每个内部分段位置额外复听前后各 9 秒，付费调用所选模型。只给建议，保留原字幕。",
    )
    p.add_argument(
        "--speaker-profile",
        type=Path,
        help="使用已标注的发音档案，例句与示例音频将随目标录音交给所选听写模型。",
    )
    p.add_argument(
        "--text-examples-only",
        action="store_true",
        help="只使用档案中的文字、词表和复听速度，不读取或提交样例音频。",
    )
    p.add_argument("--track", type=int, default=1)
    p.add_argument(
        "--qwen",
        action="store_true",
        help="使用千问 Omni。搭配 --dual 由千问 ASR 出第二稿，DeepSeek Flash 仅校对有分歧的文字。",
    )
    p.add_argument(
        "--speech-regions",
        type=Path,
        help="可选的人声时间段 JSON，格式为按时间排序的 [[起秒,止秒],...]。",
    )
    p.add_argument(
        "--no-store",
        action="store_true",
        help="关闭 Responses 云端存储和本次对话索引。",
    )
    p.add_argument(
        "--disfluencies",
        choices=("keep", "clean"),
        default=None,
        help="keep 保留改口和卡顿（默认），clean 在本地清理明显的卡顿与重起。",
    )
    p.add_argument("--dual", action="store_true", help="双稿采用千问双模型或 OpenAI 原速与慢速转写。")
    p.add_argument(
        "--listen-first", action="store_true",
        help="独立听原声及 0.87 倍慢放，隐藏当前段的其他初稿。与 --qwen --dual 合用时仅用 ASR 检查分歧，不做文字合稿。",
    )
    p.add_argument(
        "--polish",
        action="store_true",
        help="仅用 OpenAI 做原速和慢速转写、额外独立复听和时间轴核验。",
    )
    p.add_argument(
        "--suggest",
        action="store_true",
        help="精校后对疑点做额外付费复听，仅将两次对照都胜出的候选作为可选建议。",
    )
    p.add_argument("--interactive", action="store_true")
    p.add_argument("--out", type=Path)
    p.add_argument("--srt-only", action="store_true")
    p.add_argument(
        "--save-word-times", action="store_true",
        help="额外保存本地字时间 JSON，含听写文字及起止时间，供栏目排版复用。",
    )
    a = p.parse_args()
    if a.text_examples_only and not (
        a.speaker_profile or a.voice_bank or a.interactive
    ):
        p.error("--text-examples-only 需要固定发音档案或标注库")
    if a.no_store:
        os.environ["SOLOSUB_STORE"] = "0"
    if not a.media and a.interactive:
        from tkinter import Tk, filedialog

        t = Tk()
        t.withdraw()
        a.media = filedialog.askopenfilename(title="选择单人视频或音频")
        t.destroy()
    if not a.media:
        return
    file = Path(a.media).resolve()
    tracks = inspect(file)
    if not tracks:
        raise ValueError("找不到音轨")
    if a.interactive:
        print("为选中的视频生成中文字幕、本地校对页和音轨试听副本，保留逐段文字进度。")
        print(
            "音轨只发给所选的 OpenAI 或千问。模式 5 另将有分歧的文字、标题、分类、标签与词表发给 DeepSeek Flash。不会上传画面。"
        )
        if dialogue.enabled():
            print("默认保存模型对话以便追问。需要关闭时请使用命令行 --no-store。")
        for i, (_, codec, ch, rate, name) in enumerate(tracks, 1):
            print(f"音轨 {i}　{name} {codec} / {ch} 声道 / {rate} Hz")
        if len(tracks) > 1:
            a.track = int(input("输入麦克风音轨序号，回车选第 1 轨 > ") or "1")
        a.title = input("视频标题，回车使用文件名 > ").strip()
        a.tags = input("标签或游戏名，回车可略过 > ").strip()
        a.category = input(
            "视频类型，如游戏讲解、歌曲演唱，回车使用默认分类 > "
        ).strip()
        a.keywords = input("主播昵称、专有名词，用逗号分隔，回车可略过 > ").strip()
        a.examples = input(
            "已校正的短句用 / 隔开，或输入 @档案路径 让模型听示例，回车略过 > "
        ).strip()
        if a.examples.startswith("@") and a.examples.rstrip('"').lower().endswith(
            ".speaker.json"
        ):
            a.speaker_profile = Path(a.examples[1:].strip().strip('"'))
            a.examples = ""
        print(
            "3 成片精校使用双稿，再把原声、游戏慢放副本及本次字幕交给 OpenAI 复核，费用较高。"
        )
        print("3+ 还会对疑点做额外付费复听，推荐的替换句仅显示在校对页里。")
        mode = input(
            "1 仅 GPT，2 GPT 双稿，3 成片精校，3+ 加建议，4 仅千问，5 千问双稿加 Flash 文字校对，回车退出 > "
        ).strip()
        if mode not in ("1", "2", "3", "3+", "4", "5"):
            return
        a.qwen = mode in ("4", "5")
        a.dual = mode in ("2", "3", "3+", "5")
        a.polish = mode in ("3", "3+")
        if a.web_search is None:
            a.web_search = runs.choose("联网查专名？所选模型会复听原声，检索词可能交给搜索服务，另行计费。",False)
        if a.reasoning is None:
            a.reasoning = runs.choose("开启推理？关闭后千问和 Flash 用非推理模式，Astra 最低为 low。",mode!="4")
        if a.qwen and a.smart_layout is None:
            a.smart_layout = runs.choose(
                "开启语义断句？将转写文字和停顿标记交给 DeepSeek Flash 校对标点与换屏，另计文字用量。",
                False,
            )
        if a.smart_layout and a.tone_review is None:
            a.tone_review = runs.choose(
                "开启语气复听？将部分原声再交给当前语音模型判断标点，另计音频用量。",
                False,
            )
        a.suggest = mode == "3+"
        if not a.disfluencies:
            choice = input(
                "口语处理  1 保留改口与卡顿（默认）  2 清理明显卡顿 > "
            ).strip()
            if choice not in ("", "1", "2"):
                raise ValueError("请输入 1 或 2。")
            a.disfluencies = "clean" if choice == "2" else "keep"
    hints = [s.strip() for s in re.split("[,，、]", a.keywords) if s.strip()]
    examples = [s.strip()[:120] for s in a.examples.split("/") if s.strip()][:5]
    run(
        file,
        a.out or (ROOT / "outputs" / file.stem),
        a.title or file.stem,
        a.tags,
        a.category,
        hints,
        examples,
        a.track,
        a.dual,
        review_page=not a.srt_only,
        polish=a.polish,
        suggest=a.suggest,
        speech=a.disfluencies or "keep",
        use_qwen=a.qwen,
        speech_regions=get(a.speech_regions) if a.speech_regions else None,
        speaker_profile=speaker.load(a.speaker_profile, text_only=a.text_examples_only)
        if a.speaker_profile
        else None,
        check_edges=a.edge_check,
        library=voicebank.Library(a.voice_bank) if a.voice_bank else None,
        text_only=a.text_examples_only,
        source_id=a.source_id,
        hotwords=tuple(
            dict.fromkeys(
                s.strip() for s in re.split("[,，、]", a.hotwords) if s.strip()
            )
        ),
        comma_restarts=a.comma_restarts,
        learned_checks=feedback.load(a.feedback)if a.feedback else None,
        use_lessons=not a.no_lessons,
        web_search=bool(a.web_search),
        reasoning=a.reasoning,
        search_domains=a.search_domain,
        smart_layout=bool(a.smart_layout),
        tone_review=bool(a.tone_review),
        listen_first=bool(a.listen_first),
        save_word_times=bool(a.save_word_times),
    )


def entrypoint():
    try:
        main()
    except Exception as e:
        print(
            "未完成",
            type(e).__name__,
            str(e)[:220]
            if isinstance(e, (RuntimeError, ValueError, FileNotFoundError))
            else "请核对文件和运行环境。",
        )
        sys.exit(1)
