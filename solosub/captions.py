"""Align symbols, split Chinese caption lines, and validate SRT playback boundaries."""

import logging
import re
import unicodedata
from functools import lru_cache

import jieba
from opencc import OpenCC
from rapidfuzz.distance import Levenshtein as Lev

jieba.setLogLevel(logging.ERROR)
convert = OpenCC("t2s")
# The recognizer may spell spoken tā differently from the display transcript.
# This mapping is only used when finding sound anchors, never in the output.
_TA = str.maketrans("她它牠祂", "他他他他")


def letters(s):
    return "".join(
        c
        for c in convert.convert(unicodedata.normalize("NFKC", s)).lower()
        if c.isalnum()
    )


def voting_body(normalized, terms=()):
    """Ignore one isolated final particle for corroboration, never for display."""
    if (
        len(normalized) < 3
        or normalized[-1] not in "啊呀哦呢吧啦嘛哇咯哟喔"
        or normalized[-2] == normalized[-1]
    ):
        return normalized
    if any(normalized.endswith(letters(t)) for t in terms if t):
        return normalized
    # 贴吧, 书吧, etc. are words. Do not use str.strip() on either end.
    tail = jieba.lcut(normalized[-8:], HMM=False)
    if not tail or tail[-1] != normalized[-1]:
        return normalized
    return normalized[:-1]


_YEAR_DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")
_SPOKEN_YEAR = re.compile(
    r"(?<![0-9〇零一二三四五六七八九十百千万两])"
    r"([一二][零〇一二三四五六七八九]{3}|[零〇一二三四五六七八九]{2})"
    r"(?=年(?!代))"
)


_LATIN_MARKS = str.maketrans({
    "，": ",", "、": ",", "！": "!", "？": "?", "：": ":", "；": ";", "。": ".",
    "（": "(", "）": ")", "“": '"', "”": '"', "‘": "'", "’": "'",
})
_LATIN_RUN = re.compile(r"[^\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af\r\n]+")


def dialogue_punctuation(text):
    """Format spoken English after layout. Leave names in Chinese prose and numeric tokens alone."""
    if not re.search(r"[A-Za-z]", text):
        return text

    def segment(match):
        raw = match[0]
        words = re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)*", raw)
        if not words:
            return raw
        left, right = match.span()
        mixed = ((left and text[left-1] not in "\n\r") or
                 (right < len(text) and text[right] not in "\n\r"))
        part = raw.strip()
        quoted = part.lstrip("，。；：、？！ ").startswith(("“", '"', "‘"))
        if mixed and not quoted:
            # "我用 DJI，和 GoPro！" contains names, not an English turn.
            statement = re.search(r"[，,。！?？!]\s*[A-Za-z]", part)
            standalone = (part.rstrip("，、；：").endswith(("？", "！", "?", "!"))
                          and re.search(r"[A-Za-z]['’]?[A-Za-z]*\s+[A-Za-z]", part))
            if len(words) < 2 or not (statement or standalone):
                return raw
        prefix = re.match(r"^[\s，。；：、？！]*", raw)[0] if mixed else ""
        body = raw[len(prefix):]
        suffix = ""
        if mixed:
            suffix = re.search(r"[，、：；\s]*$", body)[0]
            if suffix:
                body = body[:-len(suffix)]
        body = body.translate(_LATIN_MARKS).replace("……", "...")
        if not any(s in body for s in ("://", "www.", "@")):
            body = re.sub(r"(?<=[A-Za-z0-9])\s+([,!?;:])", r"\1", body)
            body = re.sub(r"([,!?;:])(?=[A-Za-z])", r"\1 ", body)
            body = re.sub(r"""([,;:])(?=["'$£€])""", r"\1 ", body)
            body = re.sub(r"(?<=[A-Za-z])([,;:])(?=\d)", r"\1 ", body)
            body = re.sub(r"(?<=\d),(?!\d{3}(?!\d))(?=\d)", ", ", body)
            body = re.sub(r"(?<=[a-z][a-z])\.(?=[A-Z][a-z]+[?!,])", ". ", body)
        return prefix + body + suffix

    return _LATIN_RUN.sub(segment, text)


def caption_text(text, *, periods=False):
    """Only keep a visible break between two phrases within the same line."""
    if "。" not in text:
        return text

    def gap(match):
        a, b = match.span()
        if not a or b == len(text):
            return ""
        if text[a - 1] in "\n\r，,？！!?；;：:…、" or text[b] in "\n\r，,？！!?；;：:…、”’」』】）》":
            return ""
        return "。" if periods else "\u3000"

    return re.sub(r"[ \t\u3000]*。[。 \t\u3000]*", gap, text)


def finish_stops(rows, *, periods=False, marks=None):
    """Record exactly which positions came from stops, never authored spaces."""
    for i, row in enumerate(rows):
        marked = dialogue_punctuation(caption_text(row[2], periods=True))
        if marks is not None and "。" in marked:
            marks[str(i)] = [j for j, c in enumerate(marked) if c == "。"]
        row[2] = marked if periods else marked.replace("。", "\u3000")


def display_years(text):
    """Display digit-by-digit years at the precision actually spoken.

    Cardinal durations, year ranges and the underlying voice transcript are
    intentionally left alone. Do not infer a century from a two-digit year.
    """
    def replace(match):
        raw = match[1]
        if len(raw) == 2:
            suffix = text[match.end() + 1:]
            if raw in ("一二", "二三", "三四", "四五", "五六", "六七", "七八", "八九") and suffix.startswith(("后", "前", "间", "内")):
                return raw
            if text[:match.start()].endswith(("过了", "用了", "等了", "花了", "待了", "近", "约")):
                return raw
            if suffix.startswith(("半", "左右", "之久", "多", "时间", "没见", "过去")):
                return raw
        return raw.translate(_YEAR_DIGITS)

    return _SPOKEN_YEAR.sub(replace, text)


def timestamp(t, vtt=False):
    n = round(1000 * t)
    m, s = divmod(n, 1000)
    h, m = divmod(m, 3600)
    mm, ss = divmod(m, 60)
    return f"{h:02}:{mm:02}:{ss:02}" + ("." if vtt else ",") + f"{s:03}"


def dump(cues, vtt=False):
    return (
        ("WEBVTT\n\n" if vtt else "")
        + "\n\n".join(
            f"{i + 1}\n{timestamp(a, vtt)} --> {timestamp(b, vtt)}\n{t}"
            for i, (a, b, t) in enumerate(cues)
        )
        + "\n"
    )


