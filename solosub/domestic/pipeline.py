"""One-pass domestic subtitle production and side-by-side local review."""

from __future__ import annotations

import json
import tempfile
from contextlib import closing
import time
from dataclasses import asdict
from pathlib import Path

from .. import dialogue, disfluencies, interchange, onsets, reading, runs, sidecar, word_clock
from ..captions import compose, display_years, dump, finish_stops, join_interjection, letters, parse_srt, validate
from ..player.compare import build
from ..player.timeline_data import envelope
from .decision import collect, decide
from .intake import SR, Credentials, Job, Settings, atomic_text, title_codes
from .timeline import align_all, edited_clock, phrases, selected_clock
from . import models
from . import coverage


def labels(job):
    out = []
    for k in ("seed", "omni"):
        r = job.plan[k]
        label = r.name + "初听"
        if label in [x[1] for x in out]:
            label += " · 对照"
        out.append((k, label))
    return out


def shape(script, x, y, duration, terms, clocks, clean=False, *, job=None, pauses=()):
    if not letters(script):
        return [], {"empty": True}
    if len(x) != len(y) or len(x) != len(letters(script)):
        raise ValueError("字时间与台词长度不同。")
    editing = getattr(job, "model_editor", False)
    text = script if editing else join_interjection(
        disfluencies.mark_restarts(script, commas=True), x, y
    )
    if letters(text) != letters(script):
        raise ValueError("标点修复改变了口语原文。")
    seq = compose(text, x, y, duration, terms, pauses=pauses)
    seq = reading.layout(seq, text, terms)[0]
    if job and job.opts.production and getattr(job.opts, "extended_search", False) and job.opts.web:
        from .extended import protected_breaks

        job.tell("正在逐条核对字幕的换行与换屏位置。")
        extra = protected_breaks(job, seq, text)
        job.break_terms = tuple(extra)
        if extra:
            terms = tuple(dict.fromkeys([*terms, *extra]))
            seq = reading.layout(compose(text, x, y, duration, terms, pauses=pauses), text, terms)[
                0
            ]
    layout_report = {"status": "off"}
    if job and job.opts.production and job.opts.semantic:
        from .finalize import punctuate

        seq, layout_report = punctuate(job, text, x, y, seq, terms)
    fixes = []
    if clocks:
        src = {key: word_clock.timed_words(value) for key, value in clocks.items() if value}
        if clocks.get("sensevoice"):
            seq, _, _ = onsets.repair(seq, clocks["sensevoice"])
        if len(src) >= 2:
            seq, adjusted = word_clock.repair_detached(seq, src, terms, duration=duration)
            fixes = [asdict(v) for v in adjusted]
    if letters("".join(t for _, _, t in seq)) != letters(text):
        raise ValueError("排版更改了口述文字。")
    removed = 0
    if clean:
        meta = [dict(a=a, b=b, t=t, alt="", reasons=[], flag=False) for a, b, t in seq]
        seq, _, removed = disfluencies.cleanup(seq, meta, text, x, y)
    if not editing:
        for r in seq:
            r[2] = display_years(r[2])
    qc = validate(seq, duration)
    if seq != parse_srt(dump(seq)):
        raise ValueError("字幕时间精度检查未通过。")
    return seq, dict(**qc, clock_corrections=fixes, removed=removed, semantic=layout_report)


def single(track, duration, terms, *, single_line=False, technical=False, double_stops=False, marks=None):
    from .quantities import space_bit_width,present
    from ..single_line import compact,layout

    all0 = []
    x = []
    y = []
    for a, b, t in track:
        n = len(letters(t))
        if not n:
            continue
        all0.append(t)
        x.extend(a + (b - a) * q / n for q in range(n))
        y.extend(a + (b - a) * (q + 1) / n for q in range(n))
    script = space_bit_width("".join(all0))
    seq = shape(script, x, y, duration, terms, {})[0]
    if technical:
        # Apply the same display conventions to this lane's own text only.
        # Keep original wording and untouched API receipts in the work area.
        present(seq,technical_video=True)
    if single_line:
        seq,_=layout(seq,script,x,y,terms,marks=marks)
    else:
        compact(seq,script,x)
        finish_stops(seq, periods=double_stops, marks=marks)
    validate(seq,duration)
    return seq


