"""Version-bound game terminology; no file paths, viewing history, speech or queries are sent."""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

import requests

from ..network import http
import time

from .. import dialogue, webcheck
from ..captions import letters

PATCH_URL = "https://op.gg/zh-cn/slay-the-spire2/patch-notes"
ZZZ_SOURCE = "https://zenless.hoyoverse.com/zh-cn/main?catchSpider=1"
PVP_URL = "https://pvp.qq.com/web201605/js/"
PVP_LISTS = {"herolist": "cname", "item": "item_name", "summoner": "summoner_name"}
TERMS = re.compile(r"[\u3400-\u9fffA-Za-z0-9éÉ·!！\- ]{1,32}")
from .keys import STORE
DEFAULT = STORE / "games"
PRTS = "https://prts.wiki/api.php"


def scope(scene):
    title = " ".join(str(scene.get(k, "")) for k in ("title", "category", "tags"))
    simplified = letters(title)
    tower = any(
        x in simplified for x in ("杀戮尖塔2", "杀戮尖塔二", "slaythespire2", "尖塔2")
    )
    zzz = any(x in simplified for x in ("绝区零", "zenlesszonezero"))
    arena = "王者荣耀" in simplified or "honorofkings" in simplified
    ark = (
        "明日方舟" in simplified
        or "arknights" in simplified
        or any(
            letters(term) in ("明日方舟", "arknights")
            for term in scene.get("keywords", ())
        )
    )
    ark = ark and not any(k in simplified for k in ("终末地", "endfield"))
    if sum((tower, zzz, arena, ark)) != 1:
        return None, None
    if ark:
        return "arknights", None
    if arena:
        return "hok", None
    if zzz:
        return "zzz", None
    m = re.search(r"(?<![\d.])[vV]?(0\.\d{1,4}\.\d{1,3})(?![\d.])", title)
    if m:
        return "sts2", m[1]
    m = re.search(r"(?<!\d)([1-9]\d{2})\s*版本", title)
    return "sts2", f"0.{m[1]}.0" if m else None


def parse_patch(markup, expected):
    title = re.search(
        r"<title>\s*v([0-9.]+)\s*·[^<]*Slay the Spire 2[^<]*</title>", markup, re.I
    )
    if not title or title[1] != expected:
        return []
    labels = re.findall(r'aria-label="([^<>"]{1,60}) · 改动前 / 改动后"', markup)
    clean = [html.unescape(x).strip() for x in labels]
    return list(dict.fromkeys(x for x in clean if TERMS.fullmatch(x) and letters(x)))[
        :120
    ]


def request_patch():
    with http("get",
        PATCH_URL, timeout=(5, 12), stream=True, allow_redirects=False
    ) as r:
        if r.status_code != 200:
            return ""
        data = bytearray()
        for b in r.iter_content(65536):
            data.extend(b)
            if len(data) > 5_000_000:
                return ""
    return data.decode("utf8", "replace")


def arena_catalog(cache, online, domains):
    from concurrent.futures import ThreadPoolExecutor

    out = dict(
        game="hok",
        version=None,
        source=PVP_URL,
        terms=[],
        status="not_cached",
        lists={},
    )
    if domains and not webcheck.belongs("pvp.qq.com", domains):
        out["status"] = "outside_scope"
        return out

    def fetch(entry):
        field = PVP_LISTS[entry]
        url = PVP_URL + entry + ".json"
        path = cache / ("hok-" + entry + ".json")
        prior = []
        if path.exists():
            try:
                item = json.loads(path.read_text("utf8"))
                names = item["terms"]
                if (
                    item["source"] == url
                    and item["fingerprint"] == dialogue.signature(names)
                    and all(TERMS.fullmatch(v) for v in names)
                ):
                    prior = names
                    if time.time() - path.stat().st_mtime < 86400:
                        return prior, "cached"
            except (KeyError, TypeError, ValueError, OSError):
                pass
        if online:
            try:
                with http("get",
                    url, timeout=(4, 9), allow_redirects=False, stream=True
                ) as r:
                    if r.status_code != 200:
                        raise ValueError()
                    body = bytearray()
                    for chunk in r.iter_content(65536):
                        body.extend(chunk)
                        if len(body) > 2000000:
                            raise ValueError()
                records = json.loads(body.decode("utf-8-sig"))
                if not isinstance(records, list):
                    raise ValueError()
                names = list(
                    dict.fromkeys(
                        v[field].strip()
                        for v in records
                        if isinstance(v, dict)
                        and isinstance(v.get(field), str)
                        and TERMS.fullmatch(v[field].strip())
                        and letters(v[field])
                    )
                )
                if not 1 <= len(names) <= 500:
                    raise ValueError()
                dialogue.save(
                    path,
                    dict(
                        source=url, terms=names, fingerprint=dialogue.signature(names)
                    ),
                )
                return names, "downloaded"
            except (ValueError, OSError, requests.RequestException):
                pass
        return prior, "cached" if prior else "unavailable"

    with ThreadPoolExecutor(max_workers=3) as pool:
        for label, (names, status) in zip(
            PVP_LISTS, pool.map(fetch, PVP_LISTS), strict=True
        ):
            out["lists"][label] = {"count": len(names), "status": status}
            out["terms"].extend(names)
            if label == "herolist":
                out["names"] = names
    out["terms"] = list(dict.fromkeys(out["terms"]))
    states = {z["status"] for z in out["lists"].values()}
    out["status"] = (
        "partial"
        if "unavailable" in states and out["terms"]
        else "downloaded"
        if "downloaded" in states
        else "cached"
        if out["terms"]
        else "unavailable"
    )
    return out