def parse_srt(raw):
    def seconds(s):
        h, m, s, ms = map(int, re.split("[:,.]", s))
        return round(h * 3600 + m * 60 + s + ms / 1000, 3)

    output = []
    for i, row in enumerate(
        re.split(r"\n\s*\n", raw.lstrip("\ufeff").replace("\r", "").strip())
    ):
        if not row:
            continue
        n, st, *text = row.splitlines()
        assert int(n) == i + 1
        a, b = [seconds(s) for s in st.split(" --> ")]
        output.append([a, b, "\n".join(text)])
    return output


def atoms(text):
    pattern = r"[A-Za-z0-9]+(?:['’.+-][A-Za-z0-9]+)*|[^\s]"
    arr = []
    pre = ""
    end = 0
    for m in re.finditer(pattern, text):
        v = m.group()
        n = letters(v)
        if not n:
            if v in "“（《「『【‘":
                pre += v
            elif arr:
                arr[-1][0] += v
            continue
        if (
            arr
            and m.start() > end
            and arr[-1][0][-1].isascii()
            and arr[-1][0][-1].isalnum()
            and v[0].isascii()
        ):
            pre = " " + pre
        arr.append([pre + v, n])
        pre = ""
        end = m.end()
    return arr


def align_chars(text, words, duration):
    # Retain the ASR text. CTC words can have different display normalizations.
    target = letters(text)
    n = len(target)
    srct = []
    xs = []
    xe = []
    for w in words:
        token = letters(w["text"])
        if not token:
            continue
        a = max(0.0, min(float(w["start"]), duration))
        b = max(a, min(float(w["end"]), duration))
        b = min(b, a + 0.42 * len(token))
        for j, c in enumerate(token):
            srct.append(c)
            xs.append(a + (b - a) * j / len(token))
            xe.append(a + (b - a) * (j + 1) / len(token))
    src = "".join(srct)
    if not n:
        return [], [], dict(chars=0, matched=0)
    seq = {}
    matches = 0
    sound_matches = 0
    for typ, a, b, c, d in Lev.opcodes(src.translate(_TA), target.translate(_TA)):
        if typ == "equal":
            sound_matches += d - c
            matches += sum(x == y for x, y in zip(src[a:b], target[c:d]))
        # A substitution changes the spelling, not the time of the sound.
        # Keep each time interval, including the silence between two words.
        # Only exact characters count toward the alignment confidence.
        if typ in {"equal", "replace"} and b - a == d - c:
            for j in range(d - c):
                seq[c + j] = (xs[a + j], xe[a + j])
    if not sound_matches and n:
        raise ValueError("No usable sound alignment")
    stops = None
    left = -1
    last = 0.0
    for j in sorted(seq) + [n]:
        start = seq[j][0] if j < n else min(duration, last + 0.22 * (n - left - 1))
        if left < 0:
            last = max(0.0, start - 0.20 * j)
        gap = j - left - 1
        if gap:
            lo = min(start, last)
            hi = start
            if hi - lo > 0.42 * gap + 0.70:
                # Do not stretch an unaligned syllable across a pause. In
                # "好啊。明天" the final particle belongs on the left, while
                # in "好。明天" a missing 明 belongs next to 天 on the right.
                if stops is None:
                    stops = set()
                    pos = 0
                    for raw, token in atoms(text):
                        pos += len(token)
                        if re.search(r"[。？！!?…；;，,:：]", raw):
                            stops.add(pos)
                splits = [p for p in range(left + 1, j + 1) if p in stops]
                split = splits[-1] if splits else j
                for idx in range(left + 1, j):
                    a = (
                        lo + (idx - left - 1) * 0.22
                        if idx < split
                        else hi - (j - idx) * 0.22
                    )
                    seq[idx] = (a, min(hi, a + 0.22))
                gap = 0
            elif hi - lo < gap * 0.05:
                lo = max(0.0, (seq[left][0] if left >= 0 else 0.0) + 0.01)
                hi = max(lo, start)
            for u in range(gap):
                seq[left + 1 + u] = (
                    lo + (hi - lo) * u / gap,
                    lo + (hi - lo) * (u + 1) / gap,
                )
        if j < n:
            left = j
            last = seq[j][1]
    x = [seq[i][0] for i in range(n)]
    e = [seq[i][1] for i in range(n)]
    for i in range(1, n):
        x[i] = max(x[i - 1], x[i])
    return x, e, dict(chars=n, matched=matches)


def width(t):
    return sum((0.545 if c.isascii() else 1) for c in t if c.isalnum())


_RESULTATIVE = re.compile(
    r"(?:[打咬摔压砸撞砍割踢杀射冻饿炸毒淹烧卡累气吓勒拍卷摁挤烫笑找]死"
    r"|[咬打砍撞踢烧摔炸砸刺擦划烫]伤"
    r"|[咬敲打砸撞踢炸砍撕割压击摔]碎"
    r"|[打击撞推放砍绊摔扑吹压撂]倒"
    r"|[听看瞄读认记想说讲分辨]清(?:楚)?"
    r"|[认拿打听看读选算写说]错"
    r"|[捡扔拆清洗剪删掉打撕切咬吃喝擦换关拔干卖丢烧]掉"
    r"|[找拿捡打抓买看听踩碰遇赶等追学抢]到"
    r"|[吃写打讲说播做用看听读跑走学念卖清装拍]完"
    r"|[按抓夹卡咬顶守拦挡堵接锁瞄稳撑站记]住"
    r"|[打击砸撞摔撕炸咬烧踢划敲]破)"
    r"(?:了|着|过)?"
)


def resultative_joins(raw):
    """Protect short verb + result + aspect groups without crossing punctuation."""
    return {i for m in _RESULTATIVE.finditer(raw) for i in range(m.start()+1,m.end())}


_QUANTITY = re.compile(
    r"(?<![A-Za-z0-9])(?:第)?(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿]+"
    r"(?:点[零〇一二三四五六七八九]+)?)[ \t]*"
    r"(?:组核心|个(?:超大核|大核|小核|核心|线程|[SPE]核)|核心|线程|小时|分钟|毫秒|"
    r"千米|公里|厘米|毫米|纳米|英寸|寸|轮|款|平方[千公]?米|摄氏度|百分点|泰铢|块钱|比特(?!币)|bits?(?![a-z])|"
    r"(?:[kKMGT]i?[bB](?:/s|ps)?|[kMGT]Hz|TOPS|FPS|[kMGT]赫兹?)(?![A-Za-z])|"
    r"兆(?:字节|比特)?(?:/秒|每秒|流量|宽带)?|"
    r"[KMGT](?![A-Za-z0-9零一二三四五六七八九])|"
    r"[人名方者队集部季话首年组套台个颗块件次张只条根位米斤层格步月天秒帧倍瓦核元铢分种款类代项家座双段架%％])",
    re.IGNORECASE,
)


