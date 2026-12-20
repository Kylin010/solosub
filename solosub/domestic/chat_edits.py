"""Reviewable, literal edits to published SoloSub captions. No model-supplied paths or commands."""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote

from .. import interchange, sidecar, typeset
from ..captions import dialogue_punctuation, dump, letters
from ..live import clean
from ..player.compare import _nearest, numeric_difference
from .preview import delivered_subtitle

INSTRUCTIONS = (
    "你可以提议修改当前素材的字幕。优先直接回答问题。只有用户要求修改、明确纠错或请你拟稿时，"
    "才在简短答复后另起一行，输出一个 <edits>JSON数组</edits>。每一项有 before、after 两个字符串，"
    "before 要逐字引用当前字幕中有误的最小完整词组，after 是替换文本。修一个人名时提供全名即可。"
    "限定某处时另给秒数 at，适用全部匹配时省略 at。"
    "没有成稿时只根据用户明确给出的原词和正确写法提议。英文对白使用英文标点。"
    "修改需由用户在应用中确认，不得声称已经保存。不要生成文件路径、代码、时间变更或其他操作。"
)
_TIME = re.compile(r"(?<!\d)(?:(\d{1,2})[:：])?(\d{1,3})[:：]([0-5]\d)(?:\.(\d{1,3}))?(?!\d)")
_LITERAL = re.compile(
    r"^(?:请|麻烦)?(?:帮我)?(?:在本片|在全片|全文|全片|全部|统一)?(?:把|将)?(?:所有的|全部的)?"
    r"(?P<old>.+?)(?:全部|统一|都|给我)?(?:改成|改为|换成|替换成|替换为|更正为|应为|→|->)\s*(?P<new>.+)$"
)
_QUOTES = (("“", "”"), ("‘", "’"), ("「", "」"), ('"', '"'), ("'", "'"), ("《", "》"))


@dataclass(frozen=True)
class Change:
    before: str
    after: str
    at: float | None = None

    def __post_init__(self):
        if (not all(isinstance(t, str) and t.strip() and len(t) <= 360 and clean(t) == t
                    and not re.search(r"[\x00-\x1f\x7f<>]", t) for t in (self.before, self.after))
                or self.before == self.after or self.at is not None
                and (type(self.at) not in (float, int) or not 0 <= self.at < 864000)):
            raise ValueError("请输入不同的原文和改文，每项 1 至 360 字。")


def _unquote(raw):
    s = raw.strip()
    return s[1:-1].strip() if (s[:1], s[-1:]) in _QUOTES else s


def time_in(question):
    raw = _TIME.search(question)
    if raw:
        h, m, s, ms = raw.groups()
        return 3600*int(h or "0") + 60*int(m) + int(s) + float("0." + (ms or "0"))


def direct(question):
    """Unambiguous commands can be previewed even without an API connection."""
    text = question.strip()
    if (not text or len(text) > 800 or "\n" in text or text.endswith(("吗", "?", "？"))
            or text.startswith(("为啥", "为什么", "怎么", "能否", "请问", "如果", "不要", "别"))):
        return None
    when = time_in(text)
    if when is not None:
        text = _TIME.sub("", text, count=1).lstrip(" ，,：:")
    m = _LITERAL.fullmatch(text)
    if not m:
        return None
    a, b = _unquote(m["old"]), _unquote(m["new"].rstrip("。"))
    if re.search(r"^(?:这里|这句|那句|上面|下面|刚才|上一句|下一句|这段|这行|这个|字幕|所有字幕|英文对话|英语对话)", a):
        return None
    if any(mark in a+b for mark in ("，然后", "，再", "。再", "，并", "->", "→", "，不要", "，其他")):
        return None
    try:
        return Change(a, b, when)
    except ValueError:
        return None


def decode(answer):
    """Text responses are inert, including code fences and malformed edit calls."""
    found = re.fullmatch(r"(?s)(.*?)<edits>\s*(.*?)\s*</edits>\s*", answer)
    if not found:
        return answer, ()
    try:
        values = json.loads(found[2])
        if not isinstance(values, list) or not 1 <= len(values) <= 30:
            raise ValueError()
        proposals = tuple(dict.fromkeys(Change(**item) for item in values))
    except (ValueError, TypeError, OverflowError):
        return "模型的改稿建议不完整。可点「改稿」手动核对。", ()
    return found[1].strip() or "已拟好修改，请核对。", proposals