def arbitrate(
    rows,
    asks,
    votes,
    terms,
    duration,
    clocks,
    *,
    clean=False,
    covered=None,
    codes=(),
    groups=None,
    job=None,
):
    ids = {q["id"] for q in asks}
    focused = {q["id"]: q for q in asks if q.get("focus")}
    decisions = []
    separate_voices = bool(groups and groups.get("seed") != groups.get("omni"))
    for q in rows:
        if covered and q["id"] in covered:
            text = q["texts"]["omni"]
            record = dict(
                id=q["id"],
                input=q["texts"]["seed"],
                selected=text,
                route="coverage",
                changed=letters(text) != letters(q["texts"]["seed"]),
                evidence_windows=covered[q["id"]],
                reasons=[],
                proof=[],
            )
        elif getattr(job, "model_editor", False):
            from .editor import draft

            text, record = draft(q, votes)
        else:
            text, record = decide(
                q, votes, terms, q["id"] in ids, codes=codes, groups=groups
            )
            if q["id"] in focused:
                from .focused import protect_alias

                approved = votes.get("word_vote", {}).get(str(q["id"]))
                if approved and q["texts"]["seed"]:
                    base = q["texts"]["seed"]
                    record = {
                        **record,
                        "selected": approved,
                        "route": "word-vote",
                        "changed": letters(approved) != letters(base),
                    }
                else:
                    record = protect_alias(
                        q, record, focused[q["id"]], votes, terms, groups
                    )
                text = record.get("selected", text)
        if job and job.opts.production:
            restored, proof = coverage.restore_omissions(
                q, text, record.get("confirmation", {}),
                separate_voices=separate_voices, terms=terms,
            )
            if proof:
                record.update(
                    before_coverage=text,
                    restored_spans=proof,
                    route="restored",
                    changed=letters(restored) != letters(q["texts"]["seed"]),
                )
                text = restored
        record.update(start=q["b"], end=q["e"], selected=text)
        decisions.append(record)
    if (job and job.opts.production and getattr(job.opts,"extended_search",False)
            and job.opts.web):
        from .extended import review

        terms, job.enhanced = review(job,rows,decisions,terms)
    if job and job.opts.production and job.opts.final_audit and not getattr(job, "model_editor", False):
        from .finalize import audit

        audit(job, rows, decisions, terms)

    return render_decisions(
        rows,
        decisions,
        votes,
        terms,
        duration,
        clocks,
        clean=clean,
        job=job,
        separate_voices=separate_voices,
    )


def render_decisions(
    rows, decisions, votes, terms, duration, clocks, *, clean=False, job=None, separate_voices=False
):
    """Resolve evidence, then pass the accepted rows to the local compositor."""
    amounts = []
    verdict = None
    editing = getattr(job, "model_editor", False)
    directed = editing and bool(getattr(job, "review_plan", {}).get("seen")) and not job.opts.extended_search
    if job and job.opts.production:
        from . import latin_terms
        from .quantities import confirm_numeric, price_breaks
        from .seams import reconcile
        from .spelling import reconcile_amounts, resolve_suffix, confirm_units

        coverage.resolve_edges(rows, decisions, votes, terms)
        if not directed and getattr(job.opts,"web",False):
            job.product_review=latin_terms.product_checks(job,rows,decisions)
        if separate_voices:
            for row, event in zip(rows, decisions, strict=True):
                coverage.resolve_recovered_words(row, event, votes, terms)
        if not editing:
            latin_terms.apply(decisions, getattr(job, "probe", {}).get("latin_spellings", {}))
            reconcile(rows, decisions)
            price_breaks(decisions)
            for row, event in zip(rows, decisions, strict=True):
                resolve_suffix(row, event, terms)
                if separate_voices:
                    confirm_units(event)
                confirm_numeric(row, event, independent=separate_voices)
            amounts = reconcile_amounts(rows, decisions, votes)
        if not directed and getattr(job.opts, "web", False) and getattr(job.opts, "auto_terms", False):
            from . import verified_forms

            job.form_review = verified_forms.review(job, rows, decisions)
        if amounts:
            terms = (*terms, *(item["spoken"] for item in amounts))
        terms = (
            *terms,
            *("、".join(v["label_group"]["labels"]) for v in decisions if "label_group" in v),
        )

    if editing:
        from . import editor, finalize

        if job.opts.final_audit:
            finalize.audit(job, rows, decisions, terms)
        verdict = editor.edit(job, rows, decisions, votes, terms)
        if getattr(job, "name_review", False):
            from . import name_review

            name_review.review(job, rows, decisions, verdict, terms)
    return layout_accepted(rows, decisions, terms, duration, clocks, clean=clean,
                           job=job, verdict=verdict, amounts=amounts)