_COUNT_DIGITS = "零〇一二三四五六七八九十"
_COUNT_RUN = re.compile(
    rf"(?<![{_COUNT_DIGITS}\d])"
    rf"[{_COUNT_DIGITS}\d](?:[、，,]?[{_COUNT_DIGITS}\d]){{1,11}}"
    rf"(?![{_COUNT_DIGITS}\d])"
)
_CLOCK_GROUP = re.compile(
    r"(?:[零〇一二两三四五六七八九十\d]{1,4}(?:[、到至~～-][零〇一二两三四五六七八九十\d]{1,3})?)"
    r"点(?:钟|半|一刻|三刻|[零〇一二两三四五六七八九十\d]{1,3}分)"
)


def counting_joins(raw):
    """Offsets inside short counts and clock expressions, without changing their spelling."""
    protected = set()
    for match in _COUNT_RUN.finditer(raw):
        chunk = match.group()
        if not chunk.isalnum():
            # Punctuation can separate unrelated quantities. Only bridge a
            # literal ascending or descending count, e.g. 三、二、一.
            numbers = [int(unicodedata.numeric(c)) for c in chunk if c.isnumeric()]
            steps = {b-a for a,b in zip(numbers,numbers[1:])}
            if len(numbers) < 3 or steps not in ({1}, {-1}):
                continue
        protected.update(range(match.start()+1, match.end()))
    for match in _CLOCK_GROUP.finditer(raw):
        protected.update(range(match.start()+1, match.end()))
    return protected


def quantity_joins(raw):
    """One number and its unit must stay readable, including spoken Chinese digits."""
    protected={i for m in _QUANTITY.finditer(raw) for i in range(m.start()+1,m.end())}
    digits=r"[零〇一二两三四五六七八九十百千\d]"
    for m in re.finditer(
        rf"{digits}{{1,3}}[ \t]*(?:[kK][ \t]*{digits}{{1,4}}[ \t]*(?:帧|[fF][pP][sS])|"
        rf"(?:比|:|：)[ \t]*{digits}{{1,3}}(?:画幅)?)",raw
    ):
        protected.update(range(m.start()+1,m.end()))
    return protected


_NOUN_COUNT = re.compile(
    r"(?:(?:同|这|那|第)?[零〇一二两三四五六七八九十百千万亿\d]+(?:多|几)?|[这那每哪各几])"
    r"[个组套种类款颗块台件项部只根座架瓶份张]"
)
_MIXED_TERM = re.compile(
    r"(?<![a-zA-Z0-9])(?:[A-Za-z][A-Za-z0-9]{0,6}[ \t]*(?:核(?:心)?|键|接口|缓存|架构|内存|显卡|处理器|芯片|游戏|动画|系列(?:处理器|芯片|显卡|游戏)?|题材|作品|电影|小说|漫画|番剧|剧集)"
    r"|[A-Z]{1,5}[零〇一二三四五六七八九十]{1,6}(?:[A-Z]{1,4})?"
    r"|(?:SPEC|Geekbench|Cinebench|RTX|GTX|DDR|LPDDR|USB)[ \t-]*\d+(?:\.\d+)?[A-Za-z]*)"
    r"|(?<=[\u3400-\u9fff])(?:像|和|与)[ \t]*[A-Za-z]{1,4}核(?:心)?(?:一样|相同)",
    re.IGNORECASE,
)


def _counted_phrases(raw, tokens):
    """Find the short head after a classifier, using the existing tokenizer."""
    for match in _NOUN_COUNT.finditer(raw):
        end = match.end()
        for modifier in (
            "不同的",
            "类型的",
            "常见的",
            "独立",
            "普通",
            "全新",
            "超大",
            "小型",
            "大型",
        ):
            if raw.startswith(modifier, end):
                end += len(modifier)
                break
        head = tokens.get(end, "")
        if (
            head
            and head.isalnum()
            and len(head) <= 5
            and not head.startswith(
                (
                    "在",
                    "都",
                    "把",
                    "但",
                    "和",
                    "是",
                    "就",
                    "还",
                    "了",
                    "对",
                    "到",
                    "能",
                    "有",
                    "已经",
                    "再次",
                    "重新",
                    "可以",
                    "没有",
                    "我们",
                    "需要",
                    "非常",
                    "比较",
                    "大概",
                    "还是",
                    "什么",
                    "这样",
                )
            )
        ):
            yield match.start(), end + len(head)


