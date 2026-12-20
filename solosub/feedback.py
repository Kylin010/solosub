"""General error preferences derived from approved labels. No names, media or quotations are exported."""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .captions import letters

KIND = "solosub-feedback-v1"
PARTICLES = "啊呀啦了喽咯呢哟哦嘛吧呐哈诶欸唉儿呗喵"
_RIGHT_CONTEXT = str.maketrans("地得", "的的")
RULES = {
    "key": ("按键", "手柄按键要逐个复听字母、数字及组合。区分 L 和 R、单按和同时按、按住和松开。改键或口误以实际读音为准。"),
    "term": ("专名", "同一个角色、地点或术语前后应一致，警惕丢掉中间一个字，也不要擅自扩写简称。"),
    "ending": ("轻声尾音", "按实际读音保留句末语气词和儿化。听清的不同元音不可互换，也不要凭句式添字。"),
    "repeat": ("重复与犹豫", "按原声保留改口、犹豫和重复的次数，停顿处加逗号，完整句子不要提前截断。"),
    "laugh": ("笑声", "保留主讲人确实发出的笑声，区分一次和多次，避免从配乐或人物配音里猜笑声。"),
    "spelling": ("同音写法", "同音词依据游戏语境和已知词表选字，不要只按最常见写法。"),
    "unclear": ("疑难音字", "结合整句复听发音含混但仍可辨认的字。常用搭配不一定符合实际读音。"),
    "relation": ("句中关系词", "辨明句中轻读的判断词和修饰词，区分说话人在下判断还是修饰名词。"),
    "reduplication": ("叠词误听", "听清表示程度或方式的叠词。相同音节连读时不要把它猜成两个不同的字。"),
    "speaker_name": ("主播自称", "依据当前主讲人的实际自称和上下文区分名字、简称与代词，不主动补出主语。"),
    "short_timing": ("单字时机", "单字语气词要核对起音和下一句的关系，不能只凭游戏音效补字。"),
    "subject": (
        "称呼与指代",
        "辨清自称、听众称呼和代词。区分“他们”和“它们”时看说话者的视角、所指角色与作品中已知的称呼，不能仅按物种选字。",
    ),
    "omit": ("短句遗漏", "背景较响时也检查短促的人声与半句话，纯音效不写。"),
    "non_speech": (
        "背景误写",
        "游戏解说中，别把角色拟声或背景音凑成主播台词。保留主播朗读、模仿、真实重复和演示中刻意播放的对话。",
    ),
}


def different_particle(a, b):
    """Identify a disputed final particle, keeping spelling preferences separate."""
    return bool(
        a and b and a[:-1] == b[:-1] and a[-1] != b[-1]
        and a[-1] in PARTICLES and b[-1] in PARTICLES
        and {a[-1], b[-1]} != {"喽", "咯"}
    )


_SIDE_KEY = re.compile(r"(?<![a-z0-9])(?:[lr]\s*[123一二三bt]|z\s*[lr])(?![a-z0-9])", re.I)
_SINGLE_KEY = re.compile(r"(?<![a-z0-9])[abxylr](?![a-z0-9])", re.I)
_CONTROL = re.compile(r"按键|按下|按住|按着|松开|手柄|摇杆|跳跃|翻滚|蹲下|锁定|冲刺|战技|轻攻击|重攻击|视角|键位|连按|按[abxylr]", re.I)
_KEY_DIGIT = str.maketrans("一二三", "123")


def controls(text):
    """Return key names in spoken order. A lone letter needs game context."""
    s = unicodedata.normalize("NFKC", text)
    matches = list(_SIDE_KEY.finditer(s))
    if matches or _CONTROL.search(s):
        matches += list(_SINGLE_KEY.finditer(_SIDE_KEY.sub(lambda m: " " * len(m[0]), s)))
    return tuple(
        "".join(m[0].split()).upper().translate(_KEY_DIGIT)
        for m in sorted(matches, key=lambda x: x.start())
    )


def key_disagreement(first, second):
    """Flag a mismatch, not a preference for a default mapping or the majority."""
    a, b = controls(first), controls(second)
    if a == b:
        return False
    if _CONTROL.search(first) or _CONTROL.search(second):
        return True
    # Standalone key names may have no verbs. Avoid false positives such as
    # model numbers, cache levels or ordinary running text.
    return bool(a and b and all(
        letters(s).translate(_KEY_DIGIT) == "".join(keys).lower()
        for s, keys in ((first, a), (second, b))
    ))


