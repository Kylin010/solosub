"""One timed decision over originals. The text reviewer can select an ID but cannot write speech."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, wait
from rapidfuzz.distance import Levenshtein

from .. import dialogue, runs
from ..captions import letters, voting_body
from ..cli import blob_at
from ..meaning_guard import ReadingChoice, changes, choose_once, propose, tone_sounds
from ..word_evidence import differences, render
from .intake import SR
from .quantities import figures, numeric_difference
from .providers import ServiceError, Truncated

FILL = "啊呀哦喵咯呢啦哈嗯呃噢哇哎呐唉欸诶哟嘿嘛吧呗"
CLOUD = ("seed", "omni")


def soft(text):
    return letters(text).strip(FILL)


def family(key, groups=None):
    return (groups or {}).get(key, "omni" if key == "asr" else key)


def repetition_choice(raw, clear, groups=None):
    # A long degenerate model repeat on a very short interval can contradict
    # two independent short readings. Retain legitimate repeated speech.
    a = letters(raw["seed"])
    b = letters(raw["omni"])
    if not a or not b or len(a) <= len(b) or len(b) > 10:
        return None
    unit = next(
        (a[:n] for n in range(1, 6) if len(a) >= n * 3 and a[:n] * (len(a) // n) == a),
        None,
    )
    if not unit or unit * (len(b) // len(unit)) != b:
        return None
    support = {family(m, groups) for m, t in raw.items() if letters(t) == b}
    support.update(family(m, groups) for m, t in clear.items() if letters(t) == b)
    if len(support) < 2:
        return None
    return raw["omni"]


def variants(row, terms):
    options = {}
    for key in ("seed", "omni", "asr", "local"):
        msg = row["texts"][key]
        norm = letters(msg)
        if norm:
            options.setdefault(norm, msg)
    # A glossary clue can open a question, never replace a word on its own.
    initial = list(options.values())
    for current in initial[:2]:
        if len(letters(current)) > 50:
            continue
        for match in propose(current, terms)[:5]:
            if match.source != "homophone":
                continue
            proposal = letters(current)
            name = proposal[: match.start] + match.alternative + proposal[match.end :]
            edit = differences(current, name)
            if len(edit) != 1:
                continue
            changed = render(current, edit[0])
            if changed:
                options.setdefault(letters(changed), changed)
    return options


def questions(rows, terms, hints=None, *, cuts=(), production=False):
    hints = hints or {}
    briefs = [r["texts"]["seed"] or r["texts"]["omni"] for r in rows]
    result = []
    for idx, entry in enumerate(rows):
        verify = entry["id"] in hints
        texts = entry["texts"]
        vals = variants(
            entry, (*terms, *hints.get(entry["id"], ())) if production else terms
        )
        trusted = {letters(texts[k]) for k in CLOUD if letters(texts[k])}
        if not vals or (
            not trusted and len([v for v in texts.values() if letters(v)]) < 2
        ):
            continue
        a = letters(texts["seed"])
        b = letters(texts["omni"])
        core = lambda s: s.strip(FILL)
        missing = not a or not b
        contender = any(core(v) != core(a) for v in vals)
        critical = any(changes(a, x, terms) for x in vals)
        if production and numeric_difference(texts["seed"], texts["omni"]):
            critical = True
            vals["number:" + b] = texts["omni"]
        # A cut in continuous speech deserves a fresh hearing even if both
        # initial transcripts agree. Don't spend requests on cuts in silence.
        across = any(entry["b"] + 0.32 < c / SR < entry["e"] - 0.32 for c in cuts)
        if not verify and not missing and not contender and not critical and not across:
            continue
        # Differences from a single low-confidence clock must not force a rewrite.
        if (
            not verify
            and not across
            and a
            and a == b
            and not critical
            and len(letters(texts["asr"]))
            and core(texts["asr"].lower()) == core(a)
            and len(vals) < 3
        ):
            continue
        result.append(
            dict(
                id=entry["id"],
                before=" ".join(briefs[max(0, idx - 2) : idx])[-60:],
                after=" ".join(briefs[idx + 1 : idx + 3])[:60],
                options=sorted(vals.values()),
                lo=max(
                    0,
                    round(
                        (
                            max(entry.get("lo", 0), entry["b"] - 0.2)
                            if production
                            else entry["b"] - 0.2
                        )
                        * SR
                    ),
                ),
                hi=round(
                    (
                        min(entry.get("hi", float("inf")), entry["e"] + 0.23)
                        if production
                        else entry["e"] + 0.23
                    )
                    * SR
                ),
                critical=critical or missing or verify,
                **({"production": True, "across_cut": across} if production else {}),
                **({"term_hints": hints[entry["id"]]} if verify else {}),
            )
        )
    return result


def packets(questions):
    packet = []
    duration = 0.0
    for q in questions:
        rate = (
            0.75
            if q.get("focus") or q.get("denoise")
            else 0.86
            if q.get("slow_single")
            else 1
        )
        d = (q["hi"] - q["lo"]) / SR / rate
        if packet and (len(packet) >= 6 or d + duration > 24):
            yield packet
            duration = 0.0
            packet = []
        packet.append(q)
        duration += d
    if packet:
        yield packet


def short_conflict(options):
    forms = {soft(t) for t in options if soft(t)}
    return len(forms) > 1 and 3 <= max(map(len, forms)) <= 16


def heard_options(q, answers):
    """Let the existing text vote consider a clear new reading without another vote."""
    if not q.get("production") and not q.get("slow_single") and not q.get("cross_readings"):
        return q
    variants = {letters(t): t for t in q["options"]}
    for item in q["options"]:
        key = letters(item)
        if numeric_difference(item, variants[key]):
            variants["number:" + key] = item
    maxlen = max(map(len, variants))
    for k in CLOUD:
        v = answers[k].get(str(q["id"]), {})
        if (
            (v.get("clear") or (v.get("open") and v.get("aligned")))
            and (t := v.get("text"))
            and 1 <= len(letters(t)) <= maxlen + (max(5, maxlen // 2) if q.get("production") else 3)
        ):
            variants.setdefault(letters(t), t)
    if q.get("focus"):
        from .focused import localized_options

        return localized_options(q, answers, variants)
    return {**q, "options": list(variants.values())}


def belongs_elsewhere(q, reading, peers=()):
    """Keep adjacent sentences out of a vote without deleting natural repeats."""
    value = letters(reading.get("text", ""))
    forms = {letters(t) for t in q["options"]} - {""}
    if len(value) < 3 or not forms or value in forms:
        return False
    before, after = letters(q["before"]), letters(q["after"])
    same = max(Levenshtein.normalized_similarity(t, value) for t in forms)
    if (value in before or value in after) and same < 0.8:
        return True
    if same < 0.72 and len(value) >= 5:
        # A response can be shifted to another ID within the same audio batch.
        for peer in peers:
            if peer["id"] == q["id"]:
                continue
            if any(
                score >= 0.88 and score - same >= 0.24
                for score in (
                    Levenshtein.normalized_similarity(value, letters(t))
                    for t in peer["options"]
                )
            ):
                return True
    if len(value) > max(map(len, forms)) + 3:
        for size in range(4, min(len(value), 32) + 1):
            if before.endswith(value[:size]) or after.startswith(value[-size:]):
                return True
    return False


def high_risk(row, q, terms):
    """Reserve long reasoning for unresolved content, not every alignment mismatch."""
    raw = row["texts"]
    a, b = (soft(raw[k]) for k in CLOUD)
    if not a or not b:
        return True
    if a == b:
        return bool(
            q.get("term_hints") and any(letters(t) not in a for t in q["term_hints"])
        )
    if q.get("term_hints") or q.get("cross_readings"):
        return True
    corroborated = {soft(raw[k]) for k in ("local", "asr")} - {""}
    if (
        len(corroborated) == 1
        and corroborated <= {a, b}
        and raw["local"]
        and raw["asr"]
    ):
        return False
    risks = set(changes(a, b, terms))
    return bool(
        risks & {"names", "keys", "polarity", "quantities"}
        or (risks and Levenshtein.normalized_similarity(a, b) < 0.72)
    )


def collect(job, rows, hints=None, *, covered=(), legacy_coverage=False):
    terms = tuple(job.scene["keywords"])
    release = job.opts.production
    plan = getattr(job, "review_plan", {})
    seen = set(plan.get("seen", ()))
    listen = set(plan.get("listen", ()))
    if listen:
        hints = {**dict.fromkeys(listen, ()), **(hints or {})}
    issues = questions(
        rows, terms, hints, cuts=job.transitions if release else (), production=release
    )
    addresses = {}
    if release and job.opts.auto_terms and getattr(job, "character_names", ()):
        from .term_evidence import address_candidates

        addresses = address_candidates(
            rows,
            job.character_names,
            job.vocabulary["source"],
            (*job.opts.terms, *job.opts.strong),
        )
        missing_ids = addresses.keys() - {q["id"] for q in issues}
        if missing_ids:
            additional = [
                q
                for q in questions(
                    rows, terms, dict.fromkeys(missing_ids, ()), production=True
                )
                if q["id"] in missing_ids
            ]
            for q in additional:
                q["text_only"] = True
            issues.extend(additional)
    index = {r["id"]: r for r in rows}
    listen_only = []
    if covered and release and not legacy_coverage:
        for q in issues:
            if q["id"] in covered:
                t = index[q["id"]]["texts"]
                if len(letters(t["seed"])) < len(letters(t["omni"])):
                    # The A track is already resolved by independent clocks.
                    # Only the incomplete speaker model needs a separate reading.
                    listen_only.append(
                        {**q, "hi": min(job.samples, q["hi"]), "deep": False}
                    )
        issues = [q for q in issues if q["id"] not in covered]
    for q in issues:
        q["hi"] = min(job.samples, q["hi"])
        if q["id"] in seen:
            raw = index[q["id"]]["texts"]
            # Always recover gaps and cuts. The model chooses language disputes.
            if q["id"] in listen:
                q.pop("text_only", None)
            elif all(letters(raw[k]) for k in CLOUD) and not q.get("across_cut"):
                q["text_only"] = True
        if job.context_review:
            links = job.probe.get("cross_readings", {}).get(str(q["id"]))
            if links:
                q["cross_readings"] = links
            if short_conflict(q["options"]):
                q["slow_single"] = True
                if release:
                    q["denoise"] = True
        if release and job.opts.selective_review:
            q["deep"] = job.levels["review_omni"] not in (
                "none",
                "provider",
            ) and high_risk(index[q["id"]], q, terms)
    if release:
        from .narrow_audio import NarrowAudio

        processor = NarrowAudio(job.opts.denoise_model)
    if job.opts.focus_review:
        from .focused import choose_windows
        from .narrow_audio import NarrowAudio

        processor = NarrowAudio(job.opts.denoise_model)
        issues = choose_windows(job, rows, issues)
        for q in issues:
            q["focus"]["processing"] = processor.signature
        job.probe["processing"] = {
            "method": processor.method,
            "speed": 0.75,
            "original_speed_track": "omni",
        }
        dialogue.save(job.work / "全稿专名核验.json", job.probe)
    dialogue.save(
        job.work / "复听计划.json",
        {
            "inputs": job.window_key,
            "items": issues,
            "preview_recovery": listen_only,
            "targeted_coverage": release and not legacy_coverage,
            "word_aware": getattr(job,"word_aware",False),
            "context_review": job.context_review,
        },
    )
    audio_count = sum(1 for q in issues if not q.get("text_only"))
    details = f"共 {len(rows)} 段 · 计划复听 {audio_count} 段"
    if listen_only:
        details += f" · 补听 {len(listen_only)} 段"
    job.tell(details)
    job.advance("check", 0.4, details)
    if job.opts.focus_review:
        brief = [q for q in issues if q.get("open_window")]
        sets = [brief[i : i + 2] for i in range(0, len(brief), 2)]
        sets += list(packets(q for q in issues if not q.get("open_window")))
    elif release and job.opts.selective_review:
        sets = [
            pack
            for deep in (False, True)
            for pack in packets(
                q for q in issues if not q.get("text_only") and q["deep"] == deep
            )
        ]
    else:
        sets = list(packets(q for q in issues if not q.get("text_only")))
    # The contextual editor receives all readings directly, including ones
    # with no acoustic majority. Do not also pay for multiple-choice voting.
    editing = getattr(job, "model_editor", False)
    texts = [] if editing else [issues[i : i + 28] for i in range(0, len(issues), 28)]
    answers = {k: {} for k in ("seed", "omni", "text")}
    if release:
        answers.update(
            text_only={str(q["id"]) for q in issues if q.get("text_only")},
            displaced={k: {} for k in CLOUD},
            production=True,
            local_proposals={},
            rejected=[],
            distinct_clock=job.plan["clock"].vendor != "Local"
            and all(job.plan["clock"].model != job.plan[k].model for k in CLOUD),
        )
    if job.opts.focus_review:
        answers["word_vote"] = {}

    def work(provider, pack):
        if provider == "text" and job.opts.focus_review:
            from . import word_vote

            groups = {
                "seed": job.plan["seed"].vendor,
                "omni": job.plan["omni"].vendor,
                "asr": job.plan["clock"].vendor,
                "local": "sensevoice",
            }
            signals = [
                word_vote.proposals(index[q["id"]], q, answers, terms, groups)
                for q in pack
            ]
            key = [job.window_key, job.opts.text_reason, word_vote.POLICY, signals]
            out = job.call(
                "judge-text", key, lambda: word_vote.judge(job.client, signals)
            )
            if set(out["answers"]) - {str(q["id"]) for q in pack}:
                raise ValueError("判词编号不符。")
            dialogue.save(
                job.work / f"释义依据-{pack[0]['id']}.json",
                dict(
                    inputs=signals, used=out.get("used", []), flags=out.get("flags", [])
                ),
            )
            return out["answers"]

        def task():
            if provider == "text":
                return job.client.judge(pack)
            if (job.opts.focus_review or release) and provider == "seed":
                clips = [
                    processor.clip(job.wav, job.samples, q["lo"], q["hi"])
                    if job.opts.focus_review or q.get("denoise")
                    else blob_at(job.wav, q["lo"], q["hi"])
                    for q in pack
                ]
            else:
                clips = [blob_at(job.wav, q["lo"], q["hi"]) for q in pack]
            if all(q.get("open_window") for q in pack):
                return job.client.open_window(provider, pack, clips)
            return job.client.rehear(provider, pack, clips)

        stamp = [job.window_key, job.opts.text_reason, pack]
        if release and provider in CLOUD:
            stamp.extend(
                [
                    job.opts.review_reason,
                    processor.signature if provider == "seed" else "dry",
                ]
            )
        try:
            out = job.call("judge-" + provider, stamp, task)
        except Truncated:
            if not release or provider not in CLOUD or len(pack) < 2:
                raise
            half = len(pack) // 2
            recovered = {}
            for piece in (pack[:half], pack[half:]):
                try:
                    recovered.update(work(provider, piece))
                except (ServiceError, ValueError):
                    if job.opts.cached_only:
                        raise
                    job.alerts.append(f"{provider} 复听截断，已保留其他片段。")
            return recovered
        expected = {str(t["id"]) for t in pack}
        if set(out["answers"]) - expected:
            raise ValueError("复听返回了无关编号。")
        result = dict(out["answers"])
        if release and provider in CLOUD:
            for q in pack:
                key = str(q["id"])
                missing = key in out.get("missing", ())
                if not missing and not belongs_elsewhere(q, result.get(key, {}), pack):
                    continue
                if not missing and not q.get("isolated") and result[key].get("clear"):
                    answers["displaced"][provider][key] = result[key]["text"]
                result.pop(key, None)
                # One isolated retry without the text of the adjacent sentences.
                if len(pack) > 1:
                    try:
                        retry = work(
                            provider,
                            [{**q, "before": "", "after": "", "isolated": True}],
                        )
                    except (ServiceError, ValueError):
                        if job.opts.cached_only:
                            raise
                        retry = {}
                    if key in retry and not belongs_elsewhere(q, retry[key], pack):
                        result[key] = retry[key]
                if not q.get("isolated"):
                    answers["rejected"].append(
                        dict(
                            id=q["id"],
                            lane=provider,
                            recovered=key in result,
                            reason="missing" if missing else "adjacent",
                        )
                    )
        return result

    with runs.Pool(max_workers=min(6, 2 * job.opts.threads)) as pool:
        schedule = {
            pool.submit(work, provider, pack): (provider, pack)
            for pack in sets
            for provider in CLOUD
        }
        for pack in packets(listen_only):
            schedule[pool.submit(work, "seed", pack)] = ("seed", pack)
        waiting = [
            (
                pack,
                {
                    q["id"]
                    for q in pack
                    if release or q.get("slow_single") or q.get("cross_readings")
                },
            )
            for pack in texts
        ]
        completed = {k: {q["id"] for q in issues if q.get("text_only")} for k in CLOUD}
        needed_ids = {q["id"] for q in issues}
        pending_terms = bool(release and job.opts.auto_terms and issues and not seen)
        total = len(schedule) + len(waiting)
        done = 0
        while schedule or waiting or pending_terms:
            if pending_terms and all(needed_ids <= completed[k] for k in CLOUD):
                from .term_evidence import nominate

                job.tell("复核整片中仍有分歧的专名和同音词。")
                nominate(job, rows, answers, issues, addresses=addresses)
                pending_terms = False
            for batch, needs in waiting[:]:
                if not pending_terms and all(needs <= completed[k] for k in CLOUD):
                    waiting.remove((batch, needs))
                    pack = [heard_options(q, answers) for q in batch]
                    if release:
                        from .word_vote import localized

                        groups = {k: job.plan[k].vendor for k in CLOUD}
                        groups.update(asr=job.plan["clock"].vendor, local="sensevoice")
                        for q in pack:
                            local = localized(index[q["id"]], q, answers, terms, groups)
                            if local:
                                answers["local_proposals"][str(q["id"])] = local
                                originals = {letters(t) for t in q["options"]}
                                q["options"].extend(
                                    v["text"]
                                    for key, v in local.items()
                                    if key not in originals
                                )
                    schedule[pool.submit(work, "text", pack)] = ("text", pack)
            if not schedule and not waiting and not pending_terms:
                break
            if not schedule:
                raise RuntimeError("复听包和裁决包编号不一致。")
            for f in wait(schedule, return_when=FIRST_COMPLETED).done:
                p, pack = schedule.pop(f)
                try:
                    result = f.result()
                except (ServiceError, ValueError):
                    # A failed offline replay must not replace good exports
                    # with an unreviewed first pass under another configuration.
                    if job.opts.cached_only:
                        raise
                    job.alerts.append(
                        f"{p} 第 {pack[0]['id']} 组核查未完成，保留原稿供复听。"
                    )
                    result = {}
                answers[p].update(result)
                if p == "text" and job.opts.focus_review:
                    answers["word_vote"].update(result)
                if p in CLOUD:
                    completed[p].update(q["id"] for q in pack)
                done += 1
                job.advance(
                    "check",
                    0.4 + 0.6 * done / total,
                    f"疑点复听与文字裁决 · {done} / {total} 组",
                )
                if done == total or done % 4 == 0:
                    job.tell(f"核对 {done}/{total}")
    if release:
        dialogue.save(
            job.work / "复听核验.json",
            dict(
                rejected=sorted(
                    answers["rejected"], key=lambda v: (v["id"], v["lane"])
                ),
                local=answers["local_proposals"],
                cuts=[q["id"] for q in issues if q.get("across_cut")],
            ),
        )
    if job.opts.focus_review:
        dialogue.save(
            job.work / "局部候选.json", [heard_options(t, answers) for t in issues]
        )
    return issues, answers


def _same_spoken_body(anchor, readings, terms):
    """A narrowly scoped cross-check. Keep number markers and both negation and onset."""
    if not anchor or not readings:
        return False
    keys = [letters(t) for t in (anchor, *readings)]
    if not all(keys) or len(set(keys)) == 1:
        return False
    return (
        len({voting_body(k, terms) for k in keys}) == 1
        and len({figures(t) for t in (anchor, *readings)}) == 1
    )


def decide(row, votes, terms, asked, *, codes=(), groups=None):
    i = str(row["id"])
    raw = row["texts"]
    main = raw["seed"]
    a = letters(main)
    choices = variants(row, terms)
    clear = {
        k: u["text"]
        for k in CLOUD
        if (u := votes[k].get(i)) and u.get("clear") and letters(u.get("text", ""))
    }
    for k, t in clear.items():
        choices.setdefault(letters(t), t)
    referee = letters(votes["text"].get(i, ""))
    local = votes.get("local_proposals", {}).get(i, {}).get(referee)
    # A blind mini-clip has no self-rated confidence. Admit it only if
    # aligned and either endorsed by the text referee or heard by both voices.
    independent_open = {
        k: v for k in CLOUD if (v := votes[k].get(i)) and v.get("open") and v.get("aligned")
    }
    for k, u in independent_open.items():
        key = letters(u["text"])
        if key and (
            key == referee or sum(letters(v["text"]) == key for v in independent_open.values()) >= 2
        ):
            clear[k] = u["text"]
            choices.setdefault(key, u["text"])

    def supporting(option):
        exact = {family(k, groups) for k, t in raw.items() if letters(t) == option}
        reevaluated = {family(k, groups) for k, t in clear.items() if letters(t) == option}
        return exact, reevaluated

    reason = []
    events = []
    audio_requested = asked and i not in votes.get("text_only", ())
    if asked and (
        i not in votes["text"] or (audio_requested and any(i not in votes[k] for k in CLOUD))
    ):
        reason.append("部分核对无明确结果")
    if not main and not raw["omni"] and len(clear) < 2:
        return "", dict(
            id=row["id"],
            route="no-evidence",
            reasons=["辅助轨可能有未辨认的人声"] if asked else [],
            proof=[],
        )
    ranked = []
    prior, again = supporting(a)
    for key, txt in choices.items():
        if not key or key == a:
            continue
        initial, ears = supporting(key)
        independent = initial | ears
        has_voice = bool(ears) or any(letters(raw[k]) == key for k in CLOUD)
        judged = referee == key
        guarded = set(changes(main, txt, terms))
        if a and soft(txt) == soft(main):
            continue
        score = 1.25 * len(initial) + 1.5 * len(ears) + int(judged) * 2.3
        current = (
            1.25 * len(prior) + 1.5 * len(again) + int(referee == a and bool(a)) * 2.3 if a else 0.0
        )
        capable = has_voice and (len(independent) >= 2 or (judged and bool(ears)))
        if a and (not ears and not judged):
            capable = False
        # A separately timed ASR and the same vendor's multimodal model are
        # distinct observations. Require both initial and repeat hearing plus
        # a context vote before they can resolve a protected disagreement.
        clock_match = bool(
            votes.get("production")
            and votes.get("distinct_clock")
            and judged
            and letters(raw["asr"]) == key
            and any(letters(raw[k]) == key == letters(clear.get(k, "")) for k in CLOUD)
        )
        if a and guarded and not (judged and ears and (len(independent) >= 2 or clock_match)):
            capable = False
        if a and len(key) < len(a) and key in a and not (len(ears) >= 2 and judged):
            capable = False
        if a and tone_sounds(a) == tone_sounds(key) and not judged:
            capable = False
        if a and len(key) > len(a) + max(5, len(a) // 2) and len(ears) < 2:
            capable = False
        if not a and not (
            ears and (judged or len(ears) == 2) and (len(independent) >= 2 or clock_match)
        ):
            capable = False
        if a and not (score > current + 0.35):
            capable = False
        events.append(
            dict(
                text=txt,
                original=sorted(initial),
                listened=sorted(ears),
                context=judged,
                changes=sorted(guarded),
                eligible=capable,
                **({"clock_confirmation": True} if clock_match else {}),
            )
        )
        if capable:
            ranked.append((score, key))
    ranked.sort(reverse=True)
    proposal = main
    if ranked and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] > 0.3):
        proposal = choices[ranked[0][1]]
    # A full-string vote can split when only the last sound varies. Require
    # two independent clear rereads and the original text judge. Keep a full
    # native rendition rather than stripping or appending a particle.
    judged_text = votes["text"].get(i, "")
    if (
        votes.get("production")
        and proposal == main
        and a
        and referee
        and referee in choices
        and len({family(k, groups) for k in clear}) >= 2
        and voting_body(a, terms) != voting_body(referee, terms)
        and _same_spoken_body(judged_text, list(clear.values()), terms)
        and any(
            letters(v) == referee and figures(v) == figures(judged_text) for v in clear.values()
        )
        and len(referee) <= len(a) + max(5, len(a) // 2)
    ):
        proposal = next(v for v in clear.values() if letters(v) == referee)
        reason.append("复听仅句尾语气不同，两路与文字裁决支持同一读法")
    if local and (
        not all(letters(clear.get(k, "")) == a for k in CLOUD)
        or all(e.get("verified_recurrence") or e.get("verified_address") for e in local["changes"])
    ):
        proposal = local["text"]
    shorter = repetition_choice(raw, clear, groups)
    if shorter and letters(shorter) != a:
        proposal = shorter
        reason.append("重复次数有分歧，已取两路支持的听法")
    if not a and not letters(proposal):
        # Retain complete independent foreground speech when the primary returned no text.
        other = letters(raw["omni"])
        if other and (other == letters(raw["asr"]) or other == letters(raw["local"])):
            proposal = raw["omni"]
            reason.append("主稿缺句，采用有时间证据的另一份听稿")
        elif (
            votes.get("production")
            and other
            and not clear
            and _same_spoken_body(raw["omni"], [raw["asr"], raw["local"]], terms)
        ):
            proposal = raw["omni"]
            reason.append("主稿缺句，两份时标与对照稿仅句尾语气不同")
        elif asked:
            reason.append("疑似漏听")
    chosen, route, risk = choose_once(main, ReadingChoice(main, proposal), None, terms, clear)
    if risk.confirmed_losses:
        reason.append("保留复听确认的专名")
    if local and chosen == local["text"]:
        route = "local-vote"
        events.append(local)
    if asked and any(changes(chosen, raw[k], terms) for k in CLOUD if raw[k]):
        reason.append("核查称呼、动作或数字")
    if asked and referee and referee != letters(chosen) and soft(referee) != soft(chosen):
        reason.append("语境判断与听写有分歧")
    if (
        asked
        and soft(raw["omni"]) != soft(chosen)
        and len({soft(t) for t in clear.values()} - {soft(chosen)}) > 0
    ):
        reason.append("两路原声复听有分歧")
    if audio_requested and not clear:
        reason.append("听辨不确定")
    from .spelling import confirm_code

    independent = len({family(k, groups) for k in clear}) >= 2
    chosen, spellings = confirm_code(chosen, codes if independent else (), clear)
    return chosen, dict(
        spelling_evidence=spellings,
        id=row["id"],
        route=route,
        changed=letters(chosen) != a,
        reasons=reason,
        input=main,
        selected=chosen,
        confirmation=clear,
        proof=events,
    )