def phrase_joins(raw):
    """Protect phrases at both screen and line boundaries."""
    protected = resultative_joins(raw)
    protected.update(quantity_joins(raw))
    protected.update(counting_joins(raw))
    protected.update(_syntax(raw)[1])
    # Keep compact names and camera / sensor mode names together, even
    # when the dictionary returns two ordinary nouns or English words.
    for match in re.finditer(
        r"(?<![a-zA-Z0-9])(?:[a-z]?[A-Z][A-Za-z0-9-]{1,14}|[A-Z][0-9])(?:[ \t]+(?:[A-Z][a-zA-Z0-9]{1,12}|\d+\.\d+)){1,3}(?![a-zA-Z])", raw
    ):
        if width(match[0]) <= 16:
            protected.update(range(match.start() + 1, match.end()))
    # A prefix can overlap a multi-word Latin model name. Scan it separately.
    for match in re.finditer(
        r"(?:全新|[新旧老]款?|(?:前|第|上|近)?[零一二两三四五六七八九十\d]+[代款核])[ \t]*[a-zA-Z][a-zA-Z0-9-]*"
        r"|(?<![a-zA-Z0-9])\d+(?:\.\d+)?[ \t]+[A-Z][a-zA-Z]{1,10}(?:[ \t]+[A-Z][a-zA-Z]{1,10})?(?![a-zA-Z])"
        r"|(?:峰值|相位|自动|手动|反差|连续|追踪|混合|激光)(?:对焦|测光|曝光|防抖|降噪)"
        r"|(?:全|半|中)画幅(?:相机|镜头|传感器)?"
        r"|(?:移动|工业|消费|车载|卫星)互联网"
        r"|(?:别人|自个儿|自己|人家|对方|大家|我们|你们|他们|她们|咱们)家(?!庭|电|居|具|乡|教|族)"
        r"|(?<![A-Za-z0-9])[A-Z][A-Za-z0-9]{1,8}[ \t]*"
        r"(?:(?:可|无|有|双|单|多)[\u3400-\u9fff]{1,4}|标准|专业|升级|旗舰|国际|测试|预览|限定)?版(?:本)?"
        r"|(?<![A-Za-z0-9])(?:[2-9]G|Wi-?Fi|[A-Z]{2,5})(?:信号|网络|基站|通信|频段|带宽|测速|协议|设备|速度)"
        r"|(?:在|去|从|到|向)(?:我|你|他|她|咱)们(?:公司|单位|团队|学校|部门|城市|家乡|家里|家|这边|那边|那里|这里)",
        raw,
    ):
        if width(match[0]) <= 16:
            protected.update(range(match.start() + 1, match.end()))
    for m in re.finditer(
        r"(?:每|上|下|这)?(?:周|星期)[一二三四五六日天]|(?:感受|意识|注意|察觉|体会|了解)到", raw
    ):
        protected.update(range(m.start() + 1, m.end()))
    for m in re.finditer(r"《[^《》\n]{1,26}》", raw):
        if width(m[0]) <= 16:
            protected.update(range(m.start() + 1, m.end()))
    for m in re.finditer(r"[嗯诶咦啊][?？](?=我|你|这|那|是|怎|难道|为什|谁|哪)", raw):
        protected.add(m.end())
    # Names adjacent to versions and measurements are still one reading.
    # Keep the Chinese modifier with its head or a short product suffix.
    for m in re.finditer(
        r"(?:前面|之前|新老|前后)[零一二两三四五六七八九十\d]+[代款]"
        r"|(?<=[的用和及是，。])[\u3400-\u9fff]{2,4}\d+\.\d+(?=[ \t]+[A-Z])"
        r"|(?<![a-zA-Z0-9])(?:[a-z]?[A-Z][a-zA-Z0-9-]*[ \t]+)?[A-Z][A-Za-z]+[ \t]*\d+(?:\.\d+)?(?:英?寸|吋)"
        r"|(?:[零一二两三四五六七八九十\d]+(?:英?寸|吋))(?:机型|屏幕|笔记本|显示器)"
        r"|(?<![a-zA-Z])[a-zA-Z][a-zA-Z0-9-]{1,7}(?:量化|编码|解码|处理|渲染)(?=的)"
        r"|[新旧老]款的?[a-zA-Z][a-zA-Z0-9]{1,10}",
        raw,
    ):
        protected.update(range(m.start()+1,m.end()))
    # Balanced short objects share the same predicate or modifier. A
    # coordinated pair like “X和Y” stays together when both heads are
    # compact. A longer clause beginning with 和 is still a valid cut.
    for m in re.finditer(
        r"(?<=[的着了])([\u3400-\u9fff]{2,4})([、和与])([\u3400-\u9fff]{2,4})(?=的|[，。！？,;；]|$)",
        raw,
    ):
        if len(m[1]) == len(m[3]) and not re.search(r"[你我他她它的了是]",m[1]+m[3]):
            protected.update(range(m.start()+1,m.end()))
    for m in _MIXED_TERM.finditer(raw):
        protected.update(range(m.start() + 1, m.end()))
    # Short genre or sport abbreviations can be two separate dictionary
    # tokens. Bind them to their suffix, without reaching across a particle.
    for m in re.finditer(r"([\u3400-\u9fff]{2})(?:题材|番剧|选手|番(?=[里中、，。]))", raw):
        if not any(c in "是为的了在而把和与或这那一都就很从比到" for c in m[1]):
            protected.update(range(m.start() + 1, m.end()))
    # Keep compact prepositional groups together. Allow a break before
    # the preposition, including when it follows a Latin product name.
    for m in re.finditer(
        r"(?<![正现存实])在(?P<scope>[\u3400-\u9fffA-Za-z0-9]{2,7}?)(?:里面|之中|里|中|下|内|上)"
        r"(?=[的呢啊时，。？！, ]|$)",
        raw,
    ):
        if not re.search(r"[，。的]|但是|所以|然后|就是|我们|他们|这个时候", m["scope"]):
            protected.update(range(m.start() + 1, m.end()))
    for match in re.finditer(r"(?<=[\u3400-\u9fff])[式似型状般]的(?=[\u3400-\u9fff])", raw):
        protected.update(range(match.start(), match.end() + 1))
        if re.match(r"[\u3400-\u9fff]{2}(?:方式|方法|模式|风格|结构|设计)", raw[match.end() :]):
            protected.update(range(match.end() + 1, match.end() + 4))
    return protected


def starts_new_section(left, right):
    """An introductory clause after a completed statement needs its own onset."""
    return left.rstrip("”」』").endswith(
        ("，", ",", "。", "！", "？", "!", "?", "啊", "呢")
    ) and right.startswith(
        ("首先来", "首先看", "首先我们", "接下来看看", "接下来我们", "再来看看", "是时候")
    )


def spoken_lead(left, word, following):
    """The short opening of a transition belongs to the following clause."""
    if (left.endswith(("。", "？", "！", "!", "?", "…", "；"))
            and re.fullmatch(r"(哎|诶|唉|好|嗯|哦|喂|对|来|哇|是的)[，,]", word)):
        return True
    return (
        left.endswith(("。", "？", "！", "!", "?", "…", "；"))
        and re.fullmatch(r"(好|好的|好吧|好了|那|那么|来|行|嗯|对|对了|接着)[，,]?", word)
        and following.startswith(
            (
                "接下来",
                "我们",
                "今天",
                "然后",
                "现在",
                "再来",
                "先看",
                "再看",
                "下面",
                "首先",
                "是时候",
                "下一",
            )
        )
    )


_INTRO = re.compile(
    r"(?:讲述|说明|解释|探讨|讨论|介绍|讲|聊)(?P<topic>[\u3400-\u9fff]{2,6}?)(?:究竟|到底)?(?:是)?(?:如何|怎样|怎么|为什么|从哪|能否|是不是)"
)


