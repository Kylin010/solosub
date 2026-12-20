"""Create an offline two-track review page from existing SRT files.

No media is decoded. No transcript, note or video is sent to any service.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from hashlib import sha256
import html
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from ..captions import letters, parse_srt
from .. import sidecar
from ..interchange import DEFAULT_GAP_MS, MAX_GAP_MS, bridge, checked_gap
from ..domestic.quantities import numeric_difference

HERE = Path(__file__).resolve().parent


def note_predecessor(output, data):
    """Allow local note recovery only for a re-export with identical original readings."""
    if not output.is_file():
        return {}
    try:
        raw = output.read_text("utf-8").split("id=data>", 1)[1].split("</script>", 1)[0]
        old = json.loads(raw)
        if old["video"] != data["video"] or not isinstance(old["source"], str):
            return {}
        if old["source"] == data["source"]:
            return old.get("previousNotes") or {}
        prev, current = old["tracks"], data["tracks"]
        reference = data.get("referenceTrack") or data.get("preferredTrack")
        appended_cc = reference and current.keys() == prev.keys() | {reference}
        if not current or (prev.keys() != current.keys() and not appended_cc) or len(prev) < 2:
            return {}
        if any(t["name"] != current[k]["name"] for k, t in prev.items()):
            return {}

        # A repaired comparison can change without changing its immutable
        # first pass. Require that paired original and skip changed clips.
        def same_reading(first, second):
            if len(first) != len(second):
                return False
            return all(
                a[:2] == b[:2] and "".join(a[2].split()) == "".join(b[2].split())
                for a, b in zip(first, second, strict=True)
            )

        changed = {
            k
            for k, t in prev.items()
            if k != "a" and not same_reading(t["cues"], current[k]["cues"])
        }
        originals = {t["name"] for k, t in prev.items() if k not in changed and k != "a"}
        for k in changed:
            name = prev[k]["name"]

            def reflow_signature(track):
                return re.sub(r"[\s，。、；]", "", "".join(v[2] for v in track["cues"]))

            if reflow_signature(prev[k]) == reflow_signature(current[k]):
                continue
            # A single-line companion and its main track can both receive
            # the same verified spelling edit. Retain only unchanged windows
            # below, with an immutable model track to identify the recording.
            if (
                k == data.get("preferredTrack") == old.get("preferredTrack")
                and originals
                and all(
                    "a" in tracks and reflow_signature(tracks[k]) == reflow_signature(tracks["a"])
                    for tracks in (prev, current)
                )
            ):
                continue
            if data.get("preferredTrack"):
                from ..domestic.quantities import present
                original = [list(cue) for cue in prev[k]["cues"]]
                present(original,technical_video=True)
                if reflow_signature({"cues":original})==reflow_signature(current[k]):
                    continue
            if (
                not name.endswith(" · 含补听")
                or name.removesuffix(" · 含补听") + " · 原始" not in originals
            ):
                return {}
        ids = {(r["start"], r["end"]): r["i"] for r in data["flags"]}
        # Never attach a note to a merely nearby or ordinally equal line.
        mapping = {
            str(r["i"]): ids[(r["start"], r["end"])]
            for r in old["flags"]
            if (r["start"], r["end"]) in ids
            and all(
                r["clips"][k] == data["flags"][ids[(r["start"], r["end"])] - 1]["clips"][k]
                for k in changed
            )
        }
        if not mapping:
            return {}
        earlier = old.get("previousNotes") or {}
        result = dict(source=old["source"], cues=mapping)
        cursor = result
        while earlier.get("source") and earlier.get("cues"):
            cursor["earlier"] = {
                "source": earlier["source"],
                "cues": {
                    k: mapping[str(v)] for k, v in earlier["cues"].items() if str(v) in mapping
                },
            }
            cursor = cursor["earlier"]
            earlier = earlier.get("earlier") or {}
        return result
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return {}


def _read(path: Path):
    try:
        rows = parse_srt(path.read_text(encoding="utf-8-sig"))
    except (AssertionError, ValueError, IndexError) as exc:
        raise ValueError(f"请检查 SRT 编号和时间格式 {path.name}") from exc
    last = 0
    for start, end, text in rows:
        if start < last or end <= start or not text.strip():
            raise ValueError(f"字幕空白、时间倒置或重叠 {path.name}")
        last = end
    if not rows:
        raise ValueError(f"空字幕 {path.name}")
    return rows


def _nearest(cues, start, end):
    lo = max(0, bisect_left(cues, start, key=lambda t: t[0]) - 1)
    hi = bisect_left(cues, end, key=lambda t: t[0]) + 1
    a, b, value = max(
        cues[lo:hi],
        key=lambda v: (
            min(v[1], end) - max(v[0], start),
            -abs(v[0] + v[1] - start - end),
        ),
    )
    return value.replace("\n", " ") if min(b, end) > max(a, start) else "这时没有字幕"


def selected_audio(video, wav, index, folder):
    """A small sidecar keeps browsers on the selected audio without recoding video."""
    import av
    import subprocess
    from tempfile import TemporaryDirectory
    from ..align import ffmpeg, child_env

    with av.open(str(video)) as source:
        count = len(source.streams.audio)
        if not 1 <= index <= count:
            raise ValueError("选中的音轨已不存在，请重新选择。")
        if count == 1:
            return None
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"复听音轨-{index:02d}.m4a"
    with TemporaryDirectory(dir=folder, prefix=".audition-") as tmp:
        part = Path(tmp)/"track.m4a"
        proc=subprocess.run([str(ffmpeg()),"-nostdin","-loglevel","error",
                             "-i",str(wav),"-map","0:a:0","-vn","-c:a","aac","-b:a","64k",
                             "-map_metadata","-1",str(part)],check=False,capture_output=True,
                            env=child_env(),creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if proc.returncode or not part.is_file():
            raise ValueError("选中音轨的复听文件生成失败。")
        part.replace(target)
    return target


def build(
    video: Path,
    tracks: list[tuple[str, Path]],
    output: Path,
    *,
    reference: Path | None = None,
    cc: Path | None = None,
    prefer_last: bool = False,
    terms=(),
    title="",
    checks=(),
    suggestions=(),
    disputes=(),
    envelope=None,
    reviewer="",
    position=sidecar.DEFAULT_POSITION,
    caption_lengths=None,
    clocks=None,
    preserve_layout=False,
    allow_single=False,
    original_cues=None,
    stop_maps=None,
    preview_sound=None,
    audio_index=1,
    double_stops=False,
    gap_ms=DEFAULT_GAP_MS,
):
    """Use stable cue and track identifiers so switching a pair does not erase notes."""
    if cc is not None:
        # Append only at delivery. The original model track IDs keep their
        # meaning and no reference text enters transcription or arbitration.
        tracks = [*tracks, ("原片 CC", cc)]
    if not video.is_file() or not (1 if allow_single else 2) <= len(tracks) <= 20:
        raise ValueError("需要本地视频和 2 至 20 份 SRT")
    if len({n.strip() for n, _ in tracks}) != len(tracks) or any(
        not n.strip() for n, _ in tracks
    ):
        raise ValueError("字幕名称需要非空且唯一")
    if output.suffix.lower() != ".html" or output.resolve() in {
        v.resolve() for v in [video, reference, *(t for n, t in tracks)] if v
    }:
        raise ValueError("请输出到独立的 HTML 文件")

    def link(p):
        try:
            relative = os.path.relpath(p.resolve(), output.parent.resolve())
        except ValueError:
            # A local HTML page may point to media on a different Windows drive.
            # The path belongs to this user's private viewing page only.
            return p.resolve().as_uri()
        return quote(Path(relative).as_posix(), safe="/")

    from .. import typeset

    ordered = {}
    layouts = {}
    for i, (name, path) in enumerate(tracks):
        seq = _read(path)
        if original_cues and path in original_cues:
            raw = original_cues[path]
            if bridge(raw, gap_ms) != seq:
                raise ValueError("成稿已发生变化，请重新生成复听页。")
            seq = raw
        layouts[chr(97 + i)] = typeset.compile_rows(
            seq, terms=terms, clock=(clocks or {}).get(path)
        )
        ass = path.with_suffix(".ass")
        ordered[chr(97 + i)] = dict(
            name=name.strip(),
            cues=seq,
            srt=link(path),
            ass=link(ass) if ass.is_file() else None,
        )
        if stop_maps and path in stop_maps and path != cc:
            ordered[chr(97 + i)]["sentenceBreaks"] = stop_maps[path]
    ref = _read(reference) if reference else []
    # Preserve model-only speech in gaps even if the source omitted a sentence.
    windows = {(a, b): t for a, b, t in ref}
    for track in ordered.values():
        for a, b, _ in track["cues"]:
            if not ref or _nearest(ref, a, b) == "这时没有字幕":
                windows.setdefault((a, b), "")
    flags = []
    for i, ((a, b), word) in enumerate(sorted(windows.items()), 1):
        clips = {key: _nearest(t["cues"], a, b) for key, t in ordered.items()}
        states = {
            key: bool(word and letters(s) == letters(word) and not numeric_difference(s, word))
            for key, s in clips.items()
        }
        used = any(
            term and term in phrase
            for term in terms
            for phrase in [word, *clips.values()]
        )
        flags.append(
            dict(
                i=i,
                start=a,
                end=b,
                word=word,
                clips=clips,
                states=states,
                tags=["专名"] if used else [],
                history=False,
                review={},
            )
        )
    # Assign a check to a single nearest card. Never renumber cues or change
    # the identity used by existing local notes when the review changes.
    for check in checks:
        lo, hi = check["start"], check["end"]
        if not 0 <= lo < hi or not check.get("reasons"):
            continue
        start = max(
            0, bisect_left(flags, lo, key=lambda q: q["start"]) - len(ordered) - 1
        )
        stop = bisect_left(flags, hi, key=lambda q: q["start"]) + 1
        near = max(
            flags[start:stop],
            key=lambda q: (
                min(hi, q["end"]) - max(lo, q["start"]),
                -abs(lo + hi - q["start"] - q["end"]),
            ),
        )
        if min(hi, near["end"]) + 0.25 < max(lo, near["start"]):
            continue
        target = near["review"].setdefault("a", dict(state="check", alerts=[]))
        target["alerts"] = list(dict.fromkeys(target["alerts"] + check["reasons"]))
    identity = [video.name, [(t["name"], t["cues"]) for t in ordered.values()], ref]
    key = sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    data = dict(
        source=key,
        bridgeMs=checked_gap(gap_ms),
        bridgeMaxMs=MAX_GAP_MS,
        assHeader=sidecar.HEADER,
        captionPosition=sidecar.position(*position),
        captionLengths=typeset.profile(caption_lengths),
        doubleStops=bool(double_stops),
        preserveLayout=bool(preserve_layout),
        layoutPlans=layouts,
        envelope=envelope or {},
        reviewer=reviewer,
        video=link(video),
        tracks=ordered,
        flags=flags,
        hasReference=bool(ref),
        status={"check": "机器检查"},
        finalReview=bool(checks or suggestions or reviewer and envelope),
        hasChecks=any("a" in q["review"] for q in flags),
        causes={},
        hasTerms=bool(terms),
    )
    if preview_sound is not None:
        data["previewAudio"] = link(preview_sound)
        data["audioIndex"] = audio_index
    if cc is not None:
        data["referenceTrack"] = next(reversed(ordered))
    if prefer_last:
        data["preferredTrack"]=chr(97+len(ordered)-1-int(cc is not None))
    if prefer_last and ordered[data["preferredTrack"]]["name"] == "同稿 · 单行":
        data["singleTrack"] = data["defaultTrack"] = data["preferredTrack"]
    if suggestions:
        data["suggestions"] = list(suggestions)
    if disputes:
        data["disputes"] = list(disputes)
    previous = note_predecessor(output, data)
    if previous:
        data["previousNotes"] = previous
    return render_document(output, title or video.stem, data)


def render_document(output, title, data):
    """Render a local player without modifying any cue or review identifier."""
    source = json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )

    def read(name):
        return (HERE / name).read_text("utf-8")

    panel = "\n".join(
        read(f)
        for f in (
            "review_particles.js",
            "review_alignment.js",
            "compare_notes.js",
            "compare_panel.js",
            "compare_doubts.js",
            "placement.js",
            "typeset.js",
            "timing.js",
        )
    )
    document = (
        read("compare.html")
        .replace("</main>", "</main>" + read("timing.html"))
        .replace("@@PLAY@@", read("compare_video.js")+"\n"+read("fullscreen.js"))
        .replace("@@PANEL@@", panel)
        .replace("@@EXTRA_CSS@@", "\n".join(
            read(file) for file in ("compare.css", "timing.css", "quick_review.css", "typeset.css")
        ))
        .replace("@@TITLE@@", html.escape(title).replace("@", "&#64;"))
        .replace("@@DATA@@", source.replace("<", "\\u003c"))
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8", newline="\n")
    return output


def main():
    p = argparse.ArgumentParser(description="已有 SRT 双轨对照与复听，离线生成 HTML")
    p.add_argument("video", type=Path)
    p.add_argument(
        "--track", nargs=2, metavar=("名称", "文件.srt"), action="append", required=True
    )
    p.add_argument("--reference", type=Path)
    p.add_argument("--cc", type=Path, help="追加原片 CC 文件（SRT），默认显示在第二轨，只作对照")
    p.add_argument("--term", action="append", default=[])
    p.add_argument("--title", default="")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    print(
        build(
            a.video,
            [(n, Path(s)) for n, s in a.track],
            a.output,
            reference=a.reference,
            cc=a.cc,
            terms=a.term,
            title=a.title,
        )
    )


if __name__ == "__main__":
    main()
