"""Subtitles for a video from the free Stremio OpenSubtitles v3 add-on (no API key)."""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from app.services.catalog import lookup_all, parse_media_name

logger = logging.getLogger(__name__)

OPENSUBS = "https://opensubtitles-v3.strem.io/subtitles/{kind}/{vid}.json"
HIT_TTL = 24 * 3600
MISS_TTL = 6 * 3600
PER_LANG = 3
MAX_PARENTS = 2  # "Show/Season 1/S01E01.mkv" needs two levels

LANGS = {
    "eng": "English", "hin": "Hindi", "spa": "Spanish", "fre": "French", "fra": "French",
    "ger": "German", "deu": "German", "ara": "Arabic", "por": "Portuguese", "pob": "Portuguese (Brazil)",
    "ita": "Italian", "rus": "Russian", "tur": "Turkish", "ind": "Indonesian", "may": "Malay",
    "msa": "Malay", "ben": "Bengali", "tam": "Tamil", "tel": "Telugu", "urd": "Urdu",
    "chi": "Chinese", "zho": "Chinese", "jpn": "Japanese", "kor": "Korean",
}


async def media_info(pikpak, info: dict[str, Any], root_id: str) -> dict[str, Any]:
    """parse_media_name of the file, with the title taken from parent folders when the name has none."""
    p = parse_media_name(info.get("name") or "")
    current = info
    for _ in range(MAX_PARENTS):
        parent = current.get("parent_id")
        if p["title"] or not parent or parent == root_id:
            break
        current = await pikpak.get_file(parent, raw=True)
        fp = parse_media_name(current.get("name") or "")
        p.update(title=fp["title"], year=p["year"] or fp["year"])
    return p


async def _fetch(url: str) -> list[dict[str, Any]] | None:
    """Raw subtitle list; None when the add-on could not be reached."""
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            res = await client.get(url)
            res.raise_for_status()
            subs = res.json().get("subtitles") or []
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        logger.warning(f"Subtitle lookup failed for {url}: {e}")
        return None
    return [s for s in subs if isinstance(s, dict)]


def tidy(subs: list[dict[str, Any]]) -> list[dict[str, str]]:
    """https only, at most PER_LANG per language, English then Hindi then by label."""
    by_lang: dict[str, list[dict[str, str]]] = {}
    for s in subs:
        url, lang = s.get("url"), str(s.get("lang") or "").lower()
        if not isinstance(url, str) or not url.startswith("https://") or not lang:
            continue
        group = by_lang.setdefault(lang, [])
        if len(group) < PER_LANG:
            group.append({"lang": lang, "label": LANGS.get(lang, lang.upper()), "url": url})
    first = {"eng": 0, "hin": 1}
    order = sorted(by_lang, key=lambda c: (first.get(c, 2), LANGS.get(c, c.upper()).lower(), c))
    return [s for c in order for s in by_lang[c]]


async def find_subtitles(pikpak, cache_manager, info: dict[str, Any], root_id: str) -> dict[str, Any]:
    p = await media_info(pikpak, info, root_id)
    if not p["title"]:
        return {"imdb_id": None, "subtitles": []}
    key = (p["type"], p["title"], p["year"])
    imdb = ((await lookup_all(cache_manager, {key})).get(key) or {}).get("imdb_id")
    if not isinstance(imdb, str) or not re.fullmatch(r"tt\d{1,10}", imdb):
        return {"imdb_id": None, "subtitles": []}
    if p["type"] == "series":
        if p["episode"] is None:
            return {"imdb_id": imdb, "subtitles": []}
        vid = f"{imdb}:{p['season']}:{p['episode']}"
    else:
        vid = imdb
    cache_key = f"subtitles:{p['type']}:{vid}"
    subs = cache_manager.get(cache_key) if cache_manager else None
    if subs is None:
        subs = await _fetch(OPENSUBS.format(kind=p["type"], vid=vid))
        if subs is None:
            return {"imdb_id": imdb, "subtitles": []}  # add-on down: not cached, retried next time
        subs = tidy(subs)
        if cache_manager:
            cache_manager.set(cache_key, subs, ttl=HIT_TTL if subs else MISS_TTL)
    return {"imdb_id": imdb, "subtitles": subs}