def _word_joins(raw, terms, *, counted_phrases=True):
    """Character offsets inside words and creator-provided names."""
    inside = set()
    tokens = {}
    for tok, i, j in jieba.tokenize(raw, HMM=False):
        tokens[i] = tok
        if len(tok) > 1 and tok.isalnum():
            inside.update(range(i + 1, j))
    if counted_phrases:
        # Recover unknown short compounds from the statistical segmenter
        # only when the base dictionary treated every character as a word.
        for token, start, end in jieba.tokenize(raw, HMM=True):
            if (
                2 <= len(token) <= 4
                and re.fullmatch(r"[\u3400-\u9fff]+", token)
                and all(len(tokens.get(i, "")) == 1 for i in range(start, end))
                and not any(c in "的吗啊呢吧这那是和在有就都但要又我你他她了给把被" for c in token)
            ):
                inside.update(range(start + 1, end))
                # A short name inferred from context may have a one-syllable
                # head immediately before the possessive particle. Do not
                # leave only that final syllable on the second line.
                if not jieba.dt.FREQ.get(token) and re.match(
                    r"[\u3400-\u9fff]的", raw[end:]
                ) and raw[end] not in "是有在和把了也都吗呢吧啊就还":
                    inside.add(end)
        for start, end in _counted_phrases(raw, tokens):
            inside.update(range(start + 1, end))
        # A direct object often belongs with its short verb. An embedded
        # question instead starts with its own subject after the verb.
        topics = {m.start("topic") for m in _INTRO.finditer(raw)}
        for start, word in tokens.items():
            next_index = start + len(word)
            obj = tokens.get(next_index, "")
            if (
                obj == "之"
                and re.fullmatch(r"[\u3400-\u9fff]{2,4}", word)
                and re.fullmatch(r"[\u3400-\u9fff]", tokens.get(next_index + 1, ""))
                and raw[next_index + 1] not in "后前中外间内所以"
            ):
                inside.update((next_index, next_index + 1))
                if raw[next_index+2:next_index+3] in ("呢", "啊", "吧"):
                    inside.add(next_index + 2)
            if (
                word in ("讲", "聊", "教", "读", "写", "说说")
                and next_index not in topics
                and re.fullmatch(r"[\u3400-\u9fff]{2,3}", obj)
                and not obj.startswith(
                    (
                        "我们",
                        "大家",
                        "今天",
                        "明天",
                        "如果",
                        "一下",
                        "一个",
                        "一些",
                        "这个",
                        "什么",
                        "自己",
                        "就是",
                    )
                )
            ):
                inside.add(next_index)
    # Protect product designators such as A20 Pro or X9 388H, even when
    # the release display later renders the spoken digits differently.
    for match in re.finditer(
        r"(?<![a-zA-Z0-9])[A-Za-z]{1,5}(?:\d{1,5}|[零一二三四五六七八九十]{1,3})"
        r"[ \t]*(?:Pro|Ultra|Max|Plus|mini|Ti|Super|\d{2,5}[A-Z])(?![A-Za-z])",
        raw,
    ):
        inside.update(range(match.start() + 1, match.end()))
    for token in terms:
        if len(token) < 2:
            continue
        for m in re.finditer(re.escape(token), raw, re.IGNORECASE):
            inside.update(range(m.start() + 1, m.end()))
            # A fresh clause beginning with a named subject and 的 should
            # stay with its noun, instead of hanging off the preceding cue.
            if (
                m.start()
                and raw[m.start() - 1] in "，。！？,!?；;"
                and re.match(r"的[\u3400-\u9fff]", raw[m.end() :])
                and not raw[m.end() + 1 :].startswith(("但是", "不过", "所以", "而且", "然后"))
            ):
                inside.update((m.end(), m.end() + 1))
    # Productive suffixes such as 新手向、剧情向 don't have to be in jieba.
    for match in re.finditer(r"(?<=[\u3400-\u9fff])向(?=的)", raw):
        inside.add(match.start())
        inside.add(match.end())
    for match in re.finditer(
        r"(?:按住|按下|松开|长按|按)?\s*(?:[AZ][LR]|[A-Z])\s*键", raw, re.IGNORECASE
    ):
        inside.update(range(match.start() + 1, match.end()))
    if counted_phrases:
        for m in _INTRO.finditer(raw):
            start = m.start("topic")
            inside.discard(start)
            inside.update(range(start + 1, m.end()))
    return inside


_DETACHED_MODIFIER = re.compile(
    r"(?:[一这那哪有某]些|[一这那哪几每两][个件颗本条张只份台座块种段位]"
    r"|或者是?|或是|以及|还有|比如|包括)[小大新旧长短]?$"
)
_CONNECTORS = ("但是", "不过", "可是", "所以", "然后", "或者", "以及", "因为", "如果")
_NEW_CLAUSE = re.compile(
    r"^(?:它|他|她|我|你)(?:们)?(?:身上|手里|心里|这边|那边|会|可以|需要|接着|现在|还有)"
)


def new_subject(left, right):
    """A fresh subject is a weak clause boundary unless the left side governs it."""
    left = left.rstrip("，,、：: ")
    return bool(left and left[-1] not in "给让把跟和由为在对从看当向问" and _NEW_CLAUSE.match(right))


