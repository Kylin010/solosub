"""A read-only final consistency check. No editing and no second generation."""

from __future__ import annotations

import re
from collections import Counter

from ..captions import letters
from ..meaning_guard import changes, sounds

_SEMANTIC = {
    "keys": "按键",
    "quantities": "数量",
    "actions": "操作",
    "polarity": "否定",
    "names": "专名",
}
_BOUNDARY = re.compile(r"^(?:啊|呀|诶|嗯|哦|喵|哈|哎|哼|哇|呃)+$")


_ACRONYM = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]{1,7}(?![A-Za-z0-9])")


def disputed_codes(rows, decisions, votes):
    """Flag a one-character code disagreement only with three aligned witnesses.

    Two clocks and the text vote can raise a warning, not overwrite a
    speaker. Both the chosen and competing code must be literal readings.
    """
    from .coverage import _at, _span

    findings = []
    for row, event in zip(rows, decisions, strict=True):
        selected = event["selected"]
        verdict = votes.get("text", {}).get(str(row["id"]), "")
        if not verdict or not selected:
            continue
        for match in _ACRONYM.finditer(selected):
            token = match[0]
            raw = letters(token)
            if letters(selected).count(raw) != 1 or raw in letters(verdict):
                continue
            candidates = {
                u
                for u in _ACRONYM.findall(verdict)
                if len(u) == len(token) and sum(x != y for x, y in zip(token, u, strict=True)) == 1
            }
            if len(candidates) != 1:
                continue
            alt = candidates.pop()
            for lane in ("seed", "omni"):
                body = letters(row["texts"].get(lane, ""))
                if body.count(raw) != 1:
                    continue
                index = body.index(raw)
                at = _span(row["words"].get(lane, ()), index, index + len(raw))
                if not at:
                    continue
                a, b = at[0][0], at[-1][1]
                if all(
                    letters(alt) in _at(row["words"].get(k, ()), a - 0.12, b + 0.12)
                    for k in ("asr", "local")
                ):
                    findings.append(dict(id=row["id"], raw=token, guess=alt, start=a, end=b))
                break
    return findings


def fallback_review(rows, decisions, votes, terms):
    """Check residual high-impact disagreements without re-voting a damaged transcript."""
    from .quantities import comparison_key
    from ..captions import voting_body
    from ..word_evidence import differences

    evidence = []
    warnings = []
    for row, event in zip(rows, decisions, strict=True):
        if event.get("route") != "coverage":
            continue
        i = event["id"]
        voice = votes.get("seed", {}).get(str(i), {})
        if not voice.get("clear") or not voice.get("text"):
            continue
        chosen, heard = event["selected"], voice["text"]
        a = voting_body(comparison_key(chosen), terms)
        b = voting_body(comparison_key(heard), terms)
        if a == b or not a or not b:
            continue
        keys = [
            voting_body(comparison_key(row["texts"].get(k, "")), terms) for k in ("asr", "local")
        ]
        reason = set(changes(chosen, heard, terms))
        same = all(v == b for v in keys)
        evidence.append(dict(id=i, matching_clocks=keys.count(b), risks=sorted(reason)))
        # The two time providers may use different spelling or an adjacent
        # phrase. Only surface a consensus on a short, protected substitution.
        edits = differences(chosen, heard)
        if (
            same
            and reason
            and len(edits) == 1
            and edits[0].replacement
            and 0 < edits[0].stop - edits[0].start <= 4
            and len(edits[0].replacement) <= 4
        ):
            labels = "、".join(sorted(_SEMANTIC[k] for k in reason))
            warnings.append(
                dict(
                    id=i,
                    start=event["start"],
                    end=event["end"],
                    reasons=[f"补听与两份时间轨均指向另一种读法，核对{labels}"],
                )
            )
    return evidence, warnings


def sourced_code_disagreements(records, probe, protected=()):
    """Show a short-code conflict once. Web evidence alone cannot change speech."""
    from .. import webcheck

    known={letters(t) for t in protected}
    results=[]
    full="".join(r.get("selected","") for r in records)
    seen=set()
    sources=dict(probe.get("evidence", {}))
    for candidate in probe.get("odd", ()):
        if candidate.get("searches"):
            sources.update(candidate.get("sources",{}))
    for name,host in sources.items():
        ack=re.fullmatch(r"([A-Z]{2,6})(版(?:本)?|代|型|系列|款|接口|芯片|模式)",name)
        if not ack or not webcheck.HOST.fullmatch(host) or webcheck.belongs(host,webcheck.BLOCKED):
            continue
        target,label=ack.groups()
        if not re.search(r"(?<![A-Za-z0-9])"+target+r"(?![A-Za-z0-9])",full):
            continue
        pattern=re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{"+str(len(target))+r"})"+re.escape(label))
        for r in records:
            for m in pattern.finditer(r.get("selected","")):
                sig=m[1].upper()
                if (sig,target) in seen or {letters(m[1]),letters(m[0])}&known:
                    continue
                if sum(u!=v for u,v in zip(sig,target,strict=True))!=1:
                    continue
                seen.add((sig,target))
                results.append(dict(id=r["id"],raw=m[0],guess=name,site=host))
    return results


def final_checks(rows, decisions, terms):
    if len(rows) != len(decisions):
        raise ValueError("复核材料与决定数量不符。")
    glossary = {letters(x): x for x in terms if 2 <= len(letters(x)) <= 13}
    all_text = "".join(letters(x.get("selected", "")) for x in decisions)
    notes = []
    for row, result in zip(rows, decisions, strict=True):
        if row["id"] != result["id"]:
            raise ValueError("发言窗口错位。")
        spoken = result.get("selected", "")
        s = letters(spoken)
        if s and _BOUNDARY.fullmatch(s):
            continue
        reasons = []
        if not s and any(letters(row["texts"].get(k, "")) for k in ("seed", "omni")):
            reasons.append("一份原声稿有文字，成稿可能缺句")
        if not s and not result["reasons"]:
            continue
        if any("重复次数" in item for item in result["reasons"]):
            reasons.append("两轨给出的重复次数不同")
        if any("部分核对" in item for item in result["reasons"]):
            reasons.append("复听证据不完整")
        for reason in ("核对小数点、百分号或正负号","核对比特 b 与字节 B"):
            if reason in result["reasons"]:
                reasons.append(reason)
        source = [row["texts"][k] for k in ("seed", "omni") if row["texts"].get(k)]
        replays = [t for t in result.get("confirmation", {}).values() if t]
        for alternate in set(source + replays):
            if not spoken or letters(alternate) == s:
                continue
            guarded = changes(spoken, alternate, terms)
            if guarded and len(letters(alternate)) <= len(s) + 5:
                reasons.append("核对" + "、".join(_SEMANTIC[t] for t in guarded))
        votes = Counter(letters(t) for t in source + replays)
        for native in ("asr", "local"):
            aux = letters(row["texts"].get(native, ""))
            if not aux or len(aux) > len(s) + 5:
                continue
            for term, normal in glossary.items():
                if (
                    term in aux
                    and term not in s
                    and (term in all_text or sounds(term) == sounds(s))
                ):
                    reasons.append("另一条时间轨提示可能漏掉“" + normal + "”")
        if s and not votes[s] and replays:
            reasons.append("所选文字与两路复听不同")
        if reasons:
            notes.append(
                dict(
                    id=result["id"],
                    start=result["start"],
                    end=result["end"],
                    reasons=list(dict.fromkeys(reasons)),
                )
            )
    return notes