def layout_accepted(rows, decisions, terms, duration, clocks, *, clean=False, job=None,
                    verdict=None, amounts=()):
    """Map a frozen edit list to its own sound anchors, including approved annotations."""
    from .seams import english_spacing, needs_space, recover_onsets, starts_after_pause
    from .spelling import display_amounts

    script, starts, ends = [], [], []
    pauses = set()
    editing = verdict is not None
    if editing:
        recover_onsets(rows, decisions)
        terms = tuple(dict.fromkeys((*terms, *verdict["keep"])))
    anchors = set()
    carry = dict(verdict.get("carry", [])) if editing else {}
    for q, record in zip(rows, decisions, strict=True):
        text = record["selected"]
        if not letters(text):
            continue
        if editing and record.get("edited"):
            x, y = edited_clock(q, record["before_editor"], text)
        elif record["route"] in ("coverage", "restored"):
            lane = "omni" if record["route"] == "coverage" else record["restored_spans"][0]["lane"]
            x, y = selected_clock({**q, "words": {lane: q["words"][lane]}}, text)
            if record["route"] == "restored":
                coverage.retain_timing(q, record, x, y)
        else:
            original = record.get("original_clock")
            if original and len(letters(original)) == len(letters(text)):
                x, y = selected_clock(q, original)
            else:
                x, y = selected_clock(q, text)
        if record.get("label_group", {}).get("onset") is not None:
            onset = record["label_group"]["onset"]
            if x[0] - 0.45 <= onset < x[0] and (not ends or ends[-1] <= onset):
                x[0] = onset
        if isolated := record.get("isolated_clock"):
            step = (isolated["end"] - isolated["start"]) / len(x)
            x = [isolated["start"] + i * step for i in range(len(x))]
            y = [s + step for s in x]
        if (boundary := record.get("pause_boundary")) and not record.get("edited"):
            j = len(x) - len(boundary["tail"])
            start, end = boundary["start"], boundary["end"]
            if j > 0 and x[j - 1] < start < end <= q["e"]:
                pauses.add(start)
                step = (end - start) / (len(x) - j)
                y[j - 1] = min(y[j - 1], start - 0.001)
                for n in range(j, len(x)):
                    x[n] = start + (n - j) * step
                    y[n] = x[n] + step
        if ends and ends[-1] > x[0]:
            cut = max(starts[-1] + 0.001, min(y[0] - 0.001, (ends[-1] + x[0]) * 0.5))
            ends[-1] = cut
            x[0] = cut
        if script and record["id"] in carry:
            part = carry[record["id"]]
            if text.startswith(part) and starts_after_pause(
                script[-1], ends[-1], len(letters(part)), x, y
            ):
                # Keep the measured onset and sentence stop when an editorial
                # carry would reveal the first word of the next clause early.
                anchors.add(len(starts))
            elif text.startswith(part):
                # Only move the break. All syllables retain their own clocks.
                script[-1] = script[-1].rstrip("。？！!?，,")
                prior = script[-1][-4:]
                terms = (*terms, prior + part)
                anchors.discard(len(starts))
                anchors.add(len(starts) + len(letters(part)))
        if job and job.opts.production and script and needs_space(script[-1], text, q):
            text = " " + text
        if editing:
            for i, part in verdict["breaks"]:
                if i == record["id"] and part in text:
                    anchors.add(len(starts) + len(letters(text[:text.index(part) + len(part)])))
        script.append(text)
        starts.extend(x)
        ends.extend(y)
    if editing:
        from ..typeset import number_groups

        terms = (*terms, *number_groups("".join(script)))
    retimed = word_clock.restore_compressed_runs("".join(script), starts, ends, clocks, duration)
    if editing:
        pauses.update(starts[i] for i in anchors if 0 < i < len(starts))
    seq, qc = shape(
        "".join(script), starts, ends, duration, terms, clocks, clean, job=job, pauses=pauses
    )
    if retimed:
        qc["retimed_repetitions"] = retimed
    # Settle line grouping before refining the physical onset. An earlier
    # consonant must not cause two captions to merge and reveal words early.
    onsets_recovered = word_clock.speech_onsets(
        "".join(script), starts, ends, clocks, getattr(job, "wav", None)
    )
    if onsets_recovered:
        by_start = {round(v["previous"], 3): v["adjusted"] for v in onsets_recovered}
        for n, cue in enumerate(seq):
            at = by_start.get(round(cue[0], 3))
            if at is not None and (not n or seq[n - 1][1] <= at):
                cue[0] = at
        qc.update(validate(seq, duration))
        qc["onsets_recovered"] = onsets_recovered
    if amounts:
        display_amounts(seq, amounts)
        qc.update(validate(seq, duration))
        qc["amounts"] = amounts
    if editing:
        for cue in seq:
            cue[2] = english_spacing(cue[2])
        qc["editor"] = verdict
        qc["editor_breaks"] = sorted(anchors)
    elif job and job.opts.production:
        from .quantities import present

        for cue in seq:
            cue[2] = english_spacing(cue[2])
        changes = present(
            seq,
            technical_video=getattr(job.opts, "category", "") == "数码科技",
            clocks=clocks,
            confirmed=[
                (v["start"], v["end"], s)
                for v in decisions
                for s in v.get("confirmation", {}).values()
            ],
        )
        if changes:
            qc.update(validate(seq, duration))
            qc["numeric_display"] = changes
    if job:
        from ..typeset import profile

        opts = profile(getattr(job.opts, "caption_lengths", None))["solo"]
        soft, two = opts[1], opts[2]
        job.layout_clock = ("".join(script), starts)
        job.caption_marks = {}
        job.single_marks = {}
        job.layout_terms = tuple(dict.fromkeys((*terms, *getattr(job, "break_terms", ()))))
    if job and job.opts.production and not getattr(job.opts,"single_line",False):
        from ..single_line import compact,layout
        job.single_preview,preview_report=layout(
            seq, "".join(script), starts, ends, job.layout_terms, soft=soft, limit=min(25, soft + 4),
            marks=job.single_marks,
        )
        validate(job.single_preview,duration)
        qc["single_preview"]=preview_report
        qc["compacted_lines"]=compact(seq,"".join(script),starts, limit=two)
        if two != 18:
            from ..typeset import compile_rows, typeset

            plan = compile_rows(seq, terms=job.layout_terms, clock=job.layout_clock)
            seq = typeset(seq, plan, [2, soft, two])
        qc.update(validate(seq,duration))
    if job and getattr(job.opts,"single_line",False):
        from ..single_line import layout

        seq,line_report=layout(seq,"".join(script),starts,ends,job.layout_terms,
                               soft=soft,limit=min(25, soft + 4), marks=job.caption_marks)
        qc.update(validate(seq,duration))
        qc["single_line"]=line_report
        if line_report["overflow"]:
            job.alerts.append(f"有 {len(line_report['overflow'])} 处单行较长，已保留原词，请在预览中核对。")
    else:
        finish_stops(seq, periods=bool(job and getattr(job.opts, "double_stops", False)),
                     marks=getattr(job, "caption_marks", None))
    return seq, decisions, qc