def excerpt(clip, question, when=None):
    """Small excerpts only. Never send file locations, a video or the entire project."""
    path = delivered_subtitle(clip)
    if not path or not path.is_file():
        return "本片尚未生成完整字幕。"
    rows = interchange.read_track(path)
    at = time_in(question)
    if at is None:
        at = when
    words = set(re.findall(r"(?=([\u3400-\u9fff]{2}))", question))
    words.update(re.findall(r"[A-Za-z0-9_'-]{2,}", question))
    def score(i):
        a, b, body = rows[i]
        if at is not None:
            return max(a-at, at-b, 0)
        return -sum(term.casefold() in body.casefold() for term in words)
    ids = set()
    for i in sorted(range(len(rows)), key=score)[:12]:
        ids.update(range(max(i-1, 0), min(i+2, len(rows))))
    lines = [f"{rows[i][0]:.3f} 秒  {typeset.flat(rows[i][2])}" for i in sorted(ids)]
    return "当前成稿摘录，开头的数字是起始秒数\n" + "\n".join(lines)[:5500]


@dataclass(frozen=True)
class Hit:
    change: Change
    number: int
    count: int
    # first cue & offset, last cue & offset (exclusive)
    span: tuple
    start: float
    end: float
    text: str


def hits(rows, change):
    """Exact literal matches, also across soft wraps. No guessing from homophones."""
    parts = []
    offsets = []
    for i, (a, b, text) in enumerate(rows):
        if i:
            parts.append("\n" if a - rows[i-1][1] <= .5 else "\0")
            offsets.append(None)
        parts.append(text)
        offsets.extend((i, j) for j in range(len(text)))
    pattern = []
    for i, c in enumerate(change.before):
        if c.isspace():
            if not i or not change.before[i-1].isspace():
                pattern.append(r"\s+")
        else:
            if i and not change.before[i-1].isspace():
                pattern.append(r"\n?")
            pattern.append(re.escape(c))
    if change.before[0].isascii() and change.before[0].isalnum():
        pattern.insert(0, r"(?<![A-Za-z0-9_])")
    if change.before[-1].isascii() and change.before[-1].isalnum():
        pattern.append(r"(?![A-Za-z0-9_])")
    found = list(re.finditer("".join(pattern), "".join(parts)))
    out = []
    for number, match in enumerate(found):
        i, p = offsets[match.start()]
        j, q = offsets[match.end()-1]
        start, end = rows[i][0], rows[j][1]
        raw = "\n".join(row[2] for row in rows[i:j+1])
        out.append(Hit(change, number, len(found), (i, p, j, q+1), start, end, raw))
    if change.at is not None and out:
        def distance(h):
            return max(h.start-change.at, change.at-h.end, 0)
        gap = min(map(distance, out))
        return [h for h in out if distance(h) == gap and gap <= 1.5]
    return out


def _localized(rows, hit):
    """A model can quote the full sentence. Keep every unchanged cue or line boundary."""
    i, p, j, end = hit.span
    old, value = hit.change.before, hit.change.after
    if len(old) <= 1 or old == value:
        return i, p, j, end, value
    # Count soft breaks as zero-width. At a cut in English, however, a line
    # break can represent a space from the quoted sentence.
    offsets = []
    for k in range(i, j+1):
        for n, c in enumerate(rows[k][2]):
            if (k == i and n < p) or (k == j and n >= end) or c.isspace():
                continue
            offsets.append((k, n))
    index = [n for n, c in enumerate(old) if not c.isspace()]
    if len(index) != len(offsets):
        raise ValueError("匹配位置已经变化，请重新核对。")
    lo, hi, last = 0, len(old), len(value)
    while lo < min(hi, last) and old[lo] == value[lo]:
        lo += 1
    while hi > lo and last > lo and old[hi-1] == value[last-1]:
        hi -= 1
        last -= 1
    if lo not in index or hi-1 not in index:
        # Include one unchanged neighbour for a pure insertion or space edit.
        if lo:
            lo -= 1
        if hi < len(old):
            hi += 1
            last += 1
    if lo not in index or hi-1 not in index:
        return i, p, j, end, value
    a, b = offsets[index.index(lo)]
    c, d = offsets[index.index(hi-1)]
    if a == c and "\n" in rows[a][2][b:d+1] and last-lo <= 1:
        return i, p, j, end, value
    return a, b, c, d+1, value[lo:last]


