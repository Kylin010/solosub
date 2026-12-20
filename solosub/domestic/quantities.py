"""Conservative numerical display and comparison, separate from word timing."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from ..captions import letters, voting_body
from .numeric_units import (
    APPROX_PAIRS as _APPROX,
    CN_NUM as _N,
    DIGIT as _DIGIT,
    MetricContext,
    carryover_metric_numbers,
    is_protected,
    normalize_general,
    normalize_unit,
    protected_spans,
    read_chinese_number as read_value,
)

_POWERS = {"千": 1000, "百": 100, "十": 10}
# "几个", "一代", "一块芯片" and general narration remain Chinese.
_UNIT = (
    r"(?:[KMGT]i?B(?:/s)?|[kKMGT]?bps|[kKMGT]?b/s|[kMGT]Hz|[kMGT]赫(?:兹)?|吉赫(?:兹)?|兆赫(?:兹)?|"
    r"TOPS|[KMGT]?FLOPS|FPS|tokens?(?:/s)?|bit(?:s)?|[mk]?W|[kMGT]|"
    r"纳秒|微秒|毫秒|纳米|毫米|平方毫米|厘米|英寸|摄氏度|瓦特|瓦|帧|"
    r"线程|位宽|位总线|位的位宽|组核心|比特(?!币)|个(?:核心|超大核|大核|小核|[SPE]核|线程)|"
    r"核心|核(?!酸|桃|电|查|对|实|验)|倍|元|块钱|分贝|百分点|%|％)"
)
# Restrict identifiers to common hardware designators. A phrase such as CPU一直
# must not turn into CPU1直. Don't join a decimal point to the next model.
_MODEL = r"(?:LPDDR|DDR|GDDR|INT|FP|BF|RTX|GTX|RX|SPEC|Cinebench|Geekbench|[AMNHXRL])"
_MODEL_NUM = re.compile(rf"(?<![a-zA-Z])(?P<model>{_MODEL})[ \t]*(?P<n>[{_N}]+)(?![{_N}\d])", re.I)
_NUM = rf"(?:\d+(?:\.\d+)?|[{_N}]+(?:点[{_DIGIT}]+)?)"
_SCORE = re.compile(
    rf"(?<![{_N}万亿点第几\d.])(?P<n>{_NUM})[ \t]*分"
    r"(?!钟|之|秒|钱|米|贝|时|配|析|类|开|割|摊|散|红|解|别|辨|量|支|区|寸|组)"
)
_RATING = re.compile(
    r"(?:打分|评分|总分|满分|及格分|得分|分数|扣分|加分|单项|考了|考到|得了|拿到|打(?:了|到|个|一个)?$|给(?:它|他|她|这家店)?(?:了|个|一个)?$)"
)
_CURRENCY = r"(?:人民币|新台币|美元|欧元|日元|港元|港币|泰铢|铢|块钱|元(?!素|年|旦|气|组|件|音|函数|空间|宇宙|化))"
_COST = re.compile(
    r"价格|售价|卖价|单价|报价|原价|多少钱|定价|标价|花费|人民币|泰铢|美元|日元|港币|块钱"
)
_AMOUNT = re.compile(
    rf"(?<![第几\d点{_N}万亿])(?P<number>[{_N}万]+(?:点[{_DIGIT}]+)?)(?P<unit>{_CURRENCY})?(?![亿\d{_N}万])"
)
_SCALED = re.compile(
    rf"(?<![第几数逾成{_N}万亿点\d.])(?P<n>[{_N}]+(?:点[{_DIGIT}]+)?)"
    rf"(?P<scale>万亿|亿|万)(?={_CURRENCY}|像素|美金|观众|用户|播放|次|人|股|台|件|吨|套|部|辆|份|册|毫安时|mAh|流明|尼特|nits|公里|米|千瓦|瓦)"
)
_AMOUNT_WITHOUT_UNIT = re.compile(
    rf"(?P<prefix>花了?|要价|售价|标价|卖了?)(?P<n>[{_N}]+)(?=买|购买|入手|拿下)"
)
_TECH = re.compile(
    rf"(?<![{_N}万亿几第.点,])(?P<n>{_NUM})[ \t]*(?P<unit>{_UNIT})(?![a-zA-Z0-9])", re.I
)
_DECIMAL = re.compile(rf"(?<![{_N}万亿几点第\d.])[{_N}]+点[{_DIGIT}]+(?![{_N}万亿\d])")
_SERIES = re.compile(rf"(?<![{_N}])[{_DIGIT}]{{3,8}}(?![{_N}])")
_SEPARATOR = re.compile(r"[\s，。！？、：；,;!?…]+")
_MODEL_SUFFIX = re.compile(
    r"(?<![a-zA-Z0-9])([AMX]\d{1,3})[ \t]*(Pro|Max|Ultra|Plus|mini)(?![a-zA-Z])"
)
_LABEL_GAP = re.compile(rf"(?<![A-Za-z])([AMX][{_DIGIT}])(?=两倍)")
_CONFIG = re.compile(
    rf"(?<![{_N}\d])([{_N}]{{1,3}}(?:加[{_N}]{{1,3}}){{1,4}})(?=核|规模|的处理器|的核心)"
)
_MODEL_SHAPE = re.compile(r"(?<![A-Za-z0-9])([A-Z])(\d{1,2})[ \t]+(\d{3,4}[A-Z])(?![A-Za-z0-9])")
_MODEL_JOINED = re.compile(r"((?<![A-Za-z0-9])[A-Z]|叉)(\d{1,2}[ \t]*\d{3,4}[A-Z])(?![A-Za-z0-9])")
_AMBIGUOUS_SUFFIXES = tuple("直样起下定共个些种倍次代般旦边台款点切致步半") + ("部分",)


def scores(text):
    """A rating needs context. Don't reformat clocks, minutes, fractions or 十分好."""

    def replace(m):
        before, after = text[: m.start()], text[m.end() :]
        if not (
            _RATING.search(before[-15:])
            or re.match(r"(?:算是?|就是?|是|为|才算)?(?:个)?(?:及格分|满分|及格线)", after)
        ):
            return m[0]
        if m["n"] in _APPROX or before.endswith(("小时", "点", "时")):
            return m[0]
        value = read_value(m["n"])
        if (
            not value
            or m["n"] == "十"
            and after.startswith(("好", "不", "满意", "喜欢", "值得", "高", "低"))
        ):
            return m[0]
        return value + " 分"

    return _SCORE.sub(replace, text)