def write_subtitles(stem, seq, position=sidecar.DEFAULT_POSITION):
    if not seq:
        raise ValueError("听稿为空，没有写入空字幕。")
    srt = stem.parent / (stem.name + ".srt")
    ass = stem.parent / (stem.name + ".ass")
    atomic_text(srt, dump(seq), "utf-8-sig")
    atomic_text(ass, sidecar.render(seq, *position), "utf-8-sig")
    if parse_srt(srt.read_text("utf-8-sig")) != seq or ass.read_text("utf-8-sig").count(
        "Dialogue: "
    ) != len(seq):
        raise ValueError("字幕写入自检失败。")
    return srt


def totals(job):
    by_model = {}
    unknown_models = {}
    usd = {}
    by_stage = {}
    all0 = 0.0
    missing = 0
    requests = 0
    web = 0
    for file in job.work.glob("用量-*.json"):
        d = json.loads(file.read_text("utf8"))
        for q in d["requests"]:
            name = q["model"]
            cost = q["estimated"]
            if q["currency"] == "CNY":
                all0 += cost
                by_model[name] = by_model.get(name, 0) + cost
                stage = q.get("stage") or "other"
                by_stage[stage] = by_stage.get(stage, 0) + cost
            elif q["currency"] == "USD":
                usd[name] = usd.get(name, 0) + cost
            elif q["currency"] == "unpriced":
                key = " · ".join(v for v in (q.get("vendor"), name) if v)
                unknown_models[key] = unknown_models.get(key, 0) + 1
            requests += 1
            missing += int(not q["metered"])
            web += q["web_requests"]
    return dict(
        total_cny=round(all0, 6),
        total_usd=round(sum(usd.values()), 6),
        by_model_usd={k: round(v, 6) for k, v in usd.items()},
        by_model={k: round(c, 6) for k, c in by_model.items()},
        by_stage={k: round(c, 6) for k, c in by_stage.items()},
        unpriced_models=unknown_models,
        unmetered=missing,
        requests=requests,
        web_requests=web,
    )