def rewrite(rows, selected):
    """Change only the reviewed spans; all timeline coordinates remain unchanged."""
    result = [list(row) for row in rows]
    bound = (len(rows), 0)
    for hit in sorted(selected, key=lambda h: h.span, reverse=True):
        first, left, final, right = hit.span
        if (final, right) > bound:
            raise ValueError("两处建议覆盖了同一段文字，请分别应用。")
        bound = first, left
        i, p, j, end, value = _localized(rows, hit)
        before = result[i][2][:p]
        after = result[j][2][end:]
        if i == j:
            text = before + value + after
            if first == final and "\n" in rows[first][2][left:right] and len(hit.change.after) <= 6:
                text = result[i][2][:left] + hit.change.after + result[i][2][right:]
            result[i][2] = text
        elif j == i+1 and (before.strip() or after.strip()):
            left = bool(after.strip() and (not before.strip() or len(before) <= len(after)))
            result[i][2] = before + (value if left else "")
            result[j][2] = ("" if left else value) + after
        else:
            raise ValueError("改文会留下一条空字幕，请缩小修改范围或在时间轴中调整。")
    for current, old in zip(result, rows):
        if current[2] != old[2]:
            current[2] = dialogue_punctuation(current[2].strip())
    interchange.check_rows(result)
    return result


def _pair(rows, selected):
    lookup, paired = {}, []
    for item in selected:
        c = item.change
        if c.before not in lookup:
            lookup[c.before] = hits(rows, Change(c.before, c.after))
        group = lookup[c.before]
        if len(group) == item.count:
            new = group[item.number]
        else:
            near = [h for h in group if min(h.end, item.end) > max(h.start, item.start)]
            if len(near) != 1:
                raise ValueError("单双行稿无法一一对应，请核对成稿，文件未改动。")
            new = near[0]
        if min(new.end, item.end) + .5 < max(new.start, item.start):
            raise ValueError("单双行时间不匹配，文件未改动。")
        paired.append(new)
    return paired


def _refresh_page(data, arm, rows):
    track = data["tracks"][arm]
    cues = track["cues"]
    if len(cues) != len(rows):
        raise ValueError("复听页与成稿的数量不同。")
    for i, (_, _, text) in enumerate(rows):
        old = cues[i][2]
        if old == text:
            continue
        cues[i][2] = text
        marks = track.get("sentenceBreaks", {})
        if str(i) in marks:
            where = set(marks[str(i)])
            marks[str(i)] = [
                b+j for a, b, length in SequenceMatcher(None, old, text, autojunk=False).get_matching_blocks()
                for j in range(length) if a+j in where
            ]
        plan = data.get("layoutPlans", {}).get(arm)
        if plan:
            plan["points"][i] = typeset.compile_rows([cues[i]])["points"][0]
            plan["aligned"] = False
    for flag in data.get("flags", []):
        value = _nearest(cues, flag["start"], flag["end"])
        if value != flag["clips"].get(arm):
            flag["clips"][arm] = value
            original = flag.get("word", "")
            flag["states"][arm] = bool(original and letters(value) == letters(original)
                                       and not numeric_difference(value, original))
    return cues


def _digest(raw):
    return sha256(raw).hexdigest()


def _path(root, name):
    if (not isinstance(name, str) or Path(name).name != name or ":" in name or "\\" in name
            or name in ("", "..", ".") or (root / name).is_symlink() or (root / name).resolve() != root / name):
        raise ValueError("成稿路径无法校验。")
    return root / name


def _read(path):
    if path.is_symlink() or path.resolve() != path or path.stat().st_size > 96_000_000:
        raise ValueError("成稿文件无法安全读取。")
    return path.read_bytes()


def _allowed(clip):
    srt = delivered_subtitle(clip)
    if not srt or srt.resolve() != srt or (clip.task.folder and srt.parent != Path(clip.task.folder)):
        raise ValueError("没有找到该素材的成稿。")
    names = [srt.name]
    other = clip.stats.get("default_export", srt.name)
    if other and other != srt.name:
        if other != srt.stem + " · 单行.srt":
            raise ValueError("无法确认单行稿和双行稿的对应关系。")
        names.append(other)
    allowed = names + [Path(name).with_suffix(".ass").name for name in names]
    if clip.result.suffix == ".html":
        allowed.append("打开字幕复听.html")
    if clip.kind == "口播转文字" or clip.stats.get("category") == "口播转文字":
        allowed.append("口播文稿.txt")
    return srt.parent, names, allowed


