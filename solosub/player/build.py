"""Build the offline Chinese subtitle editor. Only metadata and cues are read."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "outputs" / "player-data.json"
OUTPUT = HERE.parents[1] / "outputs" / "字幕校对台.html"


def _ms(seconds: object, key: str) -> int:
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{key} 应为以秒为单位的非负有限数值")
    # Match caption_layout.timestamp even for half-millisecond ties.
    return round(seconds * 1000)


def _text(value: object, key: str, required: bool = True) -> str:
    if not isinstance(value, str) or required and not value.strip():
        raise ValueError(f"{key} 应为{'非空' if required else ''}文本")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _url(value: object, key: str) -> str:
    path = _text(value, key).replace("\\", "/")
    if ":" in path or path.startswith("/") or ".." in path.split("/") or "\x00" in path:
        raise ValueError(f"{key} 只能指向交付目录下的相对文件")
    return quote(path, safe="/")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def prepare(data: dict) -> list[dict]:
    if not isinstance(data.get("videos"), list) or not data["videos"]:
        raise ValueError("需要至少一条视频数据")
    videos = []
    seen = set()
    for video in data["videos"]:
        ident = _text(video["id"], "id")
        if ident in seen:
            raise ValueError(f"视频 id 重复 {ident}")
        seen.add(ident)
        cues = []
        for index, cue in enumerate(video["cues"], 1):
            key = f"{ident} 第 {index} 句"
            a = _ms(cue["a"], f"{key} 开始")
            b = _ms(cue["b"], f"{key} 结束")
            if b <= a or (cues and a < cues[-1]["a"]):
                raise ValueError(f"{key} 时间码无效或顺序错误")
            t = _text(cue["t"], key)
            if any(not line.strip() for line in t.split("\n")):
                raise ValueError(f"{key} 含空白行，无法导出为 SRT")
            flag = cue.get("flag", False)
            if flag not in (False, True):
                raise ValueError(f"{key} flag 应为布尔值")
            alt = _text(cue.get("alt") or "", key + " 参考", required=False)
            reasons = [
                _text(reason, key + " 原因") for reason in (cue.get("reasons") or [])
            ]
            cues.append(
                dict(
                    a=a,
                    b=b,
                    t=t,
                    flag=bool(flag),
                    alt=alt,
                    reasons=reasons,
                    priority=bool(cue.get("priority", False)),
                    **({"review_onset": True} if cue.get("review_onset") is True else {}),
                )
            )
        if not cues:
            raise ValueError(f"{ident} 没有可校对的字幕")
        filename = _text(video["file"], ident + " file").replace("\\", "/")
        name = _text(video["name"], ident + " name")
        signature = hashlib.sha256(
            _json(
                [
                    ident,
                    video.get("bv"),
                    [[c["a"], c["b"], c["t"], c["flag"]] for c in cues],
                ]
            ).encode("utf-8")
        ).hexdigest()[:24]
        videos.append(
            dict(
                id=ident,
                name=name,
                title=_text(video.get("title") or name, ident + " title"),
                category=_text(
                    video.get("category") or "", ident + " category", required=False
                ),
                bv=_text(video.get("bv") or "", ident + " bv", required=False),
                audio=_url(video["audio"], ident + " audio"),
                file=_url(filename, ident + " file"),
                stem=Path(filename).stem,
                duration=max(
                    _ms(video["duration"], ident + " duration"),
                    max(c["b"] for c in cues),
                ),
                cues=cues,
                signature=signature,
            )
        )
    return videos


def render(data: dict) -> str:
    videos = prepare(data)
    # Script-data context. A literal closing tag in a subtitle must remain plain text.
    payload = (
        _json(videos)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    page = (HERE / "page.html").read_text(encoding="utf-8")
    for token, part in (
        ("@@CSS@@", (HERE / "style.css").read_text(encoding="utf-8")),
        ("@@JS@@", (HERE / "player.js").read_text(encoding="utf-8")),
        ("@@DATA@@", payload),
    ):
        if page.count(token) != 1:
            raise ValueError(f"模板占位符异常 {token}")
        page = page.replace(token, part, 1)
    return page


def main() -> None:
    data = json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    html = render(data)
    OUTPUT.parent.mkdir(exist_ok=True, parents=True)
    OUTPUT.write_text(html, encoding="utf-8", newline="\n")
    count = sum(len(v["cues"]) for v in data["videos"])
    print(
        f"{len(data['videos'])} 条视频，{count} 句字幕，{OUTPUT.stat().st_size:,} 字节"
    )
    print(OUTPUT)


if __name__ == "__main__":
    main()