def finish(job, streams, clocks, rows, asks, votes, begin, *, plan=None):
    from .audit import disputed_codes, fallback_review, final_checks, sourced_code_disagreements
    from .oddities import short_list

    job.advance("export", 0, "正在合并候选并检查时间轴")
    terms = tuple(job.scene["keywords"])
    clean = job.opts.speech == "clean"
    covered, problems = (
        plan
        if plan is not None
        else coverage.assignments(streams, job.cuts, rows, targeted=job.opts.production)
    )

    def channel(role):
        r = job.plan[role]
        return r.url if r.vendor in models.CUSTOM else r.vendor

    same = channel("seed") == channel("omni")
    groups = {
        "seed": "seed",
        "omni": "seed" if same else "omni",
        "asr": next(
            (name for name in ("seed", "omni") if channel(name) == channel("clock")),
            "asr",
        ),
    }
    seq, events, qc = arbitrate(
        rows,
        asks,
        votes,
        terms,
        job.duration,
        clocks,
        clean=clean,
        covered=covered,
        codes=title_codes(job.scene.get("search_title", "")) if job.opts.auto_terms else (),
        groups=groups,
        job=job,
    )
    if getattr(job, "product_review", None):
        qc["product_codes"] = job.product_review
    if getattr(job, "form_review", None):
        qc["verified_forms"] = job.form_review
    job_extra = getattr(job, "enhanced", {})
    if job_extra:
        qc["extended_search"] = job_extra
        qc["break_terms"] = list(getattr(job, "break_terms", ()))
        terms = tuple(dict.fromkeys([*terms, *job_extra["protected"], *qc["break_terms"]]))
    qc["window_evidence"] = problems
    qc["restored_spans"] = [
        {"id": event["id"], **span} for event in events for span in event.get("restored_spans", ())
    ]
    qc["replay_repairs"] = job.repaired
    qc["partial_timing"] = job.partial_timing
    qc["adjacent_readings"] = votes.get("rejected", [])
    qc["reviewed_boundaries"] = [q["id"] for q in asks if q.get("across_cut")]
    qc["deep_comparisons"] = (
        [q["id"] for q in asks if q.get("deep")] if job.opts.selective_review else None
    )
    if not seq:
        raise ValueError("未取得可靠的主讲人台词，请核对所选音轨。")
    warnings = final_checks(rows, events, terms)
    code_checks=[]
    if job.opts.production:
        evidence,residual=fallback_review(rows,events,votes,terms)
        qc["fallback_disagreements"]=evidence
        warnings.extend(residual)
        code_checks=disputed_codes(rows,events,votes)
        qc["code_disagreements"]=code_checks
        for issue in code_checks:
            warnings.append(dict(id=issue["id"],start=issue["start"],end=issue["end"],
                                 reasons=[f"核对缩写 {issue['raw']} / {issue['guess']}"]))
        gaps = coverage.uncovered(streams, seq, job.duration)
        qc["uncovered_speech"] = gaps
        warnings.extend(gaps)
        if gaps:
            job.alerts.append(f"有 {len(gaps)} 处空白可能包含说话声，已在复听页标记。")
    if job.opts.focus_review:
        from .focused import watchlist as prioritize_words

        job.probe["odd"] = prioritize_words(job, rows, events, asks, votes)
        dialogue.save(job.work / "全稿专名核验.json", job.probe)
    if job.opts.production and job.opts.web:
        conflicts = sourced_code_disagreements(
            events,job.probe,(*job.opts.terms,*job.opts.strong)
        )
        qc["sourced_code_checks"] = conflicts
        code_checks.extend(conflicts)
    watchlist = short_list(
        getattr(job, "editor_report", {}).get("pending", [])
        + getattr(job, "editor_report", {}).get("name_review", {}).get("unresolved", [])
        + job.final.get("pending", []) + code_checks + job.probe.get("odd", []), rows, events
    )
    from . import disputes
    report = getattr(job, "editor_report", {})
    decisions_for_review = disputes.build(report, events, watchlist, rows)
    if report and ("disputes" in report or "pending" in report):
        # No display quota. All unfeatured changes remain accessible in the viewer.
        watchlist = [dict(id=d["id"], raw=d["after"], guess=d["before"],
                          start=d["start"], end=d["end"], why=d["why"])
                     for d in decisions_for_review if d["featured"]]
    work = job.work
    key = dialogue.signature(
        [
            job.window_key,
            job.opts.text_reason,
            job.opts.speech,
            [[d["id"], d.get("selected")] for d in events],
            seq,
        ]
    )
    frozen = work / "decisions" / (key + ".json")
    dialogue.save(
        frozen,
        dict(
            id=key,
            metadata=job.scene,
            audio=job.audio_hash,
            review=events,
            quality=qc,
            checks=warnings,
            suggestions=watchlist,
            disputes=decisions_for_review,
            cues=seq,
        ),
    )
    out = job.root
    job.advance("export", 0.55, "生成 SRT、ASS 和双轨复听页")
    title = models.plan_name(job.plan) + "稿"
    single_line = job.opts.single_line
    suffix = " · 单行" if single_line else ""
    export = out / (title + (" · 清理卡顿" if clean else "") + suffix)
    position = job.opts.caption_x, job.opts.caption_y
    gap_ms = getattr(job.opts, "gap_ms", interchange.DEFAULT_GAP_MS)
    srt = write_subtitles(export, interchange.bridge(seq, gap_ms), position)
    raw_tracks = {srt: seq}
    double_stops = getattr(job.opts, "double_stops", False)
    stop_maps = {srt: getattr(job, "caption_marks", {})}
    if job.opts.category == "口播转文字":
        from .media import script_text

        atomic_text(out / "口播文稿.txt", script_text(seq), "utf-8-sig")
    from ..typeset import DEFAULTS, profile

    lengths = profile(job.opts.caption_lengths)
    lengths["solo"][0] = 1 if single_line else 2
    tracks = [(title, srt)]
    track_clocks = {srt: job.layout_clock}
    originals = []
    recovered_tracks = {}
    technical=job.opts.production and job.opts.category=="数码科技"
    for k, name in labels(job):
        marks = {}
        draft = single(streams[k], job.duration, terms, single_line=single_line,
                       technical=technical, double_stops=double_stops, marks=marks)
        if draft:
            safe = name if job.plan[k].vendor not in models.CUSTOM else k + "-自选初听"
            prev = write_subtitles(work / "听稿" / (safe + suffix), draft, position)
            stop_maps[prev] = marks
            track_clocks[prev] = (
                "".join(t for _, _, t in streams[k]),
                [a + (b - a) * i / len(letters(t))
                 for a, b, t in streams[k] for i in range(len(letters(t)))],
            )
            if job.opts.production:
                repaired, locations = coverage.recovered_preview(rows, votes, k)
                if locations:
                    marks = {}
                    preview = single(repaired, job.duration, terms, single_line=single_line,
                                     technical=technical, double_stops=double_stops, marks=marks)
                    alternate = write_subtitles(
                        work / "听稿" / (safe + "-含补听" + suffix), preview, position
                    )
                    stop_maps[alternate] = marks
                    tracks.append((name + " · 含补听", alternate))
                    originals.append((name + " · 原始", prev))
                    recovered_tracks[k] = locations
                    continue
            tracks.append((name, prev))
    tracks.extend(originals)
    single_preview=getattr(job,"single_preview",None)
    if single_preview and not single_line:
        single_file=write_subtitles(out/(export.name+" · 单行"),interchange.bridge(single_preview,gap_ms),position)
        raw_tracks[single_file] = single_preview
        stop_maps[single_file] = getattr(job, "single_marks", {})
        tracks.append(("同稿 · 单行",single_file))
        track_clocks[single_file] = job.layout_clock
    page = out / "打开字幕复听.html"
    if len(tracks) >= 2:
        try:
            from ..player.compare import selected_audio
            sound = selected_audio(job.path, job.wav, job.opts.track, out)
            build(
                job.path,
                tracks,
                page,
                terms=job.layout_terms,
                caption_lengths=lengths,
                clocks=track_clocks,
                original_cues=raw_tracks,
                preview_sound=sound,
                audio_index=job.opts.track,
                stop_maps=stop_maps,
                gap_ms=gap_ms,
                double_stops=double_stops,
                title=job.scene["title"],
                checks=warnings,
                suggestions=watchlist,
                disputes=decisions_for_review,
                envelope=envelope(job.wav),
                prefer_last=bool(single_preview and not single_line),
                preserve_layout=bool(
                    single_preview and not single_line
                    and all(lengths[k] == DEFAULTS[k] for k in ("a", "b"))
                ),
                reviewer=(report.get("model") or job.final.get("model")
                          or job.plan["analysis"].model if watchlist else ""),
                position=position,
            )
        except (ValueError, OSError):
            job.alerts.append(
                "原片无法以相对路径打开，请把输出放在原片所在盘，或直接加载 ASS。"
            )
            page = None
    else:
        page = None
    from .work_terms import usage

    price = totals(job)
    stat = dict(
        mode="domestic" if models.is_local_plan(job.plan) else "configured",
        models=models.export(job.plan),
        reasoning=job.levels,
        primary="seed",
        id=key,
        video=job.path.name,
        subtitle_file=srt.name,
        default_export=single_file.name if single_preview and not single_line else srt.name,
        bridge_ms=gap_ms,
        double_stops=double_stops and not single_line,
        preview_recovery=recovered_tracks,
        caption_position=list(position),
        caption_lengths=lengths,
        single_line=single_line,
        search_depth=("extended" if job_extra else "standard") if job.opts.web else "off",
        track=job.opts.track,
        seconds=job.duration,
        **({"audio_ranges": [[a / SR, b / SR] for a, b in job.spans]}
           if getattr(job.opts, "sparse_timeline", False) else {}),
        category=job.scene["category"],
        scripted=job.scene["scripted"],
        cues=len(seq),
        voice_intervals=len(rows),
        checks=len(asks),
        listening_checks=sum(1 for item in asks if not item.get("text_only")),
        model_editor=getattr(job,"model_editor",False),
        editor_status=qc.get("editor", {}).get("status","off"),
        editor_intervals=qc.get("editor", {}).get("reviewed",0),
        final_review=job.final.get("status", "local-read-only"),
        final_audit=job.final,
        frame_reference=job.opts.frame_reference,
        final_review_intervals=len(warnings),
        selected_changes=sum(bool(t.get("changed")) for t in events),
        uncertain=sum(bool(t["reasons"]) for t in events),
        web_status=job.web.get("status", "disabled"),
        sources=job.web.get("hosts", []),
        approved_terms=job.web.get("terms", []),
        vocabulary_usage=usage(job,seq),
        auto_terms=job.opts.auto_terms,
        production=job.opts.production,
        selective_review=job.opts.selective_review,
        focus_review=job.opts.focus_review,
        preparation=job.prep,
        terminology_audit=job.probe,
        suggestions=watchlist,
        disputes=decisions_for_review,
        game_library=job.vocabulary,
        quality=qc,
        alerts=job.alerts,
        resumed_calls=getattr(job, "resumed_calls", 0),
        price=price,
        current=job.ledger.totals(),
        cache_hits=job.cache_hits,
        elapsed=round(time.monotonic() - begin, 2),
    )
    dialogue.save(out / "本片用量与验收.json", stat)
    job.ledger.effect = {
        s: stat[s]
        for s in (
            "seconds",
            "cues",
            "checks",
            "uncertain",
            "selected_changes",
            "web_status",
        )
    }
    job.tell(
        f"已导出 {len(seq)} 条，累计估算 ¥{price['total_cny']:.3f} / ${price['total_usd']:.4f}，本次新增 ¥{stat['current']['current_cny']:.3f} / ${stat['current']['current_usd']:.4f}。"
    )
    if price["unmetered"]:
        job.tell(f"另有 {price['unmetered']} 次请求没有可核算回执。")
    if job.alerts:
        job.tell(f"{len(job.alerts)} 条提醒，详见本片用量与验收。")
    job.tell(f"打开 {page or srt}")
    return stat