@lru_cache(maxsize=128)
def _syntax(raw):
    """Put likely noun and verb groups ahead of width, without rewriting speech."""
    from jieba import posseg

    tokens = list(posseg.cut(raw, HMM=False))
    weights, joined = {}, set()
    cursor = 0
    for i, (word, tag) in enumerate(tokens[:-1]):
        cursor += len(word)
        right = tokens[i+1].flag
        # Prefer a boundary after a completed verb and before the noun
        # group. Keep a modifier and the beginning of its head together.
        if tag in ("ul","uz","ug") and right[:1] in ("n","a"):
            weights[cursor] = -7
        elif right == "uj" or (tag == "uj" and right[:1] in ("n","v","a")):
            weights[cursor] = 8
        elif i and tag.startswith("n") and tokens[i-1].flag == "uj" and right[:1] in ("n","v"):
            weights[cursor] = 5
        head = tokens[i+1].word
        if not word[-1].isalnum() or not head[0].isalnum():
            continue
        # Compact designators, qualifiers and their heads. Do not absorb
        # a following predicate merely because it also consists of Hanzi.
        latin = tag == "eng" and any(c.isalpha() for c in word)
        # A dictionary may split an unfamiliar ABB name into A + BB.
        # Bind isolated stems to reduplicated nominal/adjectival endings.
        # Keep genuine pronoun + verb repetitions (我 / 试试) separable.
        if (len(word) == 1 and len(head) == 2 and head[0] == head[1]
                and word != head[0] and tag[:1] in ("n", "v", "a")
                and right[:1] in ("m", "n", "a", "z") and right != "vn"
                and head[0] not in "哈啊嘿嗯呵喂哎"):
            joined.update((cursor, cursor + 1))
        if latin and right.startswith("n") and 2 <= len(head) <= 4:
            joined.add(cursor)
        if right == "eng" and head[0].isalpha() and len(word) <= 2 and tag == "v":
            weights[cursor] = 17
        if word in {"老款","新款","这款","这台","旧款"} and right.startswith("n"):
            joined.add(cursor)
        if word in {"前","近","第"} and re.fullmatch(r"[零一二两三四五六七八九十\d]+代",head):
            joined.add(cursor)
        # A one-character object followed by 的 modifies the following noun.
        # A longer object can still be a good cut when reading speed is high.
        if (tag.startswith("v") and len(word) >= 2 and len(head)==1 and
                right.startswith("n") and raw[cursor+1:cursor+2]=="的"):
            joined.update((cursor,cursor+1,cursor+2))
        if tag.startswith("v") and right == "ug" and head == "过":
            joined.add(cursor)
        if head == "后" and re.fullmatch(r"[零〇一二三四五六七八九0-9][零〇五05]", word):
            joined.add(cursor)
        if (right == "f" and head in {"里","中","上","下","内","里面","上面","下面","之后","之前","以来","当中"}
                and (tag.startswith("n") or tag in ("eng","m","q","vn","t"))):
            joined.add(cursor)
        if (head == "时" or head.startswith("儿") and head in ("儿","儿时")) and (
            tag.startswith(("v","n")) or tag=="eng"
        ):
            joined.add(cursor)
        if len(word)==1 and tag.startswith("v") and head.endswith("儿") and len(head)<=3:
            joined.add(cursor)
        if word=="双" and len(head)==1 and right.startswith("v"):
            joined.add(cursor)
        # A clause boundary belongs before the adverb, not between the
        # adverb and the predicate. Let a genuine pause override the bias.
        if tag=="d" and right.startswith(("v","a","d")):
            weights[cursor] = 18
        if right=="d" and (tag.startswith("n") or tag=="q"):
            weights[cursor] = -6
        if (word.endswith("款") or word in ("新","老","高","低")) and right.startswith("n"):
            weights[cursor] = 16
        if right.startswith("n") and word in ("英寸","寸","GB","TB","MHz","GHz"):
            joined.add(cursor)
        if tag in ("v","vn","a") and len(word)>=2 and raw.startswith(("在了","到了","成了"),cursor):
            joined.add(cursor)
        if latin and right=="v" and head.endswith("化") and len(head)<=3:
            joined.add(cursor)
        if tag in ("v","vn") and head=="的" and re.match(r"的[新旧老]?[A-Za-z]",raw[cursor:]):
            weights[cursor] = 16
        if tag in ("m","q","t") and head=="所有" and re.match(r"所有[A-Za-z]",raw[cursor:]):
            joined.add(cursor)
        if tag=="v" and word=="有" and right.startswith(("n","v")) and 1<len(head)<4:
            weights[cursor] = 18
            if raw.startswith(("的","呢"),cursor+len(head)):
                joined.add(cursor)
        # Keep a short degree modifier with the noun it qualifies.
        if tag in ("a","d") and len(word)>=2 and word[0] in "高低超多全" and right.startswith("n"):
            joined.add(cursor)
        if tag.startswith("n") and len(word)==2 and head in ("大","小","重","轻") and i+2<len(tokens):
            change=tokens[i+2]
            if change.flag=="v" and len(change.word)==1 and raw.startswith("的",cursor+2):
                joined.update((cursor,cursor+1))
        if tag=="uj" and right=="eng" and head[0].isalpha():
            weights[cursor]=24
            if i and tokens[i-1].flag.startswith("n") and len(tokens[i-1].word)<=3:
                joined.add(cursor)
        if head in ("但是","而且","不过","因此","但是呢") and word[-1].isalnum():
            weights[cursor]=-6
        if tag in ("p","c") and len(word)<=2 and word not in {"是","不是"}:
            weights[cursor] = max(10,weights.get(cursor,0))
        if tag in ("q","m") and right.startswith("n"):
            weights[cursor] = max(9,weights.get(cursor,0))
        if right.startswith("n") and tag in ("n","a","b") and len(word)+len(head)<=6:
            weights[cursor] = max(9,weights.get(cursor,0))
        if word in ("本期","这期","本次","这次","本地") and (right.startswith("n") or right=="eng"):
            weights[cursor] = 14
    return weights, joined


