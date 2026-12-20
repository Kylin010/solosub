"""Positioned ASS sidecars. Plain SRT remains independent of screen layout."""

import re

DEFAULT_POSITION = (50, 4)

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Commentary,Microsoft YaHei,42,&H00F6FCFF,&H00F6FCFF,&H08080505,&H82040000,-1,0,0,0,100,100,0,0,1,2.4,1.6,8,86,86,30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def stamp(cs):
    mins, t = divmod(cs, 6000)
    h, m = divmod(mins, 60)
    return f"{h}:{m:02}:{t // 100:02}.{t % 100:02}"


def position(x, y):
    if any(type(v) is not int or not 0 <= v <= 100 for v in (x, y)):
        raise ValueError("字幕横向和纵向位置均需为 0 至 100 的整数。")
    return x, y


def read_position(source):
    match = re.search(r"(?m)^; SoloSub-position: (\d{1,3}),(\d{1,3})\s*$", source)
    return position(*map(int, match.groups())) if match else DEFAULT_POSITION


def pos_tag(text, x, y):
    """Percentages of available travel, clamped for multiline captions at edges."""
    if (x, y) == DEFAULT_POSITION:
        return ""
    lines = text.split("\n")
    width = min(1264, max(sum(26 if ord(c) < 128 else 44 for c in s) for s in lines))
    height = min(704, len(lines) * 54)
    left = 8 + width / 2 + (1264 - width) * x / 100
    top = 8 + (704 - height) * y / 100
    return r"{\an8\pos(%d,%d)}" % (int(left + 0.5), int(top + 0.5))


def render(seq, x=50, y=4):
    header = HEADER
    if position(x, y) != DEFAULT_POSITION:
        header = header.replace(
            "[Script Info]\n", f"[Script Info]\n; SoloSub-position: {x},{y}\n"
        )
    rows = [header]
    prev = 0
    for start, end, t in seq:
        a = max(prev, (round(start * 1000) + 5) // 10)
        b = max(a + 1, (round(end * 1000) + 5) // 10)
        body = t.replace("{", "｛").replace("}", "｝").replace("\r", "")
        body = re.sub(r"\\(?=[Nnh])", "＼", body).replace("\n", r"\N")
        rows.append(
            f"Dialogue: 0,{stamp(a)},{stamp(b)},Commentary,,0,0,0,,{pos_tag(t, x, y)}{body}\n"
        )
        prev = b
    return "".join(rows)