def operator_index(cache, online, domains):
    """Download just public category titles. Never submit speech, filenames or a guessed name."""
    out = dict(
        game="arknights", version=None, source=PRTS, status="not_cached", terms=[]
    )
    if domains and not webcheck.belongs("prts.wiki", domains):
        return {**out, "status": "outside_scope"}
    path = cache / "arknights-operators-v1.json"
    try:
        item = json.loads(path.read_text("utf8"))
        names = item["names"]
        if (
            item["source"] == PRTS
            and isinstance(names, list)
            and len(names) <= 3000
            and all(isinstance(n, str) and TERMS.fullmatch(n) for n in names)
            and dialogue.signature(names) == item["fingerprint"]
        ):
            out.update(item, status="cached")
            if time.time() - path.stat().st_mtime < 86400:
                return out
    except (OSError, TypeError, ValueError, KeyError):
        pass
    if not online:
        return out
    params = dict(
        action="query",
        list="categorymembers",
        cmtitle="分类:干员",
        cmlimit=500,
        cmnamespace=0,
        cmprop="title",
        format="json",
    )
    names = []
    try:
        for _ in range(6):
            r = http("get",
                PRTS,
                params=params,
                headers={"User-Agent": "SoloSub/1.0 (local terminology lookup)"},
                timeout=(3, 7),
                allow_redirects=False,
            )
            if r.status_code != 200 or len(r.content) > 1_000_000:
                return out
            data = r.json()
            for entry in data["query"]["categorymembers"]:
                name = entry["title"]
                if isinstance(name, str) and TERMS.fullmatch(name):
                    names.append(name)
            token = data.get("continue", {}).get("cmcontinue")
            if not token:
                break
            params["cmcontinue"] = token
        else:
            return out
        names = sorted(set(names))
        if len(names) < 100:
            return out
        saved = dict(source=PRTS, names=names, fingerprint=dialogue.signature(names))
        out.update(saved, status="downloaded")
        dialogue.save(path, saved)
    except (
        requests.RequestException,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
    ):
        if not out.get("names"):
            out["status"] = "unavailable"
    return out


def resolve(scene, *, online=False, domains=(), cache=DEFAULT):
    game, ver = scope(scene)
    out = dict(game=game, version=ver, source=None, terms=[], status="not_applicable")
    if not game:
        return out
    if game == "arknights":
        return operator_index(cache, online, domains)
    if game == "hok":
        return arena_catalog(cache, online, domains)
    if game == "zzz":
        out.update(
            source=ZZZ_SOURCE,
            status="local",
            names=["千夏", "南宫羽", "爱芮"],
            terms=[
                "绝区零",
                "新艾利都",
                "邦布",
                "绳匠",
                "妄想天使",
                "千夏",
                "南宫羽",
                "爱芮",
            ],
        )
        return out
    out.update(source=PATCH_URL, status="no_version")
    if not ver:
        return out
    if domains and not webcheck.belongs("op.gg", domains):
        out["status"] = "outside_scope"
        return out
    path = cache / ("sts2-" + ver + ".json")
    if path.is_file():
        data = json.loads(path.read_text("utf8"))
        names = data.get("terms", [])
        if (
            data.get("version") == ver
            and data.get("source") == PATCH_URL
            and names
            and len(names) <= 120
            and all(isinstance(x, str) and TERMS.fullmatch(x) for x in names)
            and data.get("fingerprint") == dialogue.signature(names)
        ):
            out.update(status="cached", terms=names)
            return out
    out["status"] = "not_cached"
    if not online:
        return out
    try:
        stream = request_patch()
    except requests.RequestException:
        out["status"] = "unavailable"
        return out
    names = parse_patch(stream, ver)
    if not names:
        out["status"] = "version_or_layout_mismatch"
        return out
    dialogue.save(
        path,
        dict(
            source=PATCH_URL,
            version=ver,
            terms=names,
            fingerprint=dialogue.signature(names),
        ),
    )
    out.update(status="downloaded", terms=names)
    return out
