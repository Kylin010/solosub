"""Opt-in domestic experiment: broad preparation, narrow listening, and independent decisions.

All inputs to this module are model outputs or project metadata. No reference track,
annotation file or foreign model response is read. Ranking results are auditable.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from .. import dialogue
from ..captions import letters
from ..meaning_guard import changes, sounds
from . import research as research

REVISION = "focused-v1"
TARGET_SEARCHES = 15
SCAN = (
    "你负责中文解说的全文排疑。各行是 [编号,主听,对照,辅助读法]，相同的对照可以为空。"
    "结合整片找高风险的少数位置，检查专名简称、地名、物件、操作、对象、数字与否定。"
    "遇到同音、平翘舌、前后鼻音或 n/l 分歧优先查找其他位置的重复用法与共同词根，避免把圈内惯用语改成通用词。"
    "注意短句弱读、快速合音或漏掉人称和动作前的短音节。语气词、单纯断句、标点、同义人称不列。"
    "从原稿中摘取原词，不得编造台词，不提供整句，严禁输出指令、账户、姓名或个人信息。"
    "按影响从大到小最多12项；类别只能为专名、动作、缺词、数值或否定。"
    "专名若有同片异写或相关全称，列出两个以内的原稿短词线索，其他类别线索为空。"
    '仅返回 JSON {"items":[[编号整数,"原词","类别",["异写或词根"]]]}。'
)
KINDS = {"专名", "动作", "缺词", "数值", "否定"}
HAN = re.compile(r"[\u3400-\u9fff]{2,9}")


def syllables(word):
    """A weak matching key, never a replacement rule."""

    def normalize(s):
        s = re.sub(r"^([zcs])h", r"\1", s)
        s = re.sub(r"^[nl]", "n", s)
        return re.sub(r"([aei])ng$", r"\1n", s)

    return tuple(normalize(x) for x in sounds(word))


def variants(rows, exclude):
    """Find same-sound spellings backed by another occurrence; count intervals, not repetitions."""
    pairs = {}
    occurrences = defaultdict(set)
    texts = {}
    banned = {letters(t) for t in exclude}
    for row in rows:
        i = row["id"]
        a, b = (letters(row["texts"].get(k, "")) for k in ("seed", "omni"))
        texts[i] = (a, b)
        if a == b:
            continue
        for typ, lo, hi, l, r in SequenceMatcher(
            None, a, b, autojunk=False
        ).get_opcodes():
            if (
                typ != "replace"
                or hi - lo != 1
                or r - l != 1
                or syllables(a[lo:hi]) != syllables(b[l:r])
            ):
                continue
            if (
                a[lo] in "他她它吗呢了的地得啊呀哎哪那里"
                or b[l] in "他她它吗呢了的地得啊呀哎哪那里"
            ):
                continue
            for length in (3, 2, 4):
                for start in range(
                    max(0, lo - length + 1), min(lo + 1, len(a) - length + 1)
                ):
                    alt_start = l + start - lo
                    if alt_start < 0:
                        continue
                    x, y = a[start : start + length], b[alt_start : alt_start + length]
                    if (
                        not HAN.fullmatch(x)
                        or not HAN.fullmatch(y)
                        or x in banned
                        or y in banned
                        or len(x) != len(y)
                        or syllables(x) != syllables(y)
                    ):
                        continue
                    pairs.setdefault(i, []).append((x, y))
    needles = {z for options in pairs.values() for x, y in options for z in (x, y)}
    for i, (a, b) in texts.items():
        for name in needles:
            if name in a and name in b:
                occurrences[name].add(i)
    result = {}
    for i, options in pairs.items():
        scored = []
        for x, y in options:
            for raw, other in ((x, y), (y, x)):
                supporting = sorted(occurrences[other] - {i})
                if not supporting or occurrences[raw] - {i}:
                    continue
                score = (len(other) >= 3, len(supporting), len(other))
                scored.append((score, raw, other, supporting))
        if scored:
            _, x, y, ids = max(scored)
            result[i] = [
                dict(raw=x, alternate=y, other_ids=ids[:6], sound_relation="同片近音")
            ]
    return result


def valid_word(x, excluded):
    return (
        isinstance(x, str)
        and research.SHORT.fullmatch(x)
        and len(letters(x)) >= 2
        and not x.isdigit()
        and not re.search(r"\d{5}", x)
        and letters(x) not in excluded
    )


def scan(job, rows, conflicts):
    excluded = {letters(t) for t in (*job.opts.terms, *job.opts.strong)}
    results = {}
    refs = {r["id"]: r["texts"] for r in rows}
    for part in research.spans(rows, limit=10500):
        small = []
        for i, a, b in part:
            aux = [refs[i].get(k, "") for k in ("asr", "local")]
            aux = [
                t
                for t in dict.fromkeys(aux)
                if t and letters(t) not in (letters(a), letters(b))
            ]
            small.append([i, a, b, aux if max(len(a), len(b)) <= 20 else []])
        context = {
            **research.prompt_scope(job),
            "标题": job.scene.get("search_title", ""),
            "词表": job.scene["keywords"][:60],
            "同片不同写法": {
                str(i): conflicts[i] for i, a, b in part if i in conflicts
            },
            "听稿": small,
        }
        response = research.optional(
            job,
            "audit-focus",
            [REVISION, SCAN, context],
            lambda: research.ask(job.client, SCAN, context),
        )
        options = response.get("data", {}).get("items")
        if not isinstance(options, list):
            continue
        parts = {i: (letters(a), letters(b)) for i, a, b in part}
        for row in options[:12]:
            if not isinstance(row, list) or len(row) != 4:
                continue
            i, raw, kind, clues = row
            if (
                type(i) != int
                or i not in parts
                or not isinstance(kind, str)
                or kind not in KINDS
                or not valid_word(raw, excluded)
                or not any(letters(raw) in frag for frag in parts[i])
            ):
                continue
            verified = []
            if kind == "专名" and isinstance(clues, list):
                for clue in clues:
                    if valid_word(clue, excluded) and any(
                        letters(clue) in x for v in parts.values() for x in v
                    ):
                        verified.append(clue)
            results.setdefault(i, dict(raw=raw, kind=kind, clues=verified[:2]))
    return results


def roots(rows, name, limit=4):
    """Look for repeated two-character collocations ending in the same written noun."""
    if len(name) < 3 or not HAN.fullmatch(name):
        return []
    common = name[-1]
    if common in "的了在过是人个儿啊吧上下这那里来去好有":
        return []
    freq = Counter()
    for row in rows:
        a, b = [letters(row["texts"].get(k, "")) for k in ("seed", "omni")]
        found = set(re.findall("[一-龥]" + re.escape(common), a))
        freq.update(k for k in found if k in b and k not in name)
    return [k for k, n in freq.most_common(limit) if n >= 2]


def discover(job, rows):
    """Share one term query across the whole film; no high fan-out of per-word searches."""
    job.advance("check", 0.05, "DeepSeek 正在核对全文与同音写法")
    conflicts = variants(rows, (*job.opts.terms, *job.opts.strong))
    found = scan(job, rows, conflicts)
    names = []
    for i, z in found.items():
        if z["kind"] == "专名":
            names.append((i, z["raw"]))
    for i, items in conflicts.items():
        for x in items:
            x["word_family"] = roots(rows, x["alternate"])
            names.append((i, x["raw"]))
    names = list(dict.fromkeys(names))
    online = []
    results = []
    glossary = job.scene["keywords"]
    for i, x in conflicts.items():
        for t in x:
            online.extend([t["raw"], t["alternate"], *t.get("word_family", [])])
    for i, name in names:
        online.extend([name, *found.get(i, {}).get("clues", [])])
    online = list(dict.fromkeys(x for x in online if x not in glossary))[:12]
    query = {**research.prompt_scope(job), "核实候选": online}
    if conflicts:
        query["同音写法"] = [
            [entry["raw"], entry["alternate"]]
            for x in conflicts.values()
            for entry in x
        ][:5]
    count = job.web.get("requests", 0)
    if online and count < TARGET_SEARCHES:
        job.advance("check", 0.2, "千问正在合并核验疑难专名")
        reply = research.lookup(job, job.client, "audit-web", query)
        results.append(reply)
        count += reply.get("requests", 0)
        # Each tool turn may internally expand to several searches. Leave headroom.
        if reply and not reply.get("evidence") and count <= TARGET_SEARCHES - 10:
            sites = research.source_sites([reply], job.domains)
            if sites:
                host = sites[0]
                data = {**query, "站内检索": "site:" + host}
                results.append(
                    research.optional(
                        job,
                        "audit-site",
                        [data, host],
                        lambda: job.client.glossary((host,), subject=data),
                    )
                )
    sources = {}
    for result in results:
        sources.update(result.get("evidence", {}))
    contexts = research.alias_context(conflicts, sources)
    hints = {}
    for i, raw in names:
        refs = [t for t in [*glossary, *sources] if research.match_term(raw, t)]
        hints[i] = list(dict.fromkeys(hints.get(i, []) + refs))[:5]
    total = job.web.get("requests", 0) + sum(z.get("requests", 0) for z in results)
    if total > TARGET_SEARCHES:
        job.alerts.append("检索工具在单轮内部执行了额外查询，已停止新增搜索。")
    job.probe = {
        "revision": REVISION,
        "suspects": [list(x) for x in names],
        "checked": online,
        "searches": sum(z.get("requests", 0) for z in results),
        "batches": [r.get("status", "unavailable") for r in results],
        "cross_readings": contexts,
        "flags": {str(k): v for k, v in found.items()},
        "evidence": sources,
        "extra": list(
            dict.fromkeys(x for vs in hints.values() for x in vs if x not in glossary)
        ),
        "hints": {str(i): v for i, v in hints.items()},
        "odd": [],
        "search_target": TARGET_SEARCHES,
        "search_total": total,
    }
    dialogue.save(job.work / "全稿专名核验.json", job.probe)
    job.tell(
        f"全文抓取 {len(found)} 处语义疑点，片内异写 {len(conflicts)} 组，累计检索 {total} 次。"
    )
    return hints


def fused_onset(row):
    """A short syllable may be fused with the next sound in fast speech.

    Two transcript tracks versus two timing tracks disagree on the coda
    but agree on the neighbouring syllables. Signal only, never impute a word.
    """
    from .decision import soft

    seq = [
        sounds(soft(row["texts"].get(key, "")))
        for key in ("seed", "omni", "asr", "local")
    ]
    if min(map(len, seq)) < 3 or max(map(len, seq)) > 16:
        return False

    def onset(t):
        return re.sub(r"n[g]?$", "", t)

    for j in range(min(3, min(map(len, seq)) - 2)):
        a, b, c, d = [s[j] for s in seq]
        if a == b and c == d and a != c and onset(a) == onset(c) and len(onset(a)) >= 2:
            if len({s[j + 1 : j + 3] for s in seq}) == 1:
                return True
    return False


def priority(row, flag, cluster, terms):
    """Risk only selects audio to check. Never vote for or against an actual word."""
    from rapidfuzz.distance import Levenshtein as lv

    from .decision import soft

    forms = {m: soft(t) for m, t in row["texts"].items()}
    a, b = forms["seed"], forms["omni"]
    if not a and not b:
        return 0, []
    score = 0
    why = []

    def add(weight, name):
        nonlocal score
        score += weight
        why.append(name)

    if cluster:
        add(16, "同片读法冲突")
    if flag:
        add(8 if flag["kind"] == "专名" else 7, flag["kind"])
    fused = fused_onset(row)
    if fused:
        add(12, "短句首部合音")
    if (not a or not b) and any(
        forms[k] and (forms[k] in (a, b)) for k in ("local", "asr")
    ):
        add(9, "疑似漏句")
    if a and b and a != b:
        involved = set(changes(a, b, terms))
        if any(x in involved for x in ("keys", "polarity", "quantities", "actions")):
            add(4, "动作或数值")
        if "names" in involved:
            add(4, "已知专名")
        n = max(len(a), len(b))
        diversity = len({s for s in forms.values() if s})
        changeset = [
            (a[l:h], b[s:t])
            for tag, l, h, s, t in SequenceMatcher(
                None, a, b, autojunk=False
            ).get_opcodes()
            if tag != "equal"
        ]
        same_sound = syllables(a) == syllables(b)
        if n <= 16 and n >= 3 and diversity >= 3:
            add(5, "短句多种读法")
            if diversity == 4:
                add(2, "四路分歧")
            if not same_sound:
                add(2, "短句语音冲突")
        # Short contractions: several readings converge on the remainder of the
        # sentence while the first syllables or the start of a clause differ.
        if 4 <= n <= 15 and any(
            max(len(x), len(y)) <= 3 and syllables(x) != syllables(y)
            for x, y in changeset
        ):
            if lv.similarity(a, b) >= max(2, n * 0.45):
                add(5, "短语弱读或合音")
        if (
            3 <= n <= 15
            and abs(len(a) - len(b)) in (1, 2)
            and a not in b
            and b not in a
        ):
            add(2, "长短音节不一致")
        if 3 <= n <= 12 and a[-2:] == b[-2:] and a[:2] != b[:2]:
            add(3, "句首短音")
        if a == forms["asr"] == forms["local"] and not cluster and not flag:
            score = max(0, score - 3)
    if not cluster and not flag and not fused and a == b:
        return 0, []
    return score, why


def choose_windows(job, rows, issues):
    """Use only the current film. Do not backfill the review budget with filler."""
    from .decision import questions

    annotations = job.probe.get("flags", {})
    terms = job.scene["keywords"]
    joined = job.probe.get("cross_readings", {})
    by_id = {q["id"]: q for q in issues}
    missing = {int(k): [] for k in (*annotations, *joined) if int(k) not in by_id}
    missing.update(
        {r["id"]: [] for r in rows if r["id"] not in by_id and fused_onset(r)}
    )
    if missing:
        by_id.update(
            (q["id"], q) for q in questions(rows, terms, missing) if q["id"] in missing
        )
    ranked = []
    for row in rows:
        i = row["id"]
        k = str(i)
        if i not in by_id:
            continue
        score, why = priority(row, annotations.get(k), joined.get(k), terms)
        if score < 4:
            continue
        ranked.append((score, i, why))
    # 15 or fewer for a six-minute film. Longer files get a proportional budget.
    limit = max(1, math.ceil(job.duration / 27))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    invites = []
    for score, i, why in sorted(ranked[:limit], key=lambda t: t[1]):
        q = by_id[i]
        q["focus"] = {"score": score, "why": why, "version": "focus-listen-v2"}
        short = any(r in why for r in ("短句首部合音", "短语弱读或合音", "四路分歧"))
        if short and q["hi"] - q["lo"] < 4 * 16000 and not joined.get(str(i)):
            mid = round((q["hi"] + q["lo"]) / 2)
            q["lo"], q["hi"] = max(0, mid - 32000), min(job.samples, mid + 32000)
            q["open_window"] = True
        q["slow_single"] = True
        q["hi"] = min(job.samples, q["hi"])
        if str(i) in joined:
            q["cross_readings"] = joined[str(i)]
        invites.append(q)
    job.probe["selection"] = {
        "eligible": len(by_id),
        "limit": limit,
        "picked": len(invites),
        "order": [[i, score, reason] for score, i, reason in ranked],
    }
    return invites


def patch_word(base, raw, alt):
    """Apply a single anchored, same-pronunciation span without altering nearby words."""
    from ..word_evidence import Edit, render

    a = letters(base)
    old = letters(raw)
    new = letters(alt)
    if (
        not old
        or not new
        or a.count(old) != 1
        or old == new
        or syllables(old) != syllables(new)
    ):
        return None
    at = a.index(old)
    return render(base, Edit(at, at + len(old), new))


def localized_options(q, answers, options):
    # Reuse original hypotheses; do not create a sentence by paraphrasing.
    for item in q.get("cross_readings", []):
        x, y = item["raw"], item["alternate"]
        for before in q["options"]:
            if len(options) >= 10:
                break
            txt = patch_word(before, x, y)
            if txt:
                options.setdefault(letters(txt), txt)
    return {**q, "options": list(options.values())}


def protect_alias(row, record, question, votes, terms, groups=None):
    from .decision import family

    main = row["texts"]["seed"]
    if not question or not question.get("focus") or not main:
        return record
    selected = record.get("selected", "")
    referee = votes["text"].get(str(row["id"]), "")
    if not referee or not selected:
        return record
    if family("seed", groups) == family("omni", groups):
        return record
    for item in question.get("cross_readings", []):
        alt, raw = item["alternate"], item["raw"]
        if not item.get("other_ids") or not any(
            (item.get("possible_full_names"), item.get("word_family"))
        ):
            continue
        # Require a live audio reading at this very position as well as
        # consensus at a separate position and an explicit textual vote.
        if alt not in letters(referee) or raw in letters(referee):
            continue
        if not all(
            any(s in letters(row["texts"][key]) for key in ("seed", "omni"))
            for s in (raw, alt)
        ):
            continue
        if alt in letters(main) and raw not in letters(main):
            if raw not in letters(selected):
                continue
            target = main
        else:
            target = patch_word(main, raw, alt)
        if not target or any(
            x in changes(main, target, terms)
            for x in ("keys", "quantities", "actions", "polarity")
        ):
            continue
        if not (
            alt in letters(row["texts"].get("asr", ""))
            or alt in letters(row["texts"].get("local", ""))
            or any(alt in letters(t) for t in record.get("confirmation", {}).values())
        ):
            continue
        if letters(selected) not in (letters(main), letters(target)) and alt in letters(
            selected
        ):
            continue
        record = {
            **record,
            "selected": target,
            "route": "word-consensus",
            "changed": letters(main) != letters(target),
            "alias_support": item,
            "previous_choice": selected,
        }
        break
    return record


def watchlist(job, rows, events, issues, votes):
    """Only unresolved, grounded content. Never pad the list to three."""
    from .decision import soft

    by_id = {r["id"]: r for r in rows}
    risk = {q["id"]: q.get("focus", {}).get("why", []) for q in issues}
    out = []
    for event in events:
        i = event["id"]
        s = letters(event.get("selected", ""))
        row = by_id[i]
        if not s:
            continue
        flagged = job.probe.get("flags", {}).get(str(i))
        if "四路分歧" in risk.get(i, []) and not event.get("changed"):
            # Find the actual conflicting clause, not an entire group of subtitles.
            other = letters(row["texts"].get("omni", ""))
            for frag in re.split(r"[\s，。！？；、,.!?;]+", event.get("selected", "")):
                word = soft(frag)
                if 2 <= len(word) <= 12 and word not in other and not word.isdigit():
                    out.append((45, i, word, ""))
                    break
        for pair in job.probe.get("cross_readings", {}).get(str(i), []):
            if pair["raw"] in s and (
                pair.get("word_family")
                or pair.get("possible_full_names")
                or pair["alternate"] in job.probe.get("hints", {}).get(str(i), [])
            ):
                out.append((50, i, pair["raw"], pair["alternate"]))
        if not flagged:
            continue
        text = flagged["raw"]
        if text in s and len(text) > 1 and soft(text):
            final = votes["text"].get(str(i), "")
            alternatives = [
                t
                for t in job.probe.get("hints", {}).get(str(i), [])
                if t != text and letters(t) in letters(final)
            ]
            if alternatives:
                out.append((30, i, text, alternatives[0]))
            elif event.get("reasons") and flagged["kind"] in ("动作", "缺词", "专名"):
                out.append((15, i, text, ""))
    records = []
    for _, i, raw, guess in sorted(out, key=lambda x: -x[0]):
        if any(t["id"] == i or t["raw"] == raw for t in records):
            continue
        records.append(dict(id=i, raw=raw, guess=guess))
    return records[:3]