@runs.measured
def preflight(media, out, opts, *, credentials=None, report=print):
    """Prepare text hints and receipts, without uploading any audio or images."""
    if not opts.web or not opts.auto_terms or opts.cached_only:
        raise ValueError("请先开启联网核词与智能备词。")
    job = Job(media, out, opts, credentials or opts.credentials(), report)
    job.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".lookup-", dir=job.root) as tmp:
        job.configure(Path(tmp) / "input.wav", lookup_only=True)
    return dict(
        key=job.identity,
        terms=job.scene["keywords"],
        auto=job.prep,
        searches=job.web.get("requests", 0),
        alerts=job.alerts,
        current=job.ledger.totals(),
        price=totals(job),
    )


@runs.measured
def run(media, out, opts=None, *, credentials=None, report=print):
    begin = time.monotonic()
    cfg = opts or Settings(production=True, auto_terms=True)
    credentials = credentials or (
        Credentials("", "", "") if cfg.cached_only else cfg.credentials()
    )
    job = Job(media, out, cfg, credentials, report)
    job.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audio-", dir=job.root) as tmp:
        job.configure(Path(tmp) / "input.wav")
        with closing(job.client):
            received = job.hear_all()
            job.advance("align", 0, "正在标定每个字的起止时间")
            job.tell("本地对齐两份独立原稿")
            streams, clocks = align_all(job, received)
            # Completed legacy receipts used whole-window routing and different
            # audio batches. Preserve those choices during a local-only repair.
            saved = job.work / "复听计划.json"
            prior = json.loads(saved.read_text("utf8")) if cfg.caches and saved.is_file() else {}
            same_input = prior.get("inputs") == job.window_key
            # Resume with the very same window ids even after updating the app.
            job.word_aware = (prior.get("word_aware", False) if same_input else job.model_editor)
            rows = phrases(streams, job.duration, word_aware=job.word_aware)
            from .research import audit_terms

            job.advance("check", 0, "对照多路听稿")
            hints = audit_terms(job, rows)
            legacy = False
            if (
                cfg.cached_only
                and saved.is_file()
                and (job.work / "复听核验.json").is_file()
            ):
                legacy = same_input and not prior.get(
                    "targeted_coverage"
                )
            plan = coverage.assignments(
                streams, job.cuts, rows, targeted=cfg.production and not legacy
            )
            asks, votes = collect(
                job, rows, hints, covered=plan[0], legacy_coverage=legacy
            )
            result = finish(job, streams, clocks, rows, asks, votes, begin, plan=plan)
        if job.client.shutdown_errors:
            job.alerts.append("Neon 会话退出异常，本片已成功导出。")
            dialogue.save(job.root / "本片用量与验收.json", result)
        return result