def boundaries(w, ts, ends, terms, *, inside=None):
    v = [row[0] for row in w]
    n = len(v)
    raw = "".join(v)
    if inside is None:
        inside = _word_joins(raw, terms)
    result_joins = phrase_joins(raw)
    counts = counting_joins(raw)
    cadence = _syntax(raw)[0] if len(w) > 5 else {}
    cursor = 0
    scores = [0] * (n + 1)
    for i, z in enumerate(v[:-1], 1):
        cursor += len(z)
        a = "".join(v[max(0, i - 5) : i])
        b = "".join(v[i : i + 5])
        ch = a[-1]
        delay = max(0, ts[i] - ends[i - 1])
        if ch in "。？！!?…；;":
            p = -10
        elif ch in "，、,:：":
            p = -5
            if ch in "，," and delay >= 0.14:
                p -= 7
            # A short balanced enumeration should normally remain on one card.
            if ch == "、" and delay < 0.18 and re.fullmatch(r"[\u3400-\u9fff]{2,4}",a[-5:-1]) and re.match(r"[\u3400-\u9fff]{2,4}",b):
                p += 7
        else:
            p = 2.2
            if cursor in inside:
                p += 15
            if delay <= .4 and cursor in result_joins:
                p += 48
            if delay <= .4 and a.endswith(("有点像", "就像", "很像", "更像", "特别像")):
                p += 24
            if (
                ch
                in "一这那第个每到不和及与被向能给让把还从更就正又对给想或在可要过都但也为会该以于很最有才多了是跟将比会"
            ):
                p += 5
            if (
                b[0] in "的地得了呢吗啊吧呀么嘛哎啦着们嘞呐哈"
                and ch not in "了吧呀啊呢哈"
            ):
                p += 7
            if b.startswith(
                (
                    "然后",
                    "但是",
                    "所以",
                    "还是",
                    "我觉得",
                    "你看",
                    "当时",
                    "接下来",
                    "就是",
                    "如果",
                    "因为",
                    "大家",
                    "这里",
                    "这个时候",
                    "那我们",
                    "现在",
                    "其实",
                    "而且",
                    "或者",
                    "以及",
                    "或是",
                    "不过",
                    "可是",
                    "需要",
                    "才能",
                    "比如",
                    "所以说",
                )
            ):
                p -= 5
            if ch in "吗吧呢呀啊嘛啦":
                p -= 4
            if new_subject(a, b):
                p -= 5
            # A quantifier or an attributive prefix belongs with its noun.
            # Avoid forcing a join at a genuine pause or a punctuation mark.
            if delay <= 0.40 and _DETACHED_MODIFIER.search(a) and b[0] not in "了呢吗吧啊呀" and cadence.get(cursor, 0)>=0:
                p += 18
            if delay <= 0.40 and ch in "打去拆卸刷扔丢擦洗关剪清删拿吃撕切用烧减" and b.startswith("掉"):
                p += 15
            if (
                re.search("[0-9一二三四五六七八九十]$", a)
                and b[0] in "台个米斤分秒天只套种次块元月分钟万岁百千根张件趟"
            ):
                p += 18
            # A pause following the first word of a new sentence must not
            # make that word stick to the previous sentence on screen.
            if re.search(
                r"[。？！!?；;][”」』]?(?:[你您我他她它牠祂这那有把被从让在但而]|[你我他她它]们|然后|接着|但是|如果|因为|所以)$",
                a,
            ):
                p += 30
        if cursor in counts and delay < 0.80:
            p += 55
        if delay <= 0.40 and ch not in "。？！!?…；;":
            tail = a.rstrip("，,").removesuffix("呢")
            if tail.endswith(_CONNECTORS):
                p += 13
        if ch == "…" and delay < 0.85:
            fragment = re.split(r"[。！？!?；，,]", a.rstrip("…"))[-1]
            if fragment and len(fragment) <= 4 and b.startswith(fragment[0]):
                p += 40
        if ch == "、" and cursor in inside and delay < 0.85:
            p += 40
        if delay < 0.25:
            p += cadence.get(cursor,0)
        scores[i] = p - min(12, max(0, delay - 0.06) * 17)
    scores[n] = -8
    return scores


def _join_continuations(parts, vals, ts, te, maxlen):
    """Keep a short continuous phrase on one card. Use source punctuation
    before stripping it for display, so two finished sentences stay separate.
    Each part is a half-open slice of the original tokens.
    """
    joined = []
    for start, stop in parts:
        if joined:
            first = joined[-1][0]
            left = "".join(vals[first:start])
            # A brief hesitation before the object need not break a complete
            # instruction. Keep this exception local to a single short cue.
            suspended = left.endswith(
                ("要用", "又用", "再用", "按住", "先把", "再把", "就把")
            )
            lead_in = len(letters(left)) <= 2 and left.endswith(("，", ","))
            if (
                (vals[start - 1][-1].isalnum() or lead_in)
                and ts[start] - te[start - 1]
                <= (0.91 if suspended else 0.61 if lead_in else 0.60)
                and te[stop - 1] - ts[first] <= 5.40
                and sum(width(v) for v in vals[first:stop]) <= maxlen + 0.02
            ):
                joined[-1] = (first, stop)
                continue
        joined.append((start, stop))
    return joined


# Append once after the final measured phoneme, never past the next onset.
# Short-gap bridging is a separate, reversible display choice.
SPEECH_TAIL = 0.18


def compose(text, starts, ends, duration, terms=(), maxlen=18, *, pauses=()):
    w = atoms(text)
    if not w:
        return []
    pos = 0
    ts = []
    te = []
    for v, z in w:
        i = pos
        j = pos + len(z)
        pos = j
        ts.append(min(duration - 0.009, starts[i]))
        te.append(min(duration, max(starts[j - 1] + 0.03, ends[j - 1])))
    assert pos == len(starts), (len(starts), pos)
    n = len(w)
    p = boundaries(w, ts, te, terms)
    vals = [a[0] for a in w]
    sections = {i for i in range(1, n) if starts_new_section(vals[i - 1], "".join(vals[i : i + 7]))}
    # A sentence-final syllable is cheap to include, expensive to display
    # alone. Prefer the end of the spoken clause over a cut just before it.
    # A punctuation mark or a longer pause before it suggests a new reaction.
    tails = {
        i for i in range(1, n - 1)
        if len(w[i][1]) == 1 and vals[i].endswith(("？", "?", "！", "!", "。"))
        and vals[i - 1][-1].isalnum()
        and ts[i] - te[i - 1] <= 0.12
        and ts[i + 1] - te[i] > max(0.06, ts[i] - te[i - 1])
    }
    for i in tails:
        p[i] += 48
        p[i + 1] = min(p[i + 1], -12)
    # A quoted reaction often introduces a question. A question mark on
    # a one-syllable lead-in is not by itself the end of that question.
    lead_ins = {
        i
        for i in range(n - 1)
        if i not in tails
        and re.fullmatch(r"[“「『]?[嗯诶咦啊][?？]", vals[i])
        and re.match(r"我|你|这|那|是|怎|难道|为什|谁|哪", "".join(vals[i + 1 : i + 4]))
        and ts[i + 1] - te[i] <= 0.38
    }
    # A comma in "好，接下来…" is weaker than the sentence stop before 好.
    for i in range(1, n - 1):
        label = vals[i]
        if (
            re.fullmatch(r"[啊哇咦诶哎嗯][，,]", label)
            and vals[i - 1].endswith(("。", "！", "？", "!", "?"))
            and vals[i + 1].startswith(("就", "才", "也", "真", "还"))
            and ts[i + 1] - te[i] <= 0.35
        ):
            lead_ins.add(i)
        if ts[i + 1] - te[i] <= 0.35 and spoken_lead(
            vals[i - 1], label, "".join(vals[i + 1 : i + 7])
        ):
            lead_ins.add(i)
            sections.discard(i + 1)
        if (
            i + 2 < n
            and ts[i + 2] - te[i + 1] <= 0.35
            and spoken_lead(vals[i - 1], label + vals[i + 1], "".join(vals[i + 2 : i + 8]))
        ):
            sections.add(i)
            sections.discard(i + 2)
            p[i + 1] += 48
            p[i + 2] += 48
    for i in lead_ins:
        sections.add(i)
        p[i + 1] += 48
    for i in tails:
        sections.discard(i)
    widths = [width(s) for s in vals]
    dp = [(0.0, -1)] + [(1e15, -1)] * n
    for i in range(n):
        wid = pen = 0.0
        for j in range(i + 1, min(n, i + 31) + 1):
            wid += widths[j - 1]
            gap = ts[j - 1] - te[j - 2] if j > i + 1 else 0
            span = te[j - 1] - ts[i]
            if j > i + 1 and (wid > maxlen + 0.02 or span > 5.5 or gap > 1.05 or ts[j-1] in pauses or j-1 in sections):
                break
            if j > i + 1:
                pen += max(0.0, gap - 0.26) * 16
                if j-2 not in lead_ins and vals[j - 2].rstrip("”」』").endswith(("。", "？", "！", "?", "!")) and (
                    vals[j - 1].startswith(tuple("我你他她它这那但而因为所就"))
                    or "".join(vals[j - 1 : j + 2]).startswith(
                        ("接下来", "随后", "接着", "如果", "然后")
                    )
                ):
                    # A later pause is often stronger acoustically than the
                    # sentence stop. Do not let it pull a new subject backwards.
                    pen += 29
                elif p[j - 1] < -9:
                    pen += 5
            show = min(ts[j] if j < n else duration, te[j - 1] + 0.20) - ts[i]
            cost = (
                7.25
                + (wid - 12.2) ** 2 * 0.065
                + max(0, wid - 16) * 1.7
                + max(0, 1.00 - show) * 15
                + max(0, show - 4) * 2
                + max(0, wid - 9.8 * show) * 0.65
                + pen
                + p[j]
            )
            if dp[i][0] + cost < dp[j][0]:
                dp[j] = (dp[i][0] + cost, i)
    parts = []
    j = n
    while j:
        i = dp[j][1]
        assert i >= 0
        parts.append((i, j))
        j = i
    seq = []
    for i, j in _join_continuations(reversed(parts), vals, ts, te, maxlen):
        s = "".join(vals[i:j]).strip(" ，,、。；;：:")
        seq.append([ts[i], min(duration, te[j - 1] + SPEECH_TAIL), s])
    seq = regulate(seq, duration)
    assert letters("".join(t for a, b, t in seq)) == letters(text)
    return seq