def structural_confusions(first, second):
    """Classify local disagreements without deciding which draft is correct."""
    a, b = letters(first), letters(second)
    if not a or not b or a == b:
        return set()
    found = set()
    if key_disagreement(first, second):
        found.add("key")
    # Match the immediate neighborhoods even when the two draft boundaries
    # have drifted. A shared noun on its own is insufficient evidence.
    for x, y in ((a, b), (b, a)):
        for i, c in enumerate(x):
            if 1 <= i < len(x) - 1 and c == "是" and x[i-1:i+2] not in y:
                if x[i - 1] + "的" + x[i + 1] in y:
                    found.add("relation")
            if i + 1 >= len(x) or x[i + 1] != c or not "\u4e00" <= c <= "\u9fff":
                continue
            if c in "哈啊呵嘿嗯喵哎":
                continue
            if len(x) == len(y) == 2 and y[0] != y[1]:
                found.add("reduplication")
            elif len(x) >= 5:
                # Only care about a changed pair anchored by the same
                # surroundings, not two unrelated references in a sentence.
                left, right = x[max(0, i - 2):i], x[i + 2:i + 4]
                if len(left) + len(right) < 2:
                    continue
                for j in range(len(y) - 1):
                    if (j >= len(left) and y[j-len(left):j] == left
                            and y[j+2:j+2+len(right)].translate(_RIGHT_CONTEXT) == right.translate(_RIGHT_CONTEXT)
                            and y[j] != y[j+1] and c not in y[j:j+2]):
                        found.add("reduplication")
                        break
    return found


def tags(item):
    """Use only a fixed label vocabulary. No free text crosses speakers."""
    declared = item.get("issues", [])
    if not isinstance(declared,list) or any(k not in RULES for k in declared):
        raise ValueError("有无法识别的标注种类。")
    kinds=set(declared)
    target=letters(item.get("term")or item.get("text",""))
    for raw in item.get("confusions",[]):
        heard=letters(raw)
        kinds.update(structural_confusions(item.get("term") or item.get("text", ""), raw))
        if (target and target[-1] in PARTICLES and target[:-1] == heard) or different_particle(target, heard):
            kinds.add("ending")
        if target.count("哈")!=heard.count("哈")and target.count("哈")>=2:
            kinds.add("laugh")
        if len(target)>=3 and target[0]==heard[:1] and target[-1]==heard[-1:] and len(target)>len(heard):
            kinds.add("term")
    return sorted(kinds)


def learn(documents):
    counts=Counter()
    used=set()
    for doc in documents:
        if doc.get('kind')!='solosub-confirmed' or doc.get('version')!=1:
            raise ValueError('仅接受已确认标注。')
        for item in doc["entries"]:
            if item.get("confirmed") is not True:
                continue
            source = item.get("source") or doc.get("source")
            if source is not None and not isinstance(source, str):
                raise ValueError("标注的来源应为文件名或视频编号。")
            key=(doc.get("speaker"),source,item.get("start"),item.get("end"))
            if key in used:continue
            used.add(key)
            counts.update(tags(item))
    return {"kind":KIND,"confirmed":len(used),"counts":dict(sorted(counts.items()))}


def load(path):
    data=json.loads(Path(path).read_text("utf-8-sig"))
    if (not isinstance(data,dict) or set(data)!= {"kind","confirmed","counts"} or data["kind"]!=KIND
            or type(data["confirmed"]) is not int or data["confirmed"]<1 or not isinstance(data["counts"],dict)
            or any(k not in RULES or type(n)is not int or n<1 or n>data["confirmed"] for k,n in data["counts"].items())):
        raise ValueError("通用标注统计无效，拒绝引入档案外的文字。")
    return data


def instructions(data):
    # Keep the most frequently flagged issue first. Ties are deterministic.
    priorities=sorted(data["counts"],key=lambda k:(-data["counts"][k],k))
    return " ".join(RULES[k][1]for k in priorities)


def main():
    p=argparse.ArgumentParser(description="将已确认标注汇总为跨主播的复核偏好。只存类型和计数。")
    p.add_argument("output",type=Path)
    p.add_argument("labels",type=Path,nargs="+")
    args=p.parse_args()
    if args.output.resolve() in {src.resolve()for src in args.labels}:
        p.error("输出必须与原始标注分开。")
    stats=learn([json.loads(src.read_text('utf-8-sig'))for src in args.labels])
    if not stats["counts"]:p.error("没有确认过的问题类型。")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    from .speaker import _write
    _write(args.output,json.dumps(stats,ensure_ascii=False,indent=2).encode())
    print("已写入",len(stats["counts"]),"类复核偏好，不含录音、原话或姓名。")


if __name__=="__main__":main()
