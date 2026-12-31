"""Poster catalogue: the person's own video files grouped into movies and shows, with Cinemeta posters."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from difflib import SequenceMatcher
from time import monotonic
from typing import Any
from urllib.parse import quote

import httpx

from app.services.family_files import FOLDER_KIND

logger = logging.getLogger(__name__)

VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "m4v", "webm", "ts", "wmv", "flv", "divx"}
CINEMETA = "https://v3-cinemeta.strem.io/catalog/{kind}/top/search={q}.json"
DETAILS = "https://v3-cinemeta.strem.io/meta/{kind}/{imdb}.json"
WIKIDATA = "https://query.wikidata.org/sparql"
HIT_TTL = 30 * 24 * 3600
MISS_TTL = 24 * 3600
RETRY_TTL = 3600
WIKIDATA_SECONDS = 15  # for all titles of one load together
MAX_LOOKUPS = 40
MAX_DEPTH = 3

_YEAR = re.compile(r"\b(19[2-9]\d|20[0-3]\d)\b")
_EPISODE = [
    re.compile(r"\bS(\d{1,2}) ?E(\d{1,3})\b", re.I),
    re.compile(r"\b(\d{1,2})x(\d{2,3})\b", re.I),
    re.compile(r"\bSeason ?(\d{1,2})(?: ?Episode ?(\d{1,3}))?\b", re.I),
    re.compile(r"\bS(\d{1,2})\b()", re.I),
]
_JUNK = re.compile(
    r"\b(?:480p|576p|720p|1080[pi]|2160p|4k|uhd|x26[45]|h ?26[45]|hevc|avc|10bit|hdr|aac\d?|ddp?\d?|dts|ac3|atmos"
    r"|web-?dl|webrip|blu-?ray|brrip|bdrip|hdrip|dvdrip|hdtv|remux|proper|repack)\b",
    re.I,
)


def parse_media_name(name: str) -> dict[str, Any]:
    """'Show.Name.S01E02.1080p.WEB-DL-GRP.mkv' -> title, year, season, episode, type ('movie' or 'series')."""
    stem = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name or "")
    text = re.sub(r"\[[^\]]*\]", " ", stem)
    text = re.sub(r"[._]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    season = episode = None
    ep_pos = len(text)
    for rx in _EPISODE:
        m = rx.search(text)
        if m:
            season, episode, ep_pos = int(m.group(1)), int(m.group(2)) if m.group(2) else None, m.start()
            break
    junk = _JUNK.search(text)
    limit = min(ep_pos, junk.start() if junk else len(text))

    # The last year before the junk wins, so "Blade Runner 2049 2017" keeps 2049 in the title
    years = [m for m in _YEAR.finditer(text) if m.start() > 0]
    before = [m for m in years if m.start() < limit]
    year_m = before[-1] if before else (years[0] if years else None)
    cut = min(limit, year_m.start()) if year_m and year_m.start() < limit else limit

    title = text[:cut]
    if cut == len(text):
        title = re.sub(r"-[^\s-]+$", "", title)  # release group after the last '-'
    title = re.sub(r"[\s\-(\[{]+$", "", title).strip(" -")
    return {
        "title": title or None,
        "year": int(year_m.group(1)) if year_m else None,
        "season": season,
        "episode": episode,
        "type": "series" if season is not None else "movie",
    }


# What phones and chats call their videos
_CAMERA = re.compile(r"\b(?:VID|MOV|PXL|IMG|DSC|DJI|GOPR|GX|MVI|WA)[-_ ]?\d{3,}|\b(?:whatsapp|screen ?record\w*|screenrecorder)\b", re.I)
# What families call them, and full dates. Films do too, so a release's source or an episode number outweighs it
_FAMILY = re.compile(
    r"\b(?:birthday|anniversary|wedding|my (?:video|movie|family))\b|\b(?:19|20)\d\d[-_. ](?:0\d|1[0-2])[-_. ][0-3]\d\b", re.I)
_SOURCE = re.compile(r"\b(?:web-?dl|webrip|blu-?ray|brrip|bdrip|hdrip|dvdrip|hdtv|remux)\b", re.I)


def is_release_name(name: str) -> bool:
    """A name films and shows are passed around with. Any other may be private and is asked about nowhere."""
    text = re.sub(r"[._]", " ", name or "")
    if _CAMERA.search(name or "") or _CAMERA.search(text):
        return False
    # The last pattern, a bare "S23", is a phone as often as a season
    if _SOURCE.search(text) or any(rx.search(text) for rx in _EPISODE[:-1]):
        return True
    return bool(_JUNK.search(text) or _YEAR.search(text, 1)) and not _FAMILY.search(text)


def is_video(item: dict[str, Any]) -> bool:
    name = (item.get("name") or "").lower()
    return name.rsplit(".", 1)[-1] in VIDEO_EXTS or (item.get("mime_type") or "").startswith("video/")


async def walk_videos(pikpak_service, folder_id: str, depth: int = 0, folders: tuple = (), top: str = "") -> list[tuple]:
    """(file, folder names from the top down) for every video under folder_id, up to MAX_DEPTH sub-folders down.

    Each file carries the id of its outermost folder as "top" ("" when it is in none)."""
    out, token = [], None
    while True:
        page = await pikpak_service.list_files(size=200, parent_id=folder_id, next_page_token=token)
        for f in page.get("files", []):
            if f.get("kind") == FOLDER_KIND:
                if depth < MAX_DEPTH:
                    out += await walk_videos(pikpak_service, f["id"], depth + 1, (*folders, f.get("name") or ""), top or f["id"])
            elif is_video(f):
                out.append(({**f, "top": top}, folders))
        token = page.get("next_page_token")
        if not token:
            return out


def _year_of(meta: dict[str, Any]) -> int | None:
    m = re.search(r"\d{4}", str(meta.get("year") or meta.get("releaseInfo") or ""))
    return int(m.group(0)) if m else None


def _plain(title: str) -> str:
    """Letters and digits only, so "K.G.F: Chapter 2" equals "KGF Chapter 2"."""
    text = unicodedata.normalize("NFKD", title.replace("&", " and ")).casefold()
    return "".join(c for c in text if c.isalnum())


def best_match(metas: list[dict[str, Any]], kind: str, title: str, year: int | None) -> dict[str, Any] | None:
    """The result that really is this title, or None: no poster beats a wrong one."""
    want = _plain(title)
    ranked = []
    for pos, meta in enumerate(metas):
        name, got = _plain(str(meta.get("name") or "")), _year_of(meta)
        if not want or not name:
            continue
        gap = abs(got - year) if year and got else None
        # A show's files may carry the episode's year, so only films are held to theirs
        if kind == "movie" and gap is not None and gap > 1:
            continue
        longer_name = gap == 0 and min(len(want), len(name)) >= 4 and (name.startswith(want) or want.startswith(name))
        likeness = 1.0 if name == want else SequenceMatcher(None, want, name).ratio()
        same_number = re.findall(r"\d+", want) == re.findall(r"\d+", name)  # "Toy Story 2" is not "Toy Story 3"
        if (likeness >= 0.85 and same_number) or longer_name:
            ranked.append((name != want, gap if gap is not None else 1, -likeness, pos, meta))
    return min(ranked, key=lambda r: r[:4])[4] if ranked else None


class _OtherNames:
    """Wikidata within one load: two questions at a time, and none after a failure or when the time is up."""

    def __init__(self):
        self.slots, self.until = asyncio.Semaphore(2), monotonic() + WIKIDATA_SECONDS


async def _fetch(client: httpx.AsyncClient, wikidata: _OtherNames, kind: str, title: str, year: int | None) -> dict[str, Any] | None:
    """Best Cinemeta match ({} when none, {"again": True} when Wikidata did not answer); None when Cinemeta could not be reached."""
    try:
        res = await client.get(CINEMETA.format(kind=kind, q=quote(title, safe="")))
        res.raise_for_status()
        metas = [m for m in (res.json().get("metas") or []) if isinstance(m, dict)]
    except (httpx.HTTPError, ValueError) as e:
        logger.warning(f"Cinemeta lookup failed for {kind} {title!r}: {e}")
        return None
    best = best_match(metas, kind, title, year)
    if best is None:
        try:
            best = await _by_other_name(client, wikidata, metas, kind, title, year)
        except LookupError:
            return {"again": True}
    if best is None:
        return {}
    imdb = best.get("imdb_id") or best.get("id")
    details = await _details(client, kind, imdb)
    return {
        "name": best.get("name"),
        "year": _year_of(best),
        "poster": best.get("poster") or None,
        "imdb_id": imdb if isinstance(imdb, str) else None,
        "description": best.get("description") or details.get("description") or None,
        "genres": details.get("genres"),
        "rating": details.get("rating"),
    }


async def _by_other_name(client, wikidata: _OtherNames, metas, kind: str, title: str, year: int | None) -> dict[str, Any] | None:
    """The first result when Wikidata knows it under this title too: "La casa de papel" is Money Heist.

    LookupError when Wikidata did not answer."""
    first = metas[0] if metas else {}
    imdb, got = str(first.get("imdb_id") or first.get("id") or ""), _year_of(first)
    if not re.fullmatch(r"tt\d{1,10}", imdb) or (kind == "movie" and year and got and abs(year - got) > 1):
        return None
    query = f'SELECT ?n WHERE {{ ?f wdt:P345 "{imdb}". {{ ?f rdfs:label ?n }} UNION {{ ?f skos:altLabel ?n }} UNION {{ ?f wdt:P1476 ?n }} }}'
    async with wikidata.slots:
        if monotonic() >= wikidata.until:
            raise LookupError(imdb)
        try:
            res = await client.get(WIKIDATA, params={"query": query, "format": "json"}, headers={"User-Agent": "TordroidPlus/2"}, timeout=4.0)
            res.raise_for_status()
            names = {_plain(row["n"]["value"]) for row in res.json()["results"]["bindings"]}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"Other names of {imdb} not found: {e!r}")
            wikidata.until = 0
            raise LookupError(imdb) from e
    return first if _plain(title) in names else None


async def _details(client: httpx.AsyncClient, kind: str, imdb: Any) -> dict[str, Any]:
    """Genres, rating and text, which the search does not give; {} when they could not be had."""
    try:
        res = await client.get(DETAILS.format(kind=kind, imdb=quote(str(imdb), safe="")))
        res.raise_for_status()
        meta = res.json().get("meta") or {}
        rating = re.fullmatch(r"\d{1,2}(\.\d)?", str(meta.get("imdbRating") or ""))
        return {
            "description": meta.get("description"),
            "genres": [str(g) for g in meta.get("genres") or meta.get("genre") or []][:6],
            "rating": float(rating.group(0)) if rating else None,
        }
    except (httpx.HTTPError, ValueError, AttributeError, TypeError) as e:
        logger.warning(f"Cinemeta details failed for {imdb}: {e}")
        return {}


async def lookup_all(cache_manager, keys: set[tuple]) -> dict[tuple, dict[str, Any]]:
    """Cinemeta meta per (kind, title, year): Redis first, then at most MAX_LOOKUPS calls."""
    found, todo = {}, []
    for key in sorted(keys, key=str):
        kind, title, year = key
        cached = cache_manager.get(f"cinemeta3:{kind}:{title.lower()}:{year or ''}") if cache_manager else None
        if cached is not None:
            found[key] = cached
        else:
            todo.append(key)
    todo = todo[:MAX_LOOKUPS]  # the rest are filled on a later load
    if not todo:
        return found
    sem, wikidata = asyncio.Semaphore(8), _OtherNames()

    async def one(client, key):
        async with sem:
            return key, await _fetch(client, wikidata, *key)

    async with httpx.AsyncClient(timeout=5.0) as client:
        results = await asyncio.gather(*(one(client, k) for k in todo))
    for (kind, title, year), meta in results:
        if meta is None:
            continue  # Cinemeta down: do not cache, try again next time
        if cache_manager:
            # Without its details a title is asked for again tomorrow
            complete = meta.get("genres") is not None
            miss = RETRY_TTL if meta.get("again") else MISS_TTL
            cache_manager.set(f"cinemeta3:{kind}:{title.lower()}:{year or ''}", meta, HIT_TTL if complete else miss)
        found[(kind, title, year)] = meta
    return found


def _file(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(f.get("id") or ""),
        "name": str(f.get("name") or ""),
        "size": int(f.get("size") or 0),
        "added": f.get("created_time") or None,
        "folder": f.get("top") or "",
    }


async def build_catalog(files: list[tuple], cache_manager) -> tuple[dict[str, list], bool]:
    """The catalogue, and whether every title was looked up (False: some wait for a later load)."""
    movies, shows, other = {}, {}, []
    for f, folders in files:
        name = f.get("name") or ""
        p = parse_media_name(name)
        release = bool(p["title"]) and (is_release_name(name) or any(
            # "Inception.mkv" in "Inception (2010) BluRay": a folder speaks only for a file of its own title
            is_release_name(d) and _plain(parse_media_name(d)["title"] or "") == _plain(p["title"]) for d in folders
        ) and not _CAMERA.search(name))
        # "S01E02.mkv" in "Show Name (2019)/Season 1": the nearest named folder names the show
        for folder in reversed(folders):
            if p["title"]:
                break
            fp = parse_media_name(folder)
            p.update(title=fp["title"], year=p["year"] or fp["year"])
            release = is_release_name(folder) or (p["season"] is not None and is_release_name(f"{folder} {name}"))
        if not p["title"] or not release:
            other.append(_file(f))
        elif p["type"] == "series":
            show = shows.setdefault(p["title"].lower(), {"title": p["title"], "year": p["year"], "episodes": []})
            show["year"] = show["year"] or p["year"]
            show["episodes"].append({"season": p["season"], "episode": p["episode"], **_file(f)})
        else:
            movie = movies.setdefault((p["title"].lower(), p["year"]), {"title": p["title"], "year": p["year"], "files": []})
            movie["files"].append(_file(f))

    keys = {("movie", m["title"], m["year"]) for m in movies.values()}
    keys |= {("series", s["title"], s["year"]) for s in shows.values()}
    metas = await lookup_all(cache_manager, keys)

    def finish(entry, kind):
        meta = metas.get((kind, entry["title"], entry["year"])) or {}
        entry.update(
            title=meta.get("name") or entry["title"],
            year=entry["year"] or meta.get("year"),
            poster=meta.get("poster"),
            imdb_id=meta.get("imdb_id"),
            description=meta.get("description"),
            genres=meta.get("genres") or [],
            rating=meta.get("rating"),
        )
        return entry

    for s in shows.values():
        s["episodes"].sort(key=lambda e: (e["season"] or 0, e["episode"] or 0, e["name"]))
    return ({
        "movies": sorted((finish(m, "movie") for m in movies.values()), key=lambda e: e["title"].lower()),
        "shows": sorted((finish(s, "series") for s in shows.values()), key=lambda e: e["title"].lower()),
        "other": sorted(other, key=lambda f: f["name"].lower()),
    }, len(metas) == len(keys))
