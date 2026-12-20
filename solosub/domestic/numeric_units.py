"""General Chinese-to-Arabic numeric display normalization and short-window metric carryover.

Designed as a pure display layer after alignment and voting:
- Preserves spoken unit distinctions (Mbps / Mb/s vs MB/s vs MiB/s, 兆比特/秒 vs 兆字节/秒).
- Never converts unit scales or invents unspoken units.
- Protects idioms, colloquial phrasing (两/一个/几), fuzzy ranges, brands, titles,
  ordinals, internet slang, years, and spoken fractional prices such as 37块88.
- Allows short-window, same-domain metric carryover across adjacent cues without
  leaking across scene changes or unrelated prose.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

DIGIT = "零〇幺一二两三四五六七八九"
CN_NUM = DIGIT + "十百千"
_DIGITS = str.maketrans(DIGIT, "0011223456789")
_POWERS = {"千": 1000, "百": 100, "十": 10}

APPROX_PAIRS = frozenset(
    {"一二", "一两", "二三", "两三", "三四", "三五", "四五", "五六", "六七", "七八", "八九"}
)

_NUM_EXPR = rf"(?:\d+(?:\.\d+)?|[{CN_NUM}]+(?:点[{DIGIT}]+)?)"
_CN_EXPR = rf"[{CN_NUM}]+(?:点[{DIGIT}]+)?"

# Leave the prefix and especially b/B intact. Never casefold a bit into a byte.
_ALIASES = {
    "g赫": "GHz",
    "g赫兹": "GHz",
    "吉赫": "GHz",
    "吉赫兹": "GHz",
    "m赫": "MHz",
    "m赫兹": "MHz",
    "兆赫": "MHz",
    "兆赫兹": "MHz",
    "k赫": "kHz",
    "k赫兹": "kHz",
    "千赫": "kHz",
    "千赫兹": "kHz",
    "赫兹": "Hz",
    "hz": "Hz",
    "khz": "kHz",
    "mhz": "MHz",
    "ghz": "GHz",
    "thz": "THz",
    "tops": "TOPS",
    "db": "dB",
    "dba": "dBA",
    "dbm": "dBm",
    "mah": "mAh",
    "kwh": "kWh",
    "um": "μm",
    "比特": "bit",
    "％": "%",
}


def normalize_unit(unit: str) -> str:
    """Preserve explicit units, including Mb/s, MBps, MiB/s and mW."""
    if re.fullmatch(r"[kKmMgGtT]?[bB]ps", unit):
        prefix = unit[:-3].upper().replace("K", "k")
        return prefix + unit[-3:]
    if re.fullmatch(r"[kKmMgGtT][iI][bB](?:/s)?", unit):
        return unit[0].upper() + "i" + unit[2:]
    if re.fullmatch(r"[kKmMgGtT]?[bB](?:/s)?", unit):
        return unit
    if unit in ("mHz", "mAh", "MWh", "mWh", "mW", "MW", "kWh", "mPa", "MPa"):
        return unit
    if re.fullmatch(r"[kmgpt]?flops", unit, re.I):
        return unit.upper()
    return _ALIASES.get(unit.lower(), unit)


def read_chinese_number(raw: str) -> str | None:
    """Parse spoken digits strictly; refuse colloquial elisions such as 三千五 or 七八十."""
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return raw
    left, point, right = raw.partition("点")
    if not left or point and (not right or any(c not in DIGIT for c in right)):
        return None
    core = left.translate(_DIGITS)
    if core.isdecimal():
        if "两" in left and len(left) > 1:
            return None
        whole = core
    else:
        total = 0
        pending = None
        unit = 10000
        zero = False
        for i, c in enumerate(core):
            if c in _POWERS:
                val = _POWERS[c]
                if val >= unit or (pending is None and not (i == 0 and c == "十")):
                    return None
                if unit < 10000 and unit > val * 10 and not zero:
                    return None
                total += (pending or 1) * val
                unit, pending, zero = val, None, False
            elif c == "0" and pending is None and total and not zero:
                zero = True
            elif c.isdecimal() and c != "0" and pending is None:
                pending = int(c)
            else:
                return None
        if zero and pending is None or (pending and unit > 10 and not zero):
            return None
        whole = str(total + (pending or 0))
    return whole + ("." + right.translate(_DIGITS) if point else "")


# Spans that must never be rewritten by numeric unit or carryover rules.
_PROTECTED = re.compile(
    r"《[^《》\n]{1,40}》"
    r"|(?<![零〇一二三四五六七八九十百千])零零七(?![零〇一二三四五六七八九十百千])"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[ \t]*(?:元|块钱))?"
    r"|\d+块\d{1,2}(?!\d)"
    r"|[一二两三四五六七八九十百千万]+块[一二三四五六七八九]{1,2}(?!\d)"
    r"|[一两二三]米[一二三四五六七八九](?![十百千万\d.])"
    r"|第[零〇一二三四五六七八九十百千万亿\d]+"
    r"|初[一二三四五六七八九十]+"
    r"|(?:高|大|研|老)[一二三四五六七八九十幺]"
    r"|(?:小米|一加(?![二三四五六七八九]核)|(?<![零〇一二两三四五六七八九十])百度|千问|万达|三体|五月天|双十一|双十二|五粮液|七喜|九阳|三只松鼠|百事|一汽|二锅头|五菱|六神|七匹狼|九牧|三九|八马|十月稻田)"
    r"|(?:五五开|三七开|二八开|二八定律|一键三连|一整个|梅开二度|两极反转|四舍五入)"
    r"|(?:七零八落|半斤八两|十万八千里|一日千里|三天两头|三天打鱼|七天七夜|十天半个月|"
    r"一分钱一分货|一分为二|四分五裂|一心一意|一模一样|一刀切|一口气|一瞬间|"
    r"十年寒窗|万无一失|一五一十|八九不离十|三月不知肉味|七月流火|十月怀胎)"
    r"|(?!百分之)[零〇一二两三四五六七八九十百千万]+分之[零〇一二两三四五六七八九十百千万]+"
)


def protected_spans(text: str) -> list[tuple[int, int]]:
    """Return character ranges that numeric normalization must leave verbatim."""
    return [m.span() for m in _PROTECTED.finditer(text)]


def is_protected(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(a < end and start < b for a, b in spans)


# --- General numeric rules (safe for both technical and non-technical videos) ---

_RATIO_CONTEXT = re.compile(
    r"画幅|画面比例|宽高|分辨率|帧|Open Gate|横屏|竖屏|构图|比例|长宽|屏幕|显示器|传感器|裁切|裁剪|[248]K\b",
    re.I,
)
_EXPLICIT_FULLWIDTH_RATIO = re.compile(
    r"(?<![A-Za-z0-9.])(1|2|3|4|5|9|16|21|32|2\.35|2\.39|1\.85)[ \t]*：[ \t]*(1|2|3|4|9|10|16)(?![A-Za-z0-9.])"
)
_RATIO_EXPR = re.compile(
    rf"(?<![{CN_NUM}\d.])(?P<a>{_NUM_EXPR})[ \t]*(?:比|:|：)[ \t]*(?P<b>{_NUM_EXPR})(?![{CN_NUM}\d.])"
)

_CLOCK_COLON = re.compile(
    r"(?<![A-Za-z0-9.:：])([01]?\d|2[0-3])：([0-5]\d)(?:[：:]([0-5]\d))?(?![A-Za-z0-9.:：])"
)
_NON_MINUTE_AFTER = (
    r"(?!钟|之|钱|米|贝|配|析|类|开|割|摊|散|红|解|别|辨|量|支|区|寸|组|"
    r"满|好|重|明|清|值|难|可|感|高|期|方|简|强|厉|稳|流|优|自|合|准|丰)"
)
_CLOCK_ANCHORED = re.compile(
    r"(?P<prefix>上午|下午|早上|早晨|清晨|中午|傍晚|晚上|凌晨|半夜|午夜|明早|今晚|明晚)"
    rf"[ \t]*(?P<h>[{CN_NUM}]{{1,3}})点"
    rf"(?:(?P<m>[{CN_NUM}]{{1,3}})分{_NON_MINUTE_AFTER}(?:(?P<s>[{CN_NUM}]{{1,3}})秒)?|(?P<tail>半|整|钟|一刻|三刻))?"
)
_CLOCK_HM = re.compile(
    rf"(?<![{CN_NUM}万亿几第\d.])(?P<h>[{CN_NUM}]{{1,3}})点"
    rf"(?P<m>[{CN_NUM}]{{1,3}})分{_NON_MINUTE_AFTER}(?:(?P<s>[{CN_NUM}]{{1,3}})秒)?"
)

_DATE_YMD = re.compile(
    rf"(?P<y>\d{{2,4}})年(?P<m>[{CN_NUM}\d]{{1,2}})月(?:(?P<d>[{CN_NUM}\d]{{1,3}})(?P<du>[日号]))?"
)
_DATE_MD = re.compile(
    rf"(?<![{CN_NUM}\d第几每上下这那正腊双])(?P<m>[{CN_NUM}\d]{{1,2}})月(?P<d>[{CN_NUM}\d]{{1,3}})(?P<du>[日号])"
)
_DATE_MONTH = re.compile(rf"(?<![{CN_NUM}\d第几每上下这那])(?P<m>[{CN_NUM}]{{1,2}})月份")

_PERCENT = re.compile(rf"百分之(?P<n>{_NUM_EXPR})(?![点{CN_NUM}万亿\d])")

_RESOLUTION_K = re.compile(
    rf"(?<![{CN_NUM}\d.])(?P<n>[{CN_NUM}\d]{{1,3}})[ \t]*[Kk]"
    rf"(?=[ \t]*(?:\d|[{CN_NUM}]|的|视频|分辨率|录制|画面|画质|屏幕|显示器|输出|拍摄|剪辑|导出|[，。！？、]|$))"
)
_RESOLUTION_P = re.compile(
    rf"(?<![{CN_NUM}\d.])(?P<n>[{CN_NUM}]{{2,6}})[ \t]*(?P<u>[pPiI])(?![A-Za-z0-9])"
)
_FORMAT_PAIR = re.compile(
    rf"(?<![A-Za-z\d.])(\d{{1,2}}K)[ \t]*(?P<fps>[{CN_NUM}\d]{{1,4}})[ \t]*(?P<u>帧|FPS|fps)(?![A-Za-z0-9])",
    re.I,
)

# Standards such as Wi-Fi 6, 蓝牙5.3, USB 3.2, HDMI 2.1, PCIe 4.0, ISO 800, f/1.8
_STANDARD_VER = re.compile(
    rf"(?<![A-Za-z0-9])(?P<name>Wi-?Fi|ISO|蓝牙|USB|HDMI|PCIe|雷电|Thunderbolt)[ \t]*(?P<n>[{CN_NUM}]+(?:点[{DIGIT}]+)?)(?![{CN_NUM}\d.])",
    re.I,
)
_STD_AMBIGUOUS_SUFFIX = tuple(
    "直样起下定共个些种倍次代般旦边台款点切致步半条根口路连秒天年回遍套"
) + ("部分",)
_APERTURE = re.compile(
    rf"(?<![A-Za-z0-9])(?P<f>[fF]/?)[ \t]*(?P<n>[{CN_NUM}]+点[{DIGIT}]+)(?![{CN_NUM}\d.])"
)

# Case-insensitive multi-char ASCII units (safe to match re.I; normalize_unit preserves
# exact case for Mb/s vs MB/s, MiB/s vs MB/s, mW vs MW, etc.)
_ASCII_CI_UNITS = (
    r"[KMGT]iB/s|[KMGT]?bps|[KMGT]?B/s|[KMGT]iB|[KMGTP]B|[KMGT]b|"
    r"[kMGT]?Hz|[KMGTP]?FLOPS|TOPS|FPS|tokens?/s|tokens?|bits?|Bytes?|"
    r"kWh|mAh|dBA|dBm|dB|nits?|rpm|kPa|MPa|psi|kcal"
)
_ASCII_CI_RE = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,])(?P<n>{_NUM_EXPR})[ \t]*(?P<unit>{_ASCII_CI_UNITS})(?![A-Za-z0-9])",
    re.I,
)

# Case-sensitive short ASCII & symbol units (e.g. W != w(万), mW != MW, G != g(克), mL != ML)
_ASCII_CS_UNITS = (
    r"Wh|Ah|mW|kW|MW|W|kV|mV|V|mA|A|"
    r"km/h|m/s|ns|μs|us|ms|nm|μm|um|mm|cm|km|mg|kg|g|mL|ml|"
    r"lm|lux|Nm|°C|℃|°F|℉|%|％|G"
)
_ASCII_CS_RE = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,])(?P<n>{_NUM_EXPR})[ \t]*(?P<unit>{_ASCII_CS_UNITS})(?![A-Za-z0-9])"
)

# Unambiguous multi-char Chinese units (never alter spoken unit spelling!)
_ZH_UNITS_STRICT = (
    r"千兆比特/秒|千兆比特每秒|兆比特/秒|兆比特每秒|比特/秒|比特每秒|"
    r"千兆字节/秒|千兆字节每秒|兆字节/秒|兆字节每秒|字节/秒|字节每秒|"
    r"千兆宽带|兆宽带|吉赫兹|吉赫|兆赫兹|兆赫|千赫兹|千赫|赫兹|"
    r"组核心|个(?:超大核|大核|小核|核心|线程|[SPE]核)|核心|线程|位宽|位总线|位的位宽|"
    r"毫安时|安时|千瓦时|瓦时|度电|千瓦|毫瓦|瓦特|伏特|欧姆|安培|"
    r"纳秒|微秒|毫秒|分钟|秒钟|个小时|小时|"
    r"纳米|微米|毫米|厘米|千米|公里|英寸|英尺|海里|光年|"
    r"平方毫米|平方厘米|平方米|平方公里|立方米|"
    r"毫克|千克|公斤|毫升|摄氏度|华氏度|分贝|百分点|"
    r"像素|尼特|流明|勒克斯|大卡|千卡|卡路里|马力|牛米|千帕|兆帕|"
    r"块电池|档动态范围|档防抖|度视角|度广角|度旋转|度倾斜|度弯曲|度夹角"
)
_ZH_UNIT_RE = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<n>{_CN_EXPR})(?P<unit>{_ZH_UNITS_STRICT})"
)

# Compound minute+second duration (e.g. 三分二十秒 -> 3分20秒, 一分三十秒 -> 1分30秒)
_MIN_SEC_DUR = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<m>[{CN_NUM}]{{1,3}})分(?P<s>[{CN_NUM}]{{1,3}})秒"
)

# Guarded 1-char Chinese units: negative lookaheads block ordinary Chinese compounds.
_ZH_SINGLE_UNIT_RE = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<n>{_CN_EXPR})(?P<unit>"
    r"瓦(?!解|片|砾|罐|房|斯|萨|工|匠|蓝|数)"
    r"|伏(?!笔|击|特加|案|法|地|天|暑|尔加)"
    r"|安(?!全|装|排|静|稳|心|慰|徽|卓|置|放|抚|顿|宁|详|康|保|检|防|眠|培拉)"
    r"|秒(?!杀|懂|变|回|拍|针|表|睡|退|没|光)"
    r"|帧"
    r"|米(?!饭|线|粉|面|酒|粥|粒|糊|色|兰|奇|老|家|商|仓|缸|桶|袋)"
    r"|克(?!服|制|星|隆|莱|罗|里|苏|鲁|敌|扣|勤|己|期|复)"
    r"|斤(?!两|斤|斗)"
    r"|吨"
    r"|升(?!级|高|起|温|空|华|职|学|旗|腾|值|降|堂|迁|格|任|平|沉)"
    r"|匹(?!配|敌|夫|练)"
    r"|转(?!换|变|移|身|弯|向|折|发|账|载|型|化|入|出|机|播|让|述|眼|瞬|手|头|角|动|圈|念|危|正|卖|租|嫁|达|交|送|寄)"
    r")"
)

# Temperature & angle context for bare 度 (e.g. 零下十五度, 温度三十七度, 旋转九十度)
_TEMP_ZERO_BELOW = re.compile(rf"零下(?P<n>{_CN_EXPR})度(?!过|假|量|日|娘|数|盘|曲|外)")
_DEGREE_CONTEXT = re.compile(
    r"温度|气温|体温|水温|室温|发烧|高温|低温|冰点|零下|空调|烤箱|加热|升温|降温|沸腾|角度|广角|视角|旋转|倾斜|弯曲|转角|俯仰|坡度|夹角"
)
_BARE_DEGREE = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<n>{_CN_EXPR})度(?!过|假|量|日|娘|数|盘|曲|外|电|角)"
)

# Contextual 兆 (下载五百兆, 宽带五百兆, 文件三百兆) — requires explicit tech context
_ZHAO_CONTEXT = re.compile(
    r"下载|上传|速率|网速|带宽|宽带|测速|流量|文件|大小|内存|硬盘|显存|缓存|安装包|固件|补丁|更新|兆每秒|兆的歌|兆流量|兆的游戏|兆的应用"
)
_BARE_ZHAO = re.compile(
    rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<n>{_CN_EXPR})兆(?!赫|比|字|帕|瓦|丰|头|示|亿)"
)

# Multi-digit duration for 天 / 个月 / 周 (keep small 1-9 natural Chinese unless decimal)
_LONG_DURATION = re.compile(rf"(?<![{CN_NUM}万亿几第.点,\d])(?P<n>{_CN_EXPR})(?P<unit>天|个月|周)")

# Units where standalone "一" should stay natural Chinese (一秒, 一分钟, 一个核心, 一米, 一克...)
_KEEP_ONE_UNITS = frozenset(
    {
        "秒",
        "秒钟",
        "分钟",
        "小时",
        "个小时",
        "帧",
        "块电池",
        "米",
        "厘米",
        "毫米",
        "公里",
        "千米",
        "克",
        "千克",
        "公斤",
        "斤",
        "吨",
        "升",
        "毫升",
        "瓦",
        "瓦特",
        "伏",
        "伏特",
        "安",
        "安培",
        "匹",
        "转",
        "度",
        "核心",
        "组核心",
        "线程",
    }
)

_SINGLE_ASCII_GUARD = frozenset({"G", "W", "V", "A", "g"})


def _valid_int(val: str | None, lo: int, hi: int) -> bool:
    return bool(val and val.isdecimal() and lo <= int(val) <= hi)


def normalize_general(text: str, context: str = "") -> str:
    """Apply high-confidence, general Chinese-to-Arabic display rules."""
    if not text:
        return text

    spans = protected_spans(text)

    # 1. Standard fullwidth-colon ratios (4：3 -> 4:3) always use ASCII colon.
    def _fw_ratio(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        return f"{m[1]}:{m[2]}"

    value = _EXPLICIT_FULLWIDTH_RATIO.sub(_fw_ratio, text)

    # 2. Fullwidth-colon 24h clock times (10：30 -> 10:30).
    spans = protected_spans(value)

    def _clock_colon(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        return f"{m[1]}:{m[2]}" + (f":{m[3]}" if m[3] else "")

    value = _CLOCK_COLON.sub(_clock_colon, value)

    # 3. Context-backed ratios (四比三画幅 -> 4:3画幅, 十六比九 -> 16:9).
    combined = context + " " + value
    if _RATIO_CONTEXT.search(combined) or _RATIO_EXPR.fullmatch(value.strip()):
        spans = protected_spans(value)

        def _ratio(m):
            if is_protected(m.start(), m.end(), spans):
                return m[0]
            if m["a"] in APPROX_PAIRS or m["b"] in APPROX_PAIRS:
                return m[0]
            a = read_chinese_number(m["a"])
            b = read_chinese_number(m["b"])
            if not a or not b:
                return m[0]
            try:
                fa, fb = float(a), float(b)
            except ValueError:
                return m[0]
            if not (0 < fa <= 100 and 0 < fb <= 100):
                return m[0]
            return f"{a}:{b}"

        value = _RATIO_EXPR.sub(_ratio, value)

    # 4. Dates (2026年三月十五日 -> 2026年3月15日, 三月十五号 -> 3月15号, 五月份 -> 5月份).
    spans = protected_spans(value)

    def _ymd(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        if m["m"].isdecimal() and (not m["d"] or m["d"].isdecimal()):
            return m[0]
        month = read_chinese_number(m["m"])
        if not _valid_int(month, 1, 12):
            return m[0]
        out = f"{m['y']}年{int(month)}月"
        if m["d"]:
            day = read_chinese_number(m["d"])
            if not _valid_int(day, 1, 31):
                return m[0]
            out += f"{int(day)}{m['du']}"
        return out

    value = _DATE_YMD.sub(_ymd, value)
    spans = protected_spans(value)

    def _md(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        if m["m"].isdecimal() and m["d"].isdecimal():
            return m[0]
        if m["m"] in APPROX_PAIRS or m["d"] in APPROX_PAIRS:
            return m[0]
        month = read_chinese_number(m["m"])
        day = read_chinese_number(m["d"])
        if not (_valid_int(month, 1, 12) and _valid_int(day, 1, 31)):
            return m[0]
        return f"{int(month)}月{int(day)}{m['du']}"

    value = _DATE_MD.sub(_md, value)
    spans = protected_spans(value)

    def _month_only(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        if m["m"] in APPROX_PAIRS or m["m"] == "两":
            return m[0]
        month = read_chinese_number(m["m"])
        if not _valid_int(month, 1, 12):
            return m[0]
        return f"{int(month)}月份"

    value = _DATE_MONTH.sub(_month_only, value)

    # 5. Spoken clock times (上午九点十五分 -> 上午9点15分, 八点零五分 -> 8点05分).
    spans = protected_spans(value)

    def _clock_anchored(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_h = m["h"]
        if raw_h == "两" or raw_h in APPROX_PAIRS:
            return m[0]
        hour = read_chinese_number(raw_h)
        if not _valid_int(hour, 0, 24):
            return m[0]
        out = f"{m['prefix']}{hour}点"
        if m["m"]:
            minute = read_chinese_number(m["m"])
            if not _valid_int(minute, 0, 59):
                return m[0]
            out += f"{minute}分"
            if m["s"]:
                sec = read_chinese_number(m["s"])
                if not _valid_int(sec, 0, 59):
                    return m[0]
                out += f"{sec}秒"
        elif m["tail"]:
            out += m["tail"]
        return out

    value = _CLOCK_ANCHORED.sub(_clock_anchored, value)
    spans = protected_spans(value)

    def _clock_hm(m):
        if not context and m[0] == text:
            return m[0]
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_h, raw_m = m["h"], m["m"]
        if raw_h in ("一", "两") or raw_h in APPROX_PAIRS or raw_m in APPROX_PAIRS:
            return m[0]
        hour = read_chinese_number(raw_h)
        minute = read_chinese_number(raw_m)
        if not (_valid_int(hour, 0, 24) and _valid_int(minute, 0, 59)):
            return m[0]
        out = f"{hour}点{minute}分"
        if m["s"]:
            sec = read_chinese_number(m["s"])
            if not _valid_int(sec, 0, 59):
                return m[0]
            out += f"{sec}秒"
        return out

    value = _CLOCK_HM.sub(_clock_hm, value)

    # 6. Percentages (百分之三十五 -> 35%, 百分之零点五 -> 0.5%; 百分之百 kept).
    spans = protected_spans(value)

    def _pct(m):
        if is_protected(m.start(), m.end(), spans) or m["n"] in APPROX_PAIRS:
            return m[0]
        num = read_chinese_number(m["n"])
        return f"{num}%" if num is not None else m[0]

    value = _PERCENT.sub(_pct, value)

    # 7. Resolutions & frame-rate pairs (四K -> 4K, 一千零八十p -> 1080p, 8K三十帧 -> 8K30帧).
    spans = protected_spans(value)

    def _res_k(m):
        if (
            is_protected(m.start(), m.end(), spans)
            or m["n"] in ("一", "两")
            or m["n"] in APPROX_PAIRS
        ):
            return m[0]
        num = read_chinese_number(m["n"])
        return f"{num}K" if num else m[0]

    value = _RESOLUTION_K.sub(_res_k, value)

    def _res_p(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        num = read_chinese_number(m["n"])
        if num in {"240", "360", "480", "540", "720", "900", "1080", "1440", "2160", "4320"}:
            return f"{num}{m['u'].lower()}"
        return m[0]

    value = _RESOLUTION_P.sub(_res_p, value)

    def _fmt_pair(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        fps = read_chinese_number(m["fps"]) or m["fps"]
        return f"{m[1].upper()}{fps}{m['u']}"

    value = _FORMAT_PAIR.sub(_fmt_pair, value)

    # 8. Interface & camera standards (Wi-Fi六 -> Wi-Fi 6, 蓝牙五点三 -> 蓝牙5.3, ISO八百 -> ISO 800).
    spans = protected_spans(value)

    def _std_ver(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_n = m["n"]
        rest = value[m.end() :]
        if raw_n in ("一", "两") or raw_n in APPROX_PAIRS or rest.startswith(_STD_AMBIGUOUS_SUFFIX):
            return m[0]
        num = read_chinese_number(raw_n)
        if not num:
            return m[0]
        name = m["name"]
        low = name.casefold()
        if low == "iso":
            if not _valid_int(num, 50, 204800):
                return m[0]
        else:
            try:
                val = float(num)
            except ValueError:
                return m[0]
            if not (1.0 < val <= 10.0):
                return m[0]
        sep = " " if low in {"wi-fi", "wifi", "iso", "usb", "hdmi", "pcie", "thunderbolt"} else ""
        return f"{name}{sep}{num}"

    value = _STANDARD_VER.sub(_std_ver, value)
    spans = protected_spans(value)

    def _aperture(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        num = read_chinese_number(m["n"])
        return f"{m['f']}{num}" if num else m[0]

    value = _APERTURE.sub(_aperture, value)

    # 9. ASCII measurement/rate/storage/freq/power/physical units (七百Mbps -> 700Mbps, MiB/s != MB/s).
    def _replace_ascii(pattern, text_in):
        cur_spans = protected_spans(text_in)

        def _ascii_unit(m):
            if is_protected(m.start(), m.end(), cur_spans):
                return m[0]
            raw_n, unit = m["n"], m["unit"]
            if raw_n == "两" or raw_n in APPROX_PAIRS:
                return m[0]
            if (
                m.start() > 0
                and raw_n[0].isdigit()
                and text_in[m.start() - 1].isascii()
                and text_in[m.start() - 1].isalnum()
            ):
                return m[0]
            if (
                unit in _SINGLE_ASCII_GUARD
                and m.end() < len(text_in)
                and text_in[m.end()] in CN_NUM
            ):
                return m[0]
            if unit == "g" and raw_n == "一":
                return m[0]
            num = read_chinese_number(raw_n)
            if num is None:
                return m[0]
            return f"{num}{normalize_unit(unit)}"

        return pattern.sub(_ascii_unit, text_in)

    value = _replace_ascii(_ASCII_CI_RE, value)
    value = _replace_ascii(_ASCII_CS_RE, value)

    # 10. Multi-char Chinese measurement/rate/spec units.
    spans = protected_spans(value)

    def _zh_unit(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_n, unit = m["n"], m["unit"]
        if raw_n == "两" or raw_n in APPROX_PAIRS:
            return m[0]
        if raw_n == "一" and (unit in _KEEP_ONE_UNITS or unit.startswith("个")):
            return m[0]
        num = read_chinese_number(raw_n)
        if num is None:
            return m[0]
        return f"{num}{normalize_unit(unit)}"

    value = _ZH_UNIT_RE.sub(_zh_unit, value)

    # 11. Compound 分秒 duration & guarded single-char Chinese units.
    spans = protected_spans(value)

    def _min_sec(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_m, raw_s = m["m"], m["s"]
        if raw_m in APPROX_PAIRS or raw_s in APPROX_PAIRS or raw_m == "两":
            return m[0]
        mins = read_chinese_number(raw_m)
        secs = read_chinese_number(raw_s)
        if not (_valid_int(mins, 1, 59) and _valid_int(secs, 1, 59)):
            return m[0]
        return f"{mins}分{secs}秒"

    value = _MIN_SEC_DUR.sub(_min_sec, value)
    spans = protected_spans(value)
    value = _ZH_SINGLE_UNIT_RE.sub(_zh_unit, value)

    # 12. Temperature / angle bare 度 (零下十五度 -> 零下15度, 温度三十八度 -> 温度38度).
    spans = protected_spans(value)

    def _temp_below(m):
        if is_protected(m.start(), m.end(), spans) or m["n"] in APPROX_PAIRS:
            return m[0]
        num = read_chinese_number(m["n"])
        return f"零下{num}度" if num is not None else m[0]

    value = _TEMP_ZERO_BELOW.sub(_temp_below, value)
    if _DEGREE_CONTEXT.search(context + " " + value):
        spans = protected_spans(value)

        def _bare_deg(m):
            if is_protected(m.start(), m.end(), spans):
                return m[0]
            raw_n = m["n"]
            if raw_n in ("一", "两") or raw_n in APPROX_PAIRS:
                return m[0]
            num = read_chinese_number(raw_n)
            return f"{num}度" if num is not None else m[0]

        value = _BARE_DEGREE.sub(_bare_deg, value)

    # 13. Contextual 兆 (下载五百兆 -> 下载500兆, while 百兆/千兆 stay Chinese).
    if _ZHAO_CONTEXT.search(context + " " + value):
        spans = protected_spans(value)

        def _bare_zhao(m):
            if is_protected(m.start(), m.end(), spans):
                return m[0]
            raw_n = m["n"]
            if raw_n in ("一", "两") or raw_n in APPROX_PAIRS:
                return m[0]
            num = read_chinese_number(raw_n)
            return f"{num}兆" if num is not None else m[0]

        value = _BARE_ZHAO.sub(_bare_zhao, value)

    # 14. Multi-digit or decimal durations on 天 / 个月 / 周 (十五天 -> 15天; 三天 kept).
    spans = protected_spans(value)

    def _long_dur(m):
        if is_protected(m.start(), m.end(), spans):
            return m[0]
        raw_n = m["n"]
        if raw_n in APPROX_PAIRS:
            return m[0]
        num = read_chinese_number(raw_n)
        if num is None:
            return m[0]
        if "." in num or (num.isdecimal() and int(num) >= 10):
            return f"{num}{m['unit']}"
        return m[0]

    value = _LONG_DURATION.sub(_long_dur, value)
    return value


# --- Short-window, same-domain metric carryover across adjacent cues ---

_DOMAIN_UNITS = (
    (
        "rate",
        re.compile(
            r"\d+(?:\.\d+)?[ \t]*(?:[KMGT]iB/s|[kKMGT]?[bB]ps|[kKMGT]?B/s|[kKMGT]?b/s|"
            r"千兆比特/秒|千兆比特每秒|兆比特/秒|兆比特每秒|比特/秒|比特每秒|"
            r"千兆字节/秒|千兆字节每秒|兆字节/秒|兆字节每秒|字节/秒|字节每秒|"
            r"tokens?/s|km/h|m/s|兆宽带)(?![A-Za-z0-9])"
        ),
    ),
    (
        "freq",
        re.compile(r"\d+(?:\.\d+)?[ \t]*(?:[kMGT]?Hz|FPS|fps|帧)(?![A-Za-z0-9])"),
    ),
    (
        "power",
        re.compile(
            r"\d+(?:\.\d+)?[ \t]*(?:kWh|mAh|Wh|Ah|mW|kW|MW|W|毫安时|安时|千瓦时|瓦时|千瓦|毫瓦|瓦特|瓦)(?![A-Za-z0-9])"
        ),
    ),
    (
        "temp",
        re.compile(r"\d+(?:\.\d+)?[ \t]*(?:°C|℃|°F|℉|摄氏度|华氏度)"),
    ),
    (
        "latency",
        re.compile(r"\d+(?:\.\d+)?[ \t]*(?:ns|μs|us|ms|纳秒|微秒|毫秒)(?![A-Za-z0-9])"),
    ),
    (
        "perf",
        re.compile(r"\d+(?:\.\d+)?[ \t]*(?:TOPS|[KMGTP]?FLOPS)(?![A-Za-z0-9])"),
    ),
    (
        "storage",
        re.compile(r"\d+(?:\.\d+)?[ \t]*(?:[KMGT]iB|[KMGTP]B|[kKMGT]b)(?![A-Za-z0-9/])"),
    ),
)

_DOMAIN_ANCHORS = {
    "rate": r"上传|下载|上行|下行|网速|速率|速度|带宽|读取|写入|读写|顺读|顺写|随机读|随机写|吞吐|峰值|平均|均值|最高|最低|降到|升到|涨到|掉到|稳在|稳定在|维持在|跑到",
    "freq": r"帧率|刷新率|频率|主频|睿频|默频|全核|单核|峰值|平均|均值|最高|最低|稳在|稳定在|降到|掉到|跑到|拉到|超到",
    "power": r"功耗|功率|满载|烤机|待机|充电|快充|续航|电池|峰值|平均|最高|最低|降到|升到|稳在|跑到",
    "temp": r"温度|核心温度|表面|背面|正面|最高|最低|平均|降到|升到|稳在|压在|控制在",
    "latency": r"延迟|时延|抖动|响应|平均|最高|最低|降到|升到|稳在",
    "perf": r"算力|性能|成绩|跑分|单核|多核|最高|最低|平均|达到|跑到",
    "storage": r"内存|显存|硬盘|存储|缓存|容量|可用|剩余|占用|起步|最高|最低",
}

_SCENE_BREAK = re.compile(
    r"接下来|再来看看|下面我们|换一个|另外一个|另一方面|顺便说|回到|最后总结|总结一下|除此之外|话不多说|先聊聊|聊完"
)
_CURRENCY_RESET = re.compile(
    r"价格|售价|卖价|单价|报价|原价|多少钱|定价|标价|花费|人民币|泰铢|美元|日元|港币|块钱|元"
)
_CLASSIFIER_TAIL = (
    r"[个种次天年月人台款部张条只件套组本份家位名句段章集期代级楼号岁点分块元克米斤升度]"
)
_CONNECTOR = (
    r"(?:大概|大约|差不多|基本|几乎|也就|只有|也有|还能|能到|可以到|稳定在|维持在|基本上在|基本在|"
    r"大概在|大约在|降到了|升到了|涨到了|掉到了|跑到|在|是|为|有|到|至|约|了|也|还|仅){0,3}"
)
_CARRY_TAIL = (
    rf"(?=(?:(?:左右|上下|多|出头|以上|以下|不到)(?!{_CLASSIFIER_TAIL})|"
    rf"的样子|吧|啊|呢|吗|[，。！？、,!?；;\n]|$))(?!{_CLASSIFIER_TAIL})"
)


def detect_metric_domain(text: str) -> tuple[str | None, int]:
    """Return (domain, end_offset) for the last explicit measurement unit in text."""
    found: tuple[str | None, int] = (None, -1)
    for domain, pattern in _DOMAIN_UNITS:
        for m in pattern.finditer(text):
            if m.end() > found[1]:
                found = (domain, m.end())
    return found


@dataclass
class MetricContext:
    """Short-window measurement context that never persists across scene breaks."""

    domain: str | None = None
    last_end: float = -1e9
    anchor_end: float = -1e9
    remaining_cues: int = 0

    def reset(self) -> None:
        self.domain = None
        self.remaining_cues = 0


def _apply_domain_carryover(fragment: str, domain: str) -> str:
    anchors = _DOMAIN_ANCHORS.get(domain)
    if not anchors:
        return fragment
    spans = protected_spans(fragment)

    # Range form: e.g. 上传在七十到八十左右 -> 上传在70到80左右
    range_re = re.compile(
        rf"(?P<head>(?:{anchors}){_CONNECTOR})(?P<n1>{_CN_EXPR})(?P<sep>到|至)(?P<n2>{_CN_EXPR}){_CARRY_TAIL}"
    )

    def _rep_range(m):
        if is_protected(m.start("n1"), m.end("n2"), spans):
            return m[0]
        r1, r2 = m["n1"], m["n2"]
        if r1 in ("一", "两") or r2 in ("一", "两") or r1 in APPROX_PAIRS or r2 in APPROX_PAIRS:
            return m[0]
        v1, v2 = read_chinese_number(r1), read_chinese_number(r2)
        if not v1 or not v2:
            return m[0]
        return f"{m['head']}{v1}{m['sep']}{v2}"

    out = range_re.sub(_rep_range, fragment)
    spans = protected_spans(out)

    # Single-value form: e.g. 紧接着上传在八十左右 -> 紧接着上传在80左右 (never adds unspoken unit)
    single_re = re.compile(rf"(?P<head>(?:{anchors}){_CONNECTOR})(?P<n>{_CN_EXPR}){_CARRY_TAIL}")

    def _rep_single(m):
        if is_protected(m.start("n"), m.end("n"), spans):
            return m[0]
        raw_n = m["n"]
        if raw_n in ("一", "两") or raw_n in APPROX_PAIRS:
            return m[0]
        val = read_chinese_number(raw_n)
        if not val:
            return m[0]
        return f"{m['head']}{val}"

    return single_re.sub(_rep_single, out)


def carryover_metric_numbers(
    text: str,
    state: MetricContext,
    *,
    start: float,
    end: float,
    max_gap: float = 4.0,
    max_span: float = 8.0,
    max_cues: int = 2,
) -> str:
    """Convert unitless follow-up metric numbers within a short, same-domain window.

    Never appends unspoken units and resets on silence gaps, scene shifts,
    currency switches, or unrelated domains.
    """
    if not text:
        return text

    if state.domain and (
        start - state.last_end > max_gap
        or start - state.anchor_end > max_span
        or state.remaining_cues <= 0
    ):
        state.reset()

    if _SCENE_BREAK.search(text) or _CURRENCY_RESET.search(text):
        state.reset()

    detected, split_at = detect_metric_domain(text)
    if detected:
        # Apply within-cue carryover only to trailing clauses AFTER the explicit unit.
        head, tail = text[:split_at], text[split_at:]
        if tail and not _SCENE_BREAK.search(tail) and not _CURRENCY_RESET.search(tail):
            tail = _apply_domain_carryover(tail, detected)
        state.domain = detected
        state.last_end = end
        state.anchor_end = end
        state.remaining_cues = max_cues
        return head + tail

    if state.domain:
        updated = _apply_domain_carryover(text, state.domain)
        state.last_end = end
        state.remaining_cues -= 1
        return updated

    return text