def price_breaks(records):
    """Keep a qualifier such as '国内' with the following price."""
    for first, second in zip(records, records[1:]):
        text = first["selected"]
        if not _COST.search(text) or second["start"] - first["end"] > 1.25:
            continue
        match = re.search(rf"(?<=[{_N}\d万])[，。](国内|国外|本地|当地|海外|这边|那边)[。]$", text)
        if not match or not re.match(rf"[{_N}]+万|[0-9]{{4,}}", second["selected"]):
            continue
        prior = text[: match.start()]
        prior = re.sub(rf"({_CURRENCY})，(?=看看|再看|看下|接着看)", r"\1。", prior)
        first.update(before_price_break=text, selected=prior + "。" + match[1])


def _price_value(spoken, anchors):
    """Resolve a shortened price only with explicit digits on both time tracks."""
    if spoken.count("万") > 1 or spoken in _APPROX:
        return None
    base, wan, tail = spoken.partition("万")
    high = read_value(base)
    if not high or not wan and "." in high:
        return high
    if "." in high or int(high) == 0:
        return None
    offset = int(high) * 10000 if wan else 0
    lower = tail if wan else base
    if not lower:
        return str(offset)
    low = read_value(lower)
    if low is not None and (not wan or "千" in lower or lower.startswith(("零", "〇"))):
        return str(offset + int(low)) if "." not in low else None
    # Example: a final isolated digit after 千 is the hundreds digit only
    # when both local readings explicitly supplied the corresponding zeros.
    if not anchors:
        return None
    if re.fullmatch(r"[一二两三四五六七八九][百千][一二三四五六七八九]", lower):
        candidate = (
            offset
            + int(read_value(lower[:2]))
            + int(read_value(lower[-1])) * (_POWERS[lower[1]] // 10)
        )
    elif wan and re.fullmatch(r"[一二三四五六七八九]", lower):
        candidate = offset + int(read_value(lower)) * 1000
    else:
        return None
    return (
        str(candidate)
        if len(anchors) == 2 and all(str(candidate) in nums for nums in anchors)
        else None
    )


def _written_amount(match):
    raw = match["n"]
    if raw in _APPROX or raw.startswith(("百", "千")):
        return match[0]
    if (
        raw == "两"
        and match["scale"] == "万"
        and not re.match(_CURRENCY, match.string[match.end() :])
    ):
        return match[0]
    value = read_value(raw)
    if not value:
        return match[0]
    return value + match["scale"]


def quoted_values(text, context):
    """Keep the spoken scale. Avoid treating idioms or approximate ranges as prices."""
    spans = protected_spans(text)

    def scaled(m):
        return m[0] if is_protected(m.start(), m.end(), spans) else _written_amount(m)

    value = _SCALED.sub(scaled, text)
    spans = protected_spans(value)

    def quote(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        cost = read_value(m["n"])
        if cost and len(cost) >= 3:
            return m["prefix"] + f"{int(cost):,}"
        return m[0]

    value = _AMOUNT_WITHOUT_UNIT.sub(quote, value)
    if re.search("市值|成交额|营收|估值|总额|销量|售价|货款|股价|票房", context):
        spans = protected_spans(value)

        def macro(m):
            return m[0] if is_protected(m.start(), m.end(), spans) else _written_amount(m)

        value = re.sub(
            rf"(?<![第几数成{_N}万亿点\d.])(?P<n>[{_N}]+(?:点[{_DIGIT}]+)?)(?P<scale>万亿|亿)(?=以上|左右|[。，！？、\n]|$)",
            macro,
            value,
        )
    return value


def prices(text, context, start, end, clocks):
    nearby = bool(_COST.search(context))
    spans = protected_spans(text)

    def replace(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        spoken, unit = m["number"], m["unit"] or ""
        if not unit and not (
            nearby
            and "万" in spoken
            and re.match(r"^(?:$|[，。？！,!?、\n]|吗|嘛|啊|呢|吧|左右)", text[m.end() :])
        ):
            return m[0]
        if spoken == "两" or not any(c in _DIGIT + "十" for c in spoken):
            return m[0]
        value = _price_value(spoken, ())
        if value is None and clocks:
            anchors = []
            for k in ("qwen", "sensevoice"):
                local = "".join(
                    v["text"]
                    for v in clocks.get(k, ())
                    if start - 0.1 <= (v["start"] + v["end"]) / 2 < end + 0.1
                )
                anchors.append(re.findall(r"\d+(?:\.\d+)?", local))
            value = _price_value(spoken, anchors)
        if not value:
            return m[0]
        whole, dot, tail = value.partition(".")
        return f"{int(whole):,}" + dot + tail + (" " + unit if unit else "")

    formatted = _AMOUNT.sub(replace, text)
    if nearby:
        formatted = re.sub(
            r"(?<![第几\d一二三四五六七八九十])一T(?=的价格|的售价|多少钱)", "1T", formatted
        )
        formatted = re.sub(r"(国内|国外|本地|当地|海外)(?=\d{1,3},\d{3})", r"\1 ", formatted)
    return formatted


def model_forms(cues):
    """Learn the spacing of multi-part designators from repeated explicit mentions."""
    found = Counter(m.groups() for _, _, line in cues for m in _MODEL_SHAPE.finditer(line))
    variants = {}
    for (prefix, series, sku), count in found.items():
        key = prefix + series + sku
        if key in variants or count < 2:
            variants[key] = None
        else:
            variants[key] = prefix + series + " " + sku
    return {key: v for key, v in variants.items() if v}


def present(cues, *, technical_video=False, confirmed=(), clocks=None):
    """Run only on the release track after speech alignment. Log reversible edits."""
    edits = []
    forms = model_forms(cues) if technical_video else {}
    metric = MetricContext()
    for idx, cue in enumerate(cues):
        raw = cue[2]
        context = "".join(t for a, b, t in cues[max(0, idx - 2) : idx + 1] if b >= cue[0] - 8)
        new = prices(quoted_values(scores(raw), context), context, cue[0], cue[1], clocks)
        if technical_video:
            new = technical(new, context)

            def style(m):
                label, number = m.groups()
                number = "".join(number.split())
                if label == "叉":
                    key = "X" + number
                    if key not in forms or not any(
                        cue[0] < end and start < cue[1] and forms[key] in evidence
                        for start, end, evidence in confirmed
                    ):
                        return m[0]
                    if (
                        m.start()
                        and m.string[m.start() - 1].isascii()
                        and m.string[m.start() - 1].isalpha()
                    ):
                        return " " + forms[key]
                else:
                    key = label + number
                return forms.get(key, m[0])

            if forms:
                new = _MODEL_JOINED.sub(style, new)
        else:
            new = normalize_general(new, context)
        new = carryover_metric_numbers(new, metric, start=cue[0], end=cue[1])
        if new != raw:
            edits.append(dict(at=cue[0], before=raw, display=new))
            cue[2] = new
    return edits


_BIT_FIELD = re.compile(
    rf"(?<![A-Za-z0-9])([A-Za-z]{{2,12}})(?=(?:\d{{1,3}}|[{_N}]{{1,4}})[ \t]*(?:比特(?!币)|bits?(?![a-z])))",
    re.I,
)


def space_bit_width(text):
    """Separate the preceding tool name from a bit width, not digits in a dtype."""

    def split(m):
        if m[1].upper() in {"INT", "UINT", "QINT", "FP", "BF", "FLOAT", "BFP", "NF"}:
            return m[0]
        return m[1] + " "

    text = _BIT_FIELD.sub(split, text)
    return re.sub(r"(?<=\d)(bits?)(?=量化)", r"\1 ", text, flags=re.I)


def technical(text, context=""):
    """Normalize only high-confidence numeric slots. Never add or convert a unit."""

    def identifier(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw = m["n"]
        number = read_value(raw)
        rest = m.string[m.end() :]
        if number is None or "两" in raw or rest.startswith(_AMBIGUOUS_SUFFIXES):
            return m[0]
        sep = (
            " "
            if m["model"].casefold() in ("spec", "cinebench", "geekbench", "rtx", "gtx", "rx")
            else ""
        )
        return m["model"] + sep + number

    def quantity(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_n = m["n"]
        value = read_value(raw_n)
        if value is None or raw_n in _APPROX:
            return m[0]
        unit = m["unit"]
        # Preserve spacing already formatted by prices() (e.g. "500 元", "10,000 元").
        if raw_n.isdigit() and unit in ("元", "块钱") and " " in m[0]:
            return m[0]
        if raw_n == "两":
            if re.search(r"[A-Za-z]\d+$", m.string[: m.start()]):
                return " " + m[0]
            return m[0]
        if (
            len(unit) == 1
            and unit.isascii()
            and m.end() < len(m.string)
            and m.string[m.end()] in _N
        ):
            return m[0]
        if m.start() > 0 and m.string[m.start() - 1].isdigit() and raw_n[0] in _N:
            # Do not collapse a model identifier and a multiplier into one value.
            if unit != "倍" or not re.search(r"[A-Za-z]\d+$", m.string[: m.start()]):
                return m[0]
            return " " + value + unit
        # Keep spoken "一" natural on general Chinese units such as 一个核心 / 一倍.
        if raw_n == "一" and (unit == "倍" or unit.startswith("个")):
            return m[0]
        # G after a number can mean capacity, a network standard or clock speed.
        return value + normalize_unit(unit)

    def decimal(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        if re.match(r"点|钟|分|秒|小时|刻|天|成|左右|个|起床|开|睡|出发", m.string[m.end() :]):
            return m[0]
        return read_value(m[0]) or m[0]

    def series(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        # Standalone serial numbers, e.g. a GPU read digit by digit.
        return (read_value(m[0]) or m[0]) if any(c in "零〇幺" for c in m[0]) else m[0]

    def configuration(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        parts = [read_value(v) for v in m[0].split("加")]
        return "+".join(parts) if all(parts) else m[0]

    spans = protected_spans(text)
    value = _CONFIG.sub(configuration, text)
    value = normalize_general(value, context)
    value = _LABEL_GAP.sub(r"\1 ", value)
    spans = protected_spans(value)
    value = _MODEL_NUM.sub(identifier, value)
    value = _MODEL_SUFFIX.sub(r"\1 \2", value)
    spans = protected_spans(value)
    value = _TECH.sub(quantity, value)
    spans = protected_spans(value)
    value = _DECIMAL.sub(decimal, value)
    spans = protected_spans(value)
    return space_bit_width(_SERIES.sub(series, value))


_DATA_UNIT = re.compile(
    r"(?<=\d)[ \t]*(?P<scale>[kKmMgGtTpP](?:i)?)?(?P<base>[bB])(?P<rate>ps|/s)?(?![A-Za-z0-9])"
)


def _measurement_case(text):
    """Fold ordinary text, retaining the bit/byte symbol and binary prefix."""
    pieces = []
    start = 0
    for match in _DATA_UNIT.finditer(text):
        pieces.append(text[start : match.start()].casefold())
        pieces.append(
            (match["scale"] or "").lower() + match["base"] + ("/s" if match["rate"] else "")
        )
        start = match.end()
    pieces.append(text[start:].casefold())
    return "".join(pieces)


def comparison_key(text):
    """Keep meaningful measurement distinctions through the agreement check."""
    rendered = _measurement_case(technical(scores(unicodedata.normalize("NFKC", text))))
    rendered = re.sub(r"(?<=\d)[\s、，,;；]+(?=\d)", "|", rendered)
    return _SEPARATOR.sub("", rendered).replace("−", "-")


def numeric_difference(first, second):
    """Catch distinct numbers or units that punctuation/case folding can hide."""
    if _data_dispute(first, second):
        return True
    if not (re.search(r"\d", first) and letters(first) == letters(second)):
        return False
    return figures(first) != figures(second)


def _data_dispute(first, second):
    if first == second or not (re.search("[bB]", first) and re.search("[bB]", second)):
        return False
    a, b = comparison_key(first), comparison_key(second)
    return a != b and a.casefold() == b.casefold()


def figures(text):
    return tuple(re.findall(r"[+-]?\d+(?:\.\d+)?%?", comparison_key(text)))


def confirm_numeric(row, event, *, independent):
    """A punctuation-only value change needs two agreeing, independent rereads."""
    if event.get("route") != "main":
        return
    base = event["selected"]
    peer = next(
        (
            t
            for lane in ("omni", "seed")
            if (t := row["texts"].get(lane)) and numeric_difference(base, t)
        ),
        None,
    )
    if not peer:
        return
    clear = event.get("confirmation", {})
    for candidate in (base, peer):
        if independent and all(
            voting_body(comparison_key(clear.get(k, ""))) == voting_body(comparison_key(candidate))
            for k in ("seed", "omni")
        ):
            if candidate != base:
                event.update(
                    before_number=base,
                    selected=candidate,
                    changed=True,
                    number_support=["seed", "omni"],
                )
            return
    label = "核对比特 b 与字节 B" if _data_dispute(base, peer) else "核对小数点、百分号或正负号"
    if label not in event.setdefault("reasons", []):
        event["reasons"].append(label)