class Document:
    """Bind the preview to exact file bytes; decline if another program edited them."""

    def __init__(self, clip):
        self.uid = clip.task.uid
        self.root, self.names, allowed = _allowed(clip)
        self.files = {n: _read(_path(self.root, n)) for n in allowed if (self.root / n).exists()}
        self.tracks = {}
        for name in self.names:
            if name not in self.files:
                raise ValueError("成稿文件不完整，未作修改。")
            self.tracks[name] = interchange.read_track(self.root / name)
        self.rows = self.tracks[self.names[0]]
        self.page = "打开字幕复听.html"
        if self.page in allowed and self.page not in self.files:
            raise ValueError("未找到复听页，请检查输出目录。")

    def prepare(self, selected):
        updates = {}
        data = None
        if self.page in self.files:
            head, middle = self.files[self.page].decode("utf8").split("id=data>", 1)
            raw, tail = middle.split("</script>", 1)
            data = json.loads(raw)
        for index, name in enumerate(self.names):
            original = self.tracks[name]
            edited = rewrite(original, _pair(original, selected) if index else selected)
            raw_before, raw_after = original, edited
            if data:
                arm = next((k for k, val in data["tracks"].items()
                            if unquote(val["srt"]) == name and (k == "a" or val["name"] == "同稿 · 单行")), None)
                if not arm:
                    raise ValueError("无法在复听页定位对应的成稿。")
                cues = data["tracks"][arm]["cues"]
                if cues != original and interchange.bridge(cues, data.get("bridgeMs", 0)) != original:
                    raise ValueError("复听页与 SRT 已经不同，请确认是否有外部修改。")
                raw_before = [row[:] for row in cues]
                raw_after = _refresh_page(data, arm, edited)
            updates[name] = dump(edited).encode("utf-8-sig")
            ass = Path(name).with_suffix(".ass").name
            if ass in self.files:
                old = self.files[ass].decode("utf-8-sig").replace("\r\n", "\n")
                position = sidecar.read_position(old)
                if old != sidecar.render(original, *position):
                    raise ValueError("ASS 已在外部修改，未覆盖原有样式或内容。")
                updates[ass] = sidecar.render(edited, *position).encode("utf-8-sig")
            if not index and "口播文稿.txt" in self.files:
                from .media import script_text
                old = self.files["口播文稿.txt"].decode("utf-8-sig").replace("\r\n", "\n")
                if old != script_text(raw_before):
                    raise ValueError("口播文稿已另外编辑，未覆盖。")
                updates["口播文稿.txt"] = script_text(raw_after).encode("utf-8-sig")
        if data:
            data["textRevision"] = _digest(updates[self.names[0]])[:16]
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            head = head + "id=data>" + raw.replace("<", "\\u003c") + "</script>"
            updates[self.page] = (head + tail).encode("utf8")
        return updates


def _write(path, value):
    part = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".edit-", delete=False) as stream:
            part = Path(stream.name)
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(part, path)
    finally:
        if part:
            part.unlink(missing_ok=True)


def _commit(root, before, after):
    written = []
    for name in after:
        if _read(_path(root, name)) != before[name]:
            raise ValueError("文件在预览后已变化，请重新打开改稿对照。")
    try:
        for name, content in after.items():
            path = _path(root, name)
            if _read(path) != before[name]:
                raise ValueError("检测到其他程序正在写入，未覆盖。")
            _write(path, content)
            written.append(name)
    except Exception:
        for name in reversed(written):
            _write(_path(root, name), before[name])
        raise