def regulate(seq, duration):
    # Shared boundaries are permitted. A small gap is preferred at phrase joins.
    for i, r in enumerate(seq):
        if i + 1 < len(seq):
            r[1] = min(r[1], seq[i + 1][0])
    for i, r in enumerate(seq):
        a, b, s = r
        left = seq[i - 1][1] if i else 0.0
        right = seq[i + 1][0] if i + 1 < len(seq) else duration
        desired = min(1.35, 0.68 + width(s) * 0.051)
        b = min(right, max(b, a + desired))
        a = max(left, a - min(0.14, max(0.0, desired - (b - a))))
        r[0], r[1] = round(max(0, a), 3), round(min(duration, b), 3)
    i = 0
    while i < len(seq):
        a, b, s = seq[i]
        if b - a < 0.50 and len(seq) > 1:
            join = []
            if i > 0 and a - seq[i - 1][1] < 0.27:
                join.append((width(s + seq[i - 1][2]), i - 1))
            if i + 1 < len(seq) and seq[i + 1][0] - b < 0.27:
                join.append((width(s + seq[i + 1][2]), i))
            if join and (min(join)[0] <= 20 or b - a < 0.06):
                _, j = min(join)
                r1, r2 = seq[j : j + 2]
                line = r1[2] + ("" if r1[2][-1] in "，。！？?!、：" else "，") + r2[2]
                seq[j : j + 2] = [[r1[0], max(r1[1], r2[1]), line]]
                i = max(0, j - 1)
                continue
        i += 1
    return seq


def validate(seq, duration):
    for i, (a, b, t) in enumerate(seq):
        assert (
            0 <= a < b <= duration + 0.001
            and t.count("\n") <= 1
            and all(line.strip() for line in t.split("\n"))
        ), (
            i,
            a,
            b,
            t[:15],
            duration,
        )
        assert not i or a >= seq[i - 1][1], (i, seq[i - 1], a)
    assert parse_srt(dump(seq)) == seq
    return dict(
        cues=len(seq),
        short=sum(b - a < 0.55 for a, b, t in seq),
        long=sum(b - a > 5.6 for a, b, t in seq),
        fast=sum(width(t) / (b - a) > 10.5 for a, b, t in seq),
        large=sum(any(width(s) > 20 for s in t.split("\n")) for a, b, t in seq),
        maxwidth=round(
            max((width(s) for a, b, t in seq for s in t.split("\n")), default=0), 2
        ),
    )


def join_interjection(text, starts, ends):
    """An ASR cut can leave a connective alone at a spurious sentence end."""
    pattern = re.compile(
        r"(?P<stop>[。！？!?])(?P<sound>[啊哇咦诶哎嗯])(?:，|,)?(?P<link>就|才|也|真|还)[。](?=[这那我你怎是有没])"
    )

    def repair(m):
        i = len(letters(text[: m.start("link")]))
        if i + 1 >= len(starts) or starts[i + 1] - ends[i] > 0.35 or starts[i] - ends[i - 1] > 0.35:
            return m[0]
        return m["stop"] + m["sound"] + "，" + m["link"]

    return pattern.sub(repair, text)


def projection(s, lines, alt):
    x = letters(s)
    y = letters(alt)
    m = {0: 0, len(x): len(y)}
    for lab, a, b, c, d in Lev.opcodes(x, y):
        if lab == "equal":
            for j in range(b - a):
                m[a + j] = c + j
        else:
            for j in range(b - a):
                m.setdefault(a + j, round(c + (d - c) * j / max(1, b - a)))
    m[0] = 0
    z = []
    pos = 0
    zt = []
    for token, core in atoms(alt):
        zt.append(token)
        zt.extend([""] * (len(core) - 1))
    for row in lines:
        j = pos + len(letters(row[2]))
        q = "".join(zt[m[pos] : m[j]]).strip("。 ，,")
        z.append(q)
        pos = j
    return z
