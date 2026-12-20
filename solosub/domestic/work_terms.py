"""Title-scoped, source-backed terminology. A reference never edits speech."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests

from ..network import http

from .. import dialogue, webcheck
from . import library


def _public(params):
    response = http("get",
        library.PRTS,
        params=dict(format="json", formatversion=2, **params),
        timeout=(3, 7),
        allow_redirects=False,
        headers={"User-Agent": "SoloSub/1.0 (local terminology lookup)"},
    )
    if response.status_code != 200 or len(response.content) > 1_000_000:
        raise ValueError("目录不可用")
    return response.json()


def _cached(key, cache, online, fetch):
    path = Path(cache) / ("catalog-" + dialogue.signature(key)[:24] + ".json")
    previous = None
    try:
        obj = json.loads(path.read_text("utf8"))
        if (
            isinstance(obj, dict)
            and obj.get("key") == key
            and isinstance(obj.get("data"), dict)
            and obj.get("digest") == dialogue.signature(obj["data"])
        ):
            previous = obj["data"]
            if time.time() - path.stat().st_mtime < 7 * 86400:
                return previous
    except (OSError, ValueError, TypeError):
        pass
    if online:
        try:
            result = fetch()
            if result:
                dialogue.save(
                    path,
                    {"key": key, "data": result, "digest": dialogue.signature(result)},
                )
                return result
        except (
            requests.RequestException,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
        ):
            pass
    return previous or {}


def _aliases():
    # The public category URL is constant. No transcript or upload title is sent.
    params = {
        "action": "query",
        "generator": "categorymembers",
        "gcmtitle": "分类:干员",
        "gcmnamespace": 0,
        "gcmlimit": "max",
        "prop": "redirects",
        "rdnamespace": 0,
        "rdprop": "title",
        "rdlimit": "max",
    }
    found = {}
    for _ in range(8):
        obj = _public(params)
        for page in obj["query"]["pages"]:
            title = page["title"]
            if not library.TERMS.fullmatch(title):
                continue
            for redirect in page.get("redirects", []):
                alias = redirect["title"]
                if re.fullmatch(r"[A-Z][A-Z0-9]{0,5}", alias) and alias != title:
                    found[alias] = title
        continuation = {
            k: v
            for k, v in obj.get("continue", {}).items()
            if k in ("rdcontinue", "gcmcontinue", "continue") and isinstance(v, str)
        }
        if not continuation:
            return dict(sorted(found.items()))
        params.update(continuation)
    return {}


def parse_card(raw):
    """Read names from the public data fields, discarding all descriptive prose."""
    out = {}
    for field, value in re.findall(r"^\|([^|=\n]+?)\s*=([^\n]*)", raw, re.MULTILINE):
        label = field.strip()
        word = value.strip()
        if not re.fullmatch(r"(?:技能名|天赋\d+|分支|职业)", label):
            continue
        if not library.TERMS.fullmatch(word):
            continue
        tag = "天赋" if label.startswith("天赋") else label
        bucket = out.setdefault(tag, [])
        if word not in bucket:
            bucket.append(word)
    special = re.findall(r"\{\{术语\|[^|{}\n]+\|([^|{}\n]+)\}\}", raw)
    words = list(dict.fromkeys(s for s in special if library.TERMS.fullmatch(s)))
    if words:
        out["术语"] = words
    return out


def _card(name):
    record = _public({"action": "parse", "page": name, "prop": "wikitext|revid"})[
        "parse"
    ]
    if record["title"] != name:
        return {}
    names = parse_card(record["wikitext"])
    return {"title": name, "revision": record["revid"], "names": names} if names else {}


def collect(scene, candidates, subjects, *, online, domains, cache=None):
    if (
        not candidates
        or library.scope(scene)[0] != "arknights"
        or domains
        and not webcheck.belongs("prts.wiki", domains)
    ):
        return {}
    cache = cache or library.DEFAULT
    catalog = set(candidates)
    # A model may propose a term, but only an already indexed public title can
    # become a request. Do not send the user's free-form instructions or title.
    title = scene.get("search_title") or ""
    explicit = list(
        dict.fromkeys(
            s for s in subjects if s in catalog and library.TERMS.fullmatch(s)
        )
    )
    relevant = explicit or [
        s
        for s in sorted(catalog, key=lambda k: (-len(k), k))
        if len(s) >= 2 and s in title and library.TERMS.fullmatch(s)
    ]
    cards = []
    for s in relevant[:3]:
        item = _cached(
            [library.PRTS, "entity-1", s], cache, online, lambda s=s: _card(s)
        )
        if item.get("title") == s:
            cards.append(item)
    pairs = _cached([library.PRTS, "redirects-1"], cache, online, _aliases)
    aliases = {k: v for k, v in pairs.items() if v in catalog}
    if not cards and not aliases:
        return {}
    return {"source": library.PRTS, "cards": cards, "aliases": aliases}


def load(job):
    if not (
        getattr(job, "model_editor", False)
        and job.opts.game_library
        and getattr(job, "character_names", None)
    ):
        return {}
    path = job.work / "作品专名.json"
    if job.opts.caches and path.is_file():
        try:
            saved = json.loads(path.read_text("utf8"))
            data = saved["result"]
            if (
                saved["key"] == job.identity
                and isinstance(data, dict)
                and saved["sha"] == dialogue.signature(data)
            ):
                return data
        except (ValueError, TypeError, KeyError, OSError):
            pass
    data = collect(
        job.scene,
        job.character_names,
        job.prep.get("subjects", []),
        online=job.opts.web and not job.opts.cached_only,
        domains=job.domains,
    )
    if data:
        dialogue.save(
            path, {"key": job.identity, "result": data, "sha": dialogue.signature(data)}
        )
    return data


def bibliography(record):
    terms = {}
    for card in record.get("cards", []):
        terms[card["title"]] = card["names"]
    if aliases := record.get("aliases"):
        terms["别名或缩略语"] = aliases
    return terms


def card_terms(record):
    return list(
        dict.fromkeys(
            value
            for card in record.get("cards", [])
            for values in card["names"].values()
            for value in values
        )
    )


def usage(job, cues):
    """A literal spelling audit, not a truth score or a correction list."""
    references = getattr(job, "references", {})
    candidates = dict.fromkeys(
        [
            *job.opts.terms,
            *job.opts.strong,
            *job.prep.get("subjects", []),
            *job.web.get("terms", []),
            *job.probe.get("evidence", {}),
            *job.final.get("search", {}).get("evidence", {}),
            *card_terms(references),
        ]
    )
    forms = [text.replace("\n", "") for _, _, text in cues]

    def appears(term):
        if not term:
            return False
        if not term.isascii():
            return any(term in line for line in forms)
        pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])")
        return any(pattern.search(line) for line in forms)

    for alias in references.get("aliases", {}):
        if appears(alias):
            candidates[alias] = None
    used, other = [], []
    for t in candidates:
        if t:
            (used if appears(t) else other).append(t)
    return {"present": used, "unused": other} if candidates else {}