class Edits:
    """Bound to one queue, project, media fingerprint, and audio selection, even across async replies."""

    def __init__(self, window, clip):
        self.w, self.clip = window, clip
        self.q = window.queue_state
        self.identity = self.q.scope, clip.task.uid, clip.track
        self.feed = clip.feed

    def valid(self):
        return (self.identity == (self.q.scope, self.clip.task.uid, self.clip.track)
                and any(t is self.clip for t in self.w.tasks) and self.clip.feed is self.feed)

    def check(self):
        if not self.valid() or self.q.problem:
            raise ValueError("素材或音轨已变化，请重新打开当前素材的模型对话。")

    @contextmanager
    def exclusive(self):
        self.check()
        owned = self.q.db and not self.q.lock
        if owned and not self.q.acquire():
            raise ValueError("另一个窗口正在使用这个项目，请稍后重试。")
        try:
            if self.q.db:
                self.q.db.check_version(self.q.scope)
            yield
        finally:
            if owned:
                self.q.release()

    def history(self, peek=False):
        scope, uid, _ = self.identity
        if self.q.db:
            return self.q.db.revision(scope, uid, peek=peek)
        history = self.q.revisions.get(uid, [])
        return bool(history) if peek or not history else (len(history), history[-1])

    def _pop(self, seq):
        scope, uid, _ = self.identity
        if self.q.db:
            self.q.db.pop_revision(scope, uid, seq)
        else:
            self.q.revisions[uid].pop()

    def _apply(self, doc, updates, terms, pending):
        self.check()
        scope, uid, track = self.identity
        if doc and (doc.uid != uid or doc.root != _allowed(self.clip)[0]):
            raise ValueError("成稿位置发生变化，重新核对后再修改。")
        before = {name: doc.files[name] for name in updates}
        record = dict(
            folder=str(doc.root) if doc else "", track=track,
            old={name: data.decode("utf8") for name, data in before.items()},
            new={name: _digest(data) for name, data in updates.items()},
            terms={old: [self.q.terms.get(old), new] for old, new in terms.items()},
            pending=[self.clip.task.pending_edits, pending],
        )
        if self.q.db:
            seq = self.q.db.push_revision(scope, uid, record)
        else:
            history = self.q.revisions.setdefault(uid, [])
            history.append(record)
            del history[:-12]
            seq = len(history)
        try:
            if updates:
                _commit(doc.root, before, updates)
        except Exception:
            self._pop(seq)
            raise
        self.q.terms.update(terms)
        self.clip.task.pending_edits = pending
        if not self.q.save():
            raise ValueError("请检查项目存储，撤销记录已保留。")
        self.w.sync()

    def apply(self, doc, selected, *, remember=(), pending=None):
        self.check()
        if not doc and selected or doc and not self.clip.result:
            raise ValueError("字幕状态发生变化，请再次确认。")
        terms = {}
        if remember:
            if not self.w.project_group:
                raise ValueError("请在命名项目中保存跨片写法。")
            for c in remember:
                if max(len(c.before), len(c.after)) > 32:
                    raise ValueError("项目专名最多 32 字，长句请仅修改本片。")
                terms[c.before] = c.after
        if not (selected or terms or pending is not None):
            raise ValueError("请先勾选需要应用的内容。")
        updates = doc.prepare(selected) if selected else {}
        with self.exclusive():
            self._apply(doc, updates, terms, self.clip.task.pending_edits if pending is None else pending)

    def undo(self):
        with self.exclusive():
            self._undo()

    def _undo(self):
        item = self.history()
        if not item:
            raise ValueError("本片还没有可撤销的改稿。")
        seq, record = item
        if record["track"] != self.clip.track:
            raise ValueError("请切回原音轨后再撤销。")
        if record["old"]:
            root, _, allowed = _allowed(self.clip)
            if str(root) != record["folder"] or set(record["old"]) - set(allowed):
                raise ValueError("成稿已变化，无法覆盖。")
            before, after = {}, {}
            for name, original in record["old"].items():
                data = _read(_path(root, name))
                raw = original.encode("utf8")
                if data != raw and _digest(data) != record["new"][name]:
                    raise ValueError("文件已被重新生成或手动编辑，未覆盖当前内容。")
                before[name], after[name] = data, raw
            _commit(root, before, after)
        for old, (prior, added) in record["terms"].items():
            if self.q.terms.get(old) == added:
                if prior is None:
                    self.q.terms.pop(old, None)
                else:
                    self.q.terms[old] = prior
        if self.clip.task.pending_edits == record["pending"][1]:
            self.clip.task.pending_edits = record["pending"][0]
        if self.q.save():
            self._pop(seq)
        self.w.sync()

    def apply_pending(self):
        """Only edits explicitly approved while waiting. Ambiguities stay for review."""
        self.check()
        doc = Document(self.clip)
        chosen, pending = [], []
        for row in self.clip.task.pending_edits:
            change = Change(**row)
            matches = hits(doc.rows, change)
            if not matches or change.at is not None and len(matches) != 1:
                pending.append(row)
            else:
                chosen.extend(matches)
        if chosen:
            self.apply(doc, chosen, pending=pending)
        return len(chosen), len(pending)
