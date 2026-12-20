"""Optional creator + series-specific reflow. Uses the original aligned words.

The model predicts a screen break, never a character or a correction. Training
requires matching historical subtitles from separate recordings of the same show.
No frame reader, API or alternate acoustic model is involved in rendering.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rapidfuzz.distance import Levenshtein as LD

from . import editor_style, sidecar
from .captions import _word_joins, atoms, dump, letters, parse_srt, validate, width

VERSION = 1
PARAMETERS = 33


def _signature(cues):
    return hashlib.sha256(dump(cues).encode("utf8")).hexdigest()


def timeline(cues, transcript, starts, ends, duration):
    """Create a local alignment sidecar for a saved SRT without audio or provider metadata."""
    n = len(letters(transcript))
    if not n or n != len(starts) or n != len(ends):
        raise ValueError("原声时间点数与文字不一致。")
    if (
        not math.isfinite(duration)
        or duration <= 0
        or any(
            not (
                math.isfinite(a) and math.isfinite(b) and 0 <= a <= b <= duration + 0.01
            )
            for a, b in zip(starts, ends)
        )
        or any(b < a - 0.01 for a, b in itertools.pairwise(starts))
    ):
        raise ValueError("时间轴顺序有误或超出录音范围。")
    return {
        "kind": "solosub-word-times",
        "version": VERSION,
        "source": _signature(cues),
        "text": transcript,
        "starts": list(starts),
        "ends": list(ends),
        "duration": duration,
    }


def _verify(cues, clock):
    if (
        clock.get("kind") != "solosub-word-times"
        or clock.get("version") != VERSION
        or clock.get("source") != _signature(cues)
    ):
        raise ValueError("字时间文件与原始字幕不匹配。")
    timeline(cues, clock["text"], clock["starts"], clock["ends"], clock["duration"])


@dataclass
class Token:
    text: str
    key: str
    a: float
    b: float
    mark: str
    oldend: bool
    oldline: bool
    removed: bool


def tokenize(seq, clock):
    raw = clock["text"]
    xs = clock["starts"]
    ys = clock["ends"]
    if not seq or not any(letters(line[2]) for line in seq):
        raise ValueError("没有可排版的字幕。")
    x = letters(raw)
    assert len(x) == len(xs) == len(ys)
    disp = "".join(letters(q[2]) for q in seq)
    m = {}
    for kind, a, b, i, j in LD.opcodes(disp, x):
        if kind == "equal":
            m.update((a + off, i + off) for off in range(b - a))
        elif b > a:
            for off in range(b - a):
                m[a + off] = min(len(x) - 1, i + int(off * (j - i) / (b - a)))
    m[len(disp)] = len(x)
    punctuation = {}
    i = 0
    for t, w in atoms(raw):
        i += len(w)
        punctuation[i] = "".join(re.findall(r"[，。,！!？?：、；;…]", t))
    pos = 0
    tokens = []
    for a, b, txt in seq:
        for line_i, line in enumerate(txt.splitlines()):
            group = atoms(line)
            for idx, (t, u) in enumerate(group):
                end = pos + len(u)
                if not u:
                    continue
                left = m[pos]
                right = m[end - 1]
                skip = m[end] - right > 1
                mark = punctuation.get(right + 1, "") + (
                    punctuation.get(m[end], "") if skip else ""
                )
                fin = idx == len(group) - 1
                old = fin and line_i == len(txt.splitlines()) - 1
                tokens.append(
                    Token(
                        t,
                        u,
                        round(xs[left], 3),
                        round(ys[max(left, right)], 3),
                        mark,
                        old,
                        fin and not old,
                        skip,
                    )
                )
                pos = end
    if pos != len(disp) or any(b.a < a.a - 0.01 for a, b in itertools.pairwise(tokens)):
        raise ValueError("无法建立相同的字时间映射。")
    return tokens


def content(tokens):
    return "".join(v.text for v in tokens).strip(" ,，、；;")


def features(tokens):
    s = "".join(t.key for t in tokens)
    # This trained feature sees the punctuation-free character stream.
    # Never bind a classifier to the opening of the next sentence here.
    joins = _word_joins(s, [], counted_phrases=False)
    pos = 0
    values = []
    adj = []
    for i, t in enumerate(tokens[:-1]):
        pos += len(t.key)
        n = tokens[i + 1]
        before, after = s[max(0, pos - 7) : pos], s[pos : pos + 7]
        gap = max(0.0, n.a - t.b)
        endmark = bool(re.search("[。！？!?]", t.mark))
        stop = bool(re.search("[，,；;：]", t.mark))
        ashead = bool(
            re.match(
                "但是|所以|而且|然后|不过|因为|如果|虽然|还有|另外|而是|这个|接着|当然|总之|其实|至于|比如|最后|第[一二三四五]|同时|毕竟|甚至|那么|可能|而且|并且|除此|这样|即使|反正",
                after,
            )
        )
        tail = before[-1] in "哦呢哇呀啊咯吧嘛喵啦呗哟欸了"
        glue = (
            before[-1]
            in "的和与或是把被在第这就都很只不于给对都到来个但又让将才一之也更还着没其而只最等"
        )
        weakhead = after[:1] in "的了着过呢吧嘛啊呀啦哦也个得地和及与或之"
        word = pos in joins
        values.append(
            [
                int(t.oldend),
                int(t.oldline),
                int(t.removed),
                int(endmark),
                int(stop),
                int("、" in t.mark),
                int(bool(t.mark)),
                int(ashead),
                int(tail),
                int(glue),
                int(weakhead),
                int(word),
                int(t.oldend and not t.mark),
                int(t.oldend and endmark),
                int(t.oldend and stop),
                int(ashead and bool(t.mark)),
                int(tail and bool(t.mark)),
                int(tail and gap > 0.06),
                int(t.oldline and gap > 0.05),
                min(1, gap / 0.28),
                min(1, gap / 0.08),
                int(gap > 0.03),
                int(gap > 0.09),
                int(gap > 0.16),
                int(gap > 0.30),
                int(gap > 0.52),
                int(gap > 0.9),
                min(1, (t.b - t.a) / 0.35),
                min(1, (n.b - n.a) / 0.35),
                int(t.key.isascii()),
                int(n.key.isascii()),
                int(before[-1] == after[0]),
            ]
        )
        adj.append({"gap": gap, "word": word, "stop": endmark, "comma": stop})
    return np.asarray(values, float), adj


def examples(tokens, reference):
    """Find intact old reference phrases close to their actual spoken time."""
    arr, _ = features(tokens)
    offsets = [0]
    for t in tokens:
        offsets.append(offsets[-1] + len(t.key))
    translation = {v: i for i, v in enumerate(offsets)}
    stream = "".join(t.key for t in tokens)
    yes = set()
    no = set()
    first = 0
    for a, b, line in reference:
        phrase = letters(line)
        if len(phrase) < 3:
            continue
        match = stream.find(phrase, first)
        choices = []
        while match >= 0:
            lo = translation.get(match)
            hi = translation.get(match + len(phrase))
            if (
                lo is not None
                and hi is not None
                and hi > lo
                and min(b, tokens[hi - 1].b) > max(a, tokens[lo].a)
            ):
                choices.append(
                    (abs(a - tokens[lo].a) + abs(b - tokens[hi - 1].b), lo, hi)
                )
            match = stream.find(phrase, match + 1)
        if not choices:
            continue
        _, l, r = min(choices)
        first = offsets[r]
        if l:
            yes.add(l - 1)
        if r < len(tokens):
            yes.add(r - 1)
        no.update(range(l, r - 1))
    indices = sorted(yes | no)
    if not indices or not yes or not no:
        raise ValueError("历史样本缺少可对应的完整字幕。请核对录制来源、文字和时间。")
    return arr[indices], np.array([int(i in yes) for i in indices])


def fit(data):
    x = np.concatenate([u[0] for u in data])
    y = np.concatenate([u[1] for u in data])
    x = np.column_stack([np.ones(len(x)), x])
    reg = 1.7 * np.eye(x.shape[1])
    reg[0, 0] = 0.05
    beta = np.zeros(x.shape[1])
    for i in range(40):
        prob = np.exp(-np.logaddexp(0.0, -x @ beta))
        step = np.linalg.solve(
            x.T @ ((prob * (1 - prob))[:, None] * x) + reg,
            x.T @ (prob - y) + reg @ beta,
        )
        beta -= step
        if np.linalg.norm(step) < 1.0e-7:
            break
    return beta


def prepare(seq, toks, weights):
    if len(toks) < 2:
        return seq, toks, []
    features_x, adj = features(toks)
    logits = np.column_stack([np.ones(len(features_x)), features_x]) @ weights
    edges = [[] for _ in range(len(toks) + 1)]
    for stop in range(1, len(toks) + 1):
        w = 0
        for start in range(stop - 1, max(-1, stop - 29), -1):
            w += width(toks[start].key)
            if w > 22:
                break
            duration = toks[stop - 1].b - toks[start].a
            cap = toks[stop].a - toks[start].a if stop < len(toks) else 10.0
            if duration > 5.5:
                break
            if start < stop - 1 and adj[start]["gap"] > 0.72:
                break
            if cap < 0.56 or not w:
                continue
            if max(0.55, duration + 0.11) * 10.2 < w:
                continue
            score = 0.0
            if w < 4:
                score -= 0.85 * (4 - w)
            if duration < 0.7:
                score -= 1.7 * (0.7 - duration)
            if w > 18:
                score -= 1.8 * (w - 18)
            if duration > 4:
                score -= duration - 4
            if stop < len(toks):
                score += float(logits[stop - 1])
                if (
                    adj[stop - 1]["word"]
                    and not adj[stop - 1]["comma"]
                    and not adj[stop - 1]["stop"]
                ):
                    score -= 2.6
            penalty = ((w - 11.0) / 6) ** 2
            edges[stop].append((start, score, penalty))
    return seq, toks, edges


def layout(prepared, bias, weight):
    seq, toks, edges = prepared
    n = len(toks)
    if not edges:
        return seq, False
    dist = [-1.0e20] * (n + 1)
    prev = [None] * (n + 1)
    dist[0] = 0.0
    for j in range(1, n + 1):
        for a, val, p in edges[j]:
            if dist[a] < -1e19:
                continue
            proposal = dist[a] + val + bias - weight * p
            if proposal > dist[j]:
                dist[j] = proposal
                prev[j] = a
    if prev[-1] is None:
        return seq, False
    j = n
    out = []
    while j:
        i = prev[j]
        u = toks[i:j]
        line = content(u)
        if width(line) > 18.5:
            opts = [
                k
                for k in range(1, len(u))
                if width(content(u[:k])) <= 18 and width(content(u[k:])) <= 18
            ]
            if not opts:
                return seq, False
            mid = min(
                opts,
                key=lambda k: (
                    (0 if u[k - 1].mark else 1)
                    + 0.1 * abs(width(content(u[:k])) - width(content(u[k:])))
                ),
            )
            line = content(u[:mid]) + "\n" + content(u[mid:])
        a = toks[i].a
        b = min(toks[j].a if j < n else seq[-1][1], max(a + 0.56, toks[j - 1].b + 0.10))
        if b - a < 0.55 or b - a > 5.61 or width(line) > 10.5 * (b - a):
            return seq, False
        out.append([a, round(b, 3), line])
        j = i
    out.reverse()
    if letters("".join(r[2] for r in out)) != letters("".join(r[2] for r in seq)):
        return seq, False
    return out, True


def _whole(seq, reference):
    # Monotone one-to-one whole-screen agreement. A subtitle cannot explain two rows.
    loc = {}
    for i, (a, b, line) in enumerate(seq):
        loc.setdefault(letters(line), []).append((a, b, i))
    first = 0
    ok = 0
    for a, b, line in reference:
        matches = [
            i
            for t, u, i in loc.get(letters(line), [])
            if i >= first and min(u, b) > max(t, a)
        ]
        if matches:
            first = min(matches) + 1
            ok += 1
    return 2 * ok / max(1, len(seq) + len(reference))


def policy(author, series, source_ids, weights, bias, length_cost, *, digests=()):
    sources = [editor_style._tag(k) for k in source_ids]
    if len(set(sources)) != len(sources) or len(sources) < 2:
        raise ValueError("跨录制验证至少需要两个不同来源。")
    return {
        "kind": "solosub-column-breaks",
        "version": VERSION,
        "author": editor_style._tag(author),
        "series": editor_style._tag(series),
        "sources": sorted(sources),
        "digests": sorted(digests),
        "weights": [float(v) for v in weights],
        "bias": float(bias),
        "length_cost": float(length_cost),
    }


def learn(author, series, samples):
    """Each sample is (source_id, original SRT cues, word times, reviewed SRT cues)."""
    ids = []
    train = []
    marks = []
    digests = set()
    for source, seq, clock, reviewed in samples:
        _verify(seq, clock)
        if clock["source"] in digests:
            raise ValueError("同一份字幕不能重复用于跨录制验证。")
        digests.add(clock["source"])
        ids.append(source)
        toks = tokenize(seq, clock)
        train.append(examples(toks, reviewed))
        marks.append((seq, toks, reviewed))
    if len(ids) < 2 or len({editor_style._tag(k) for k in ids}) != len(ids):
        raise ValueError("请提供同一栏目至少两条不同的已核对录制。")
    # Choose a pause threshold from other recordings only. The rendered
    # target and its subtitles never participate in this process.
    grid = {
        (b, w): 0.0
        for b in (-1.0, -0.4, 0.0, 0.35, 0.65, 1.0, 1.4)
        for w in (0.0, 0.3, 0.7, 1.1, 1.6)
    }
    for i, (seq, tokens, approved) in enumerate(marks):
        weights = fit([row for j, row in enumerate(train) if j != i])
        context = prepare(seq, tokens, weights)
        for trial in grid:
            revised, ok = layout(context, *trial)
            grid[trial] += _whole(revised, approved) if ok else 0.0
    best = max(grid, key=lambda pair: (grid[pair], -abs(pair[0]), -pair[1]))
    return policy(author, series, ids, fit(train), *best, digests=digests)


def render(cues, clock, model, *, author, series, source, style=None):
    """Keep the alignment from the original recording, then adjust only the sidecar."""
    _verify(cues, clock)
    if (
        model.get("kind") != "solosub-column-breaks"
        or model.get("version") != VERSION
        or model.get("author") != editor_style._tag(author)
        or model.get("series") != editor_style._tag(series)
    ):
        raise ValueError("排版档案的创作者或栏目与本片不一致。")
    if editor_style._tag(source) in model.get("sources", []) or clock[
        "source"
    ] in model.get("digests", []):
        raise ValueError("待排版字幕来自学习集。应在其他录制上验证。")
    weights = model.get("weights")
    if (
        not isinstance(weights, list)
        or len(weights) != PARAMETERS
        or not all(
            type(v) in (float, int) and math.isfinite(v) and abs(v) < 100
            for v in [*weights, model.get("bias"), model.get("length_cost")]
        )
    ):
        raise ValueError("排版参数无效。")
    if not isinstance(model.get("sources"), list) or len(set(model["sources"])) < 2:
        raise ValueError("排版档案缺少训练来源。")
    if style is not None:
        seq, edits = editor_style.apply(
            cues, style, author=author, series=series, source=source
        )
    else:
        seq = [list(t) for t in cues]
        edits = []
    if not seq:
        raise ValueError("字幕不能为空。")
    tokens = tokenize(seq, clock)
    data = prepare(seq, tokens, np.asarray(weights))
    result, active = layout(data, model["bias"], model["length_cost"])
    checks = validate(result, clock["duration"])
    if active and any(checks[k] for k in ("short", "large", "long", "fast")):
        result, active = seq, False
        checks = validate(seq, clock["duration"])
    if letters("".join(x[2] for x in result)) != letters("".join(x[2] for x in seq)):
        raise ValueError("排版意外改变了正文，未导出。")
    return result, {
        "reflow": active,
        "display_edits": [vars(e) for e in edits],
        "metrics": checks,
    }


def main():
    p = argparse.ArgumentParser(
        description="按指定栏目的历史分屏记录离线排版，单独保存新字幕。"
    )
    sub = p.add_subparsers(required=True, dest="action")
    for name in ("learn", "render"):
        q = sub.add_parser(name)
        q.add_argument("--author", required=True)
        q.add_argument("--series", required=True)
        q.add_argument("--output", type=Path, required=True)
        if name == "learn":
            q.add_argument(
                "--recording",
                nargs=4,
                action="append",
                metavar=("来源编号", "原始SRT", "字时间JSON", "已核对SRT"),
                required=True,
            )
        else:
            q.add_argument("--source", required=True)
            q.add_argument("--srt", type=Path, required=True)
            q.add_argument("--times", type=Path, required=True)
            q.add_argument("--model", type=Path, required=True)
            q.add_argument(
                "--style", type=Path, help="可选的同作者、同栏目的语气词上屏档案。"
            )
    args = p.parse_args()

    def read(path):
        return json.loads(Path(path).read_text("utf-8-sig"))

    def subs(path):
        return parse_srt(Path(path).read_text("utf-8-sig"))

    if args.action == "learn":
        if args.output.suffix.lower() != ".json":
            p.error("排版档案需另存为 JSON。")
        docs = [(src, subs(s), read(t), subs(a)) for src, s, t, a in args.recording]
        data = learn(args.author, args.series, docs)
        outputs = [(args.output, json.dumps(data, ensure_ascii=False, indent=2))]
    else:
        if args.output.suffix.lower() != ".srt":
            p.error("输出需为另存的 SRT 文件。")
        result, status = render(
            subs(args.srt),
            read(args.times),
            read(args.model),
            author=args.author,
            series=args.series,
            source=args.source,
            style=read(args.style) if args.style else None,
        )
        outputs = [
            (args.output, dump(result)),
            (args.output.with_suffix(".ass"), sidecar.render(result)),
            (
                args.output.with_suffix(".layout.json"),
                json.dumps(status, ensure_ascii=False, indent=2),
            ),
        ]
    if any(f.exists() for f, _ in outputs):
        raise ValueError("选用的文件名已经存在，请选择新文件名。")
    for f, content in outputs:
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("x", encoding="utf-8-sig") as stream:
            stream.write(content)
    if args.action == "render" and not status["reflow"]:
        print("时间约束未通过，沿用原分屏。")
    print("离线导出完成", args.output)


if __name__ == "__main__":
    main()
