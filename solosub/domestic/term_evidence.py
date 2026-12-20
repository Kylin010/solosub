"""Bring corroborated spellings back to the existing vote. No automatic substitution."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
import json
import re

from rapidfuzz.distance import Levenshtein as Lev

from .. import dialogue, webcheck
from ..captions import letters
from ..meaning_guard import changes, sounds, tone_sounds
from ..word_evidence import Edit, render

HAN = re.compile(r"[\u3400-\u9fff]{2,8}")
CONTEXT = re.compile(
    r"产线|区域|据点|装置|路线|地图|站点|基地|任务|装备|道具|技能|套装|武器|角色|模式|机器|材料|蓝图|部件"
)


def catalog(job, *, publish=False):
    """Share only sourced vocabulary across parts of one identifiable upload."""
    pool = dict(job.prep.get("candidates", {}))
    pool.update(job.probe.get("evidence", {}))
    pool.update(job.probe.get("post_listen", {}).get("sources", {}))
    for item in job.probe.get("odd", ()):
        pool.update(item.get("sources", {}))

    def clean(data):
        return {
            name: host
            for name, host in data.items()
            if isinstance(name, str)
            and webcheck.TERM.fullmatch(name)
            and isinstance(host, str)
            and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host)
            and not webcheck.belongs(host, webcheck.BLOCKED)
            and (not job.domains or webcheck.belongs(host, job.domains))
        }

    pool = clean(pool)
    identity = re.search(
        r"(?<![a-zA-Z0-9])BV[a-zA-Z0-9]{10}(?![a-zA-Z0-9])", job.path.stem
    )
    identity = identity or re.fullmatch(r"BV[a-zA-Z0-9]{10}", job.path.parent.name)
    if not identity or not job.opts.game_library or not job.opts.web:
        return pool
    directory = (
        job.root.parent / ".solosub-terms" / dialogue.signature(identity[0])[:20]
    )
    try:
        if publish and pool and not job.opts.cached_only:
            directory.mkdir(parents=True, exist_ok=True)
            dialogue.save(directory / (job.identity[:24] + ".json"), pool)
        if publish:
            return pool
        for f in sorted(directory.glob("*.json")):
            if f.stem == job.identity[:24] or f.is_symlink():
                continue
            if f.stat().st_size <= 64000:
                entry = json.loads(f.read_text("utf8"))
                if isinstance(entry, dict):
                    for word, host in clean(entry).items():
                        pool.setdefault(word, host)
    except (ValueError, OSError):
        job.alerts.append("分集候选词库不可用，仅使用本片资料。")
    return pool


def distance(a, b):
    if len(a) != len(b):
        return 99
    return sum(Lev.distance(x, y) for x, y in zip(sounds(a), sounds(b)))


def conflicts(rows, answers, suspects):
    """Use a doubtful hearing to nominate a term, never as a deciding voice."""
    cases = []
    for row in rows:
        i = row["id"]
        base = letters(row["texts"]["seed"])
        if not base:
            continue
        readings = dict(row["texts"])
        uncertain = set()
        for role in ("seed", "omni"):
            r = answers[role].get(str(i), {})
            if r.get("text"):
                readings["review_" + role] = r["text"]
                if not r.get("clear"):
                    uncertain.add("review_" + role)
        aligned = {}
        spans = set()
        for lane, t in readings.items():
            other = letters(t)
            if not other or Lev.normalized_similarity(base, other) < 0.52:
                continue
            columns = {}
            for op, a, b, c, d in Lev.opcodes(base, other):
                if b - a != d - c:
                    continue
                columns.update(zip(range(a, b), other[c:d]))
                if op == "replace" and 1 <= b - a <= 8:
                    if b - a == 1:
                        if a > 0:
                            spans.add((a - 1, b))
                        if b < len(base):
                            spans.add((a, b + 1))
                    else:
                        spans.add((a, b))
            aligned[lane] = columns
        for a, b in sorted(spans):
            original = base[a:b]
            if not HAN.fullmatch(original):
                continue
            versions = {
                k: "".join(v.get(j, "") for j in range(a, b))
                for k, v in aligned.items()
            }
            versions = {
                k: v
                for k, v in versions.items()
                if HAN.fullmatch(v) and distance(original, v) <= 1
            }
            if versions.get("omni", original) == original:
                continue
            hint = CONTEXT.match(base[b:])
            targeted = any(
                word.startswith(v) for word in suspects for v in versions.values()
            )
            cases.append(
                dict(
                    id=i,
                    start=a,
                    stop=b,
                    raw=original,
                    versions=versions,
                    weak=sorted(uncertain & versions.keys()),
                    suffix=hint[0] if hint else "",
                    targeted=targeted,
                )
            )
    return cases


def evidence(case, sources, known):
    """Require context, a verified spelling and compatible speech at this position."""
    raw = case["raw"]
    if raw in known or raw in sources:
        return {}
    versions = case["versions"]
    names = {t: sources.get(t, "项目词表") for t in known if HAN.fullmatch(t)}
    names.update({t: host for t, host in sources.items() if HAN.fullmatch(t)})
    for variant in set(versions.values()):
        for term, host in sources.items():
            if (
                term.endswith(variant) or term == variant + case["suffix"]
            ) and variant != raw:
                names.setdefault(variant, host)
    matches = {}
    for word, source in names.items():
        if word == raw or distance(raw, word) > 1:
            continue
        heard = {
            k
            for k, v in versions.items()
            if sounds(v) == sounds(word) and k not in case["weak"]
        }
        families = {k.removeprefix("review_") for k in heard}
        if len(families) < 2 or not (families & {"seed", "omni"}):
            continue
        if word not in versions.values() and not (case["suffix"] or case["repeated"]):
            continue
        matches[word] = dict(source=source, heard=sorted(heard))
    return matches


def address_candidates(rows, names, source, protected=(), answers=None):
    """Nominate unique homophones in name slots. Agreement is not proof of spelling."""
    by_sound = defaultdict(set)
    for name in names:
        if isinstance(name, str) and HAN.fullmatch(name) and len(name) <= 6:
            by_sound[tone_sounds(name)].add(name)
    if not by_sound:
        return {}
    locked = {letters(t) for t in protected}
    hits = defaultdict(lambda: defaultdict(set))
    corroboration = {}
    strong = set()
    sizes = sorted({len(k) for k in by_sound}, reverse=True)
    for row in rows:
        i = row["id"]
        original = row["texts"]["seed"]
        primary, peer = (letters(row["texts"][k]) for k in ("seed", "omni"))
        reread = (answers or {}).get("omni", {}).get(str(i), {})
        confirmed = letters(reread.get("text", "")) if reread.get("clear") else ""
        # Retain punctuation boundaries as evidence for an isolated vocative.
        boundaries = {0}
        offset = 0
        for ch in original:
            offset += len(letters(ch))
            if ch in "，。！？、…：,.!?:":
                boundaries.add(offset)
        slots = [
            (m.start(), m[0], False)
            for m in re.finditer(
                r"你(?:别|不要|闭嘴|怎么|快|能不能|说|好|给我|先|在|又|是不是|等|干嘛|过来|出来|去)",
                primary,
            )
        ]
        slots.extend(
            (m.end(), m[0], True)
            for m in re.finditer(
                r"(?:干员|角色|英雄|抽到|招募到|召唤出|部署了|派出|选了|抽出)(?:了|个|一个)?",
                primary,
            )
        )
        for at, marker, prefix in slots:
            for size in sizes:
                start = at if prefix else at - size
                if start < 0 or start + size > len(primary):
                    continue
                raw = primary[start : start + size]
                if not HAN.fullmatch(raw) or raw in locked:
                    continue
                phrase = marker + raw if prefix else raw + marker
                if phrase not in peer and phrase not in confirmed:
                    continue
                choices = by_sound.get(tone_sounds(raw), ())
                if len(choices) != 1 or raw in choices:
                    continue
                name = next(iter(choices))
                direct = (
                    prefix
                    or start in boundaries
                    or primary[:start].endswith(("哎", "诶", "喂", "欸", "啊"))
                )
                if not direct and at in boundaries:
                    # Descriptive phrase ending before a new subject, not a vocative.
                    continue
                if direct:
                    strong.add((raw, name))
                changes_here = hits[raw, name][i]
                corroboration[i, raw] = "omni" if phrase in peer else "review_omni"
                while start >= 0 and primary[start : start + size] == raw:
                    changes_here.add(start)
                    if prefix:
                        break
                    start -= size
                break
    result = defaultdict(list)
    for (raw, name), by_id in hits.items():
        repeated = sum(map(len, by_id.values())) >= 2
        if not repeated and (raw, name) not in strong:
            continue
        for i, offsets in by_id.items():
            edits = [asdict(Edit(pos, pos + len(raw), name)) for pos in sorted(offsets)]
            result[i].append(
                dict(
                    edit=edits[0],
                    echoes=edits[1:],
                    observed=raw,
                    alternative=name,
                    eligible=True,
                    witnesses=["seed", corroboration[i, raw]],
                    source=source,
                    verified_recurrence=repeated,
                    verified_address=True,
                )
            )
    return dict(result)


def nominate(job, rows, answers, questions, *, addresses=None):
    """One pooled search at most, before the ordinary contextual vote."""
    from . import research

    pool = catalog(job)
    known = set(job.scene["keywords"])
    cases = conflicts(
        rows, answers, [word for _, word in job.probe.get("suspects", ())]
    )
    occurrences = defaultdict(set)
    for c in cases:
        occurrences[c["raw"]].add(c["id"])
    queries = []
    context_ids = set()
    for c in cases:
        c["repeated"] = len(occurrences[c["raw"]]) >= 2
        forms = list(dict.fromkeys(c["versions"].values()))
        if (
            not c["weak"]
            or len(forms) < 2
            or not (c["targeted"] or c["suffix"] or c["repeated"])
            or (len(forms) == 2 and not (c["suffix"] and c["targeted"]))
            or any(t in (*job.opts.terms, *job.opts.strong) for t in forms)
            or any(word.startswith(c["raw"]) for word in pool)
            or c["raw"] in known
            or c["raw"] in pool
            or evidence(c, pool, known)
        ):
            continue
        clue = [forms[:5], c["suffix"]]
        if clue not in queries:
            queries.append(clue)
            context_ids.add(c["id"])
    result = {}
    if queries and job.opts.web:
        names = set()
        for c in cases:
            if c["id"] in context_ids:
                names.update(evidence(c, pool, known))
        for row in rows:
            if row["id"] in context_ids:
                names.update(
                    t
                    for t in pool
                    if HAN.fullmatch(t)
                    and any(t in raw for raw in row["texts"].values())
                )
        query = {
            **research.prompt_scope(job),
            "复听分歧": queries[:6],
            "同段已核实术语": sorted(names, key=lambda n: (-len(n), n))[:6],
        }
        result = research.lookup(job, job.client, "audit-heard", query)
        pool.update(result.get("evidence", {}))
    mapping = {r["id"]: r for r in rows}
    active = {q["id"]: q for q in questions}
    literal = defaultdict(set)
    for c in cases:
        for k, word in c["versions"].items():
            if k not in c["weak"]:
                literal[word].add(c["id"])
    found = []
    if getattr(job, "character_names", ()):
        addresses = address_candidates(
            rows,
            job.character_names,
            job.vocabulary["source"],
            (*job.opts.terms, *job.opts.strong),
            answers,
        )
    for i, choices in (addresses or {}).items():
        if i in active:
            active[i]["source_base"] = mapping[i]["texts"]["seed"]
            active[i].setdefault("sourced", []).extend(choices)
            found.extend(
                [i, c["observed"], c["alternative"], c["source"]] for c in choices
            )
    for c in cases:
        q = active.get(c["id"])
        if not q:
            continue
        base = mapping[c["id"]]["texts"]["seed"]
        proofs = evidence(c, pool, known)
        for word, proof in proofs.items():
            edit = Edit(c["start"], c["stop"], word)
            option = render(base, edit)
            if not option or set(changes(base, option, known)) - {"names"}:
                continue
            # An exception to the two-reread veto requires spelling evidence at
            # multiple separate instants, plus all three alternate tracks here.
            repeated = (
                word in pool
                and len(literal[word]) >= 2
                and {"omni", "asr", "local"} <= set(proof["heard"])
            )
            item = dict(
                edit=asdict(edit),
                observed=c["raw"],
                alternative=word,
                eligible=True,
                witnesses=proof["heard"],
                source=proof["source"],
                verified_recurrence=repeated,
            )
            q.setdefault("sourced", []).append(item)
            q["source_base"] = base
            found.append([c["id"], c["raw"], word, proof["source"]])
    job.probe["post_listen"] = dict(
        queries=queries[:6] if job.opts.web else [],
        sources=result.get("evidence", {}),
        requests=result.get("requests", 0),
        offered=found,
    )
    job.probe["searches"] = job.probe.get("searches", 0) + result.get("requests", 0)
    catalog(job, publish=True)
    dialogue.save(job.work / "全稿专名核验.json", job.probe)
    return found
