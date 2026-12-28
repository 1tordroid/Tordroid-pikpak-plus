"""What belongs to a title the person has: a show's episode list, and the other films of a film's series."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.services.catalog import HIT_TTL, MISS_TTL, _year_of, lookup_all

logger = logging.getLogger(__name__)

IMDB_ID = re.compile(r"tt[0-9]{5,10}")
SERIES_META = "https://v3-cinemeta.strem.io/meta/series/{imdb}.json"
BIG_SERIES = 12
WIKIDATA = "https://query.wikidata.org/sparql"
# Film, feature film, animated film, animated feature, anime film, 3D film, TV film (not shorts, shows or plans)
FILM_TYPES = {"Q11424", "Q24869", "Q202866", "Q29168811", "Q20650540", "Q229390", "Q506240"}
_SPARQL = """SELECT DISTINCT ?item ?itemLabel ?type ?imdb ?series ?seriesLabel ?ord ?year WHERE {
  ?me wdt:P345 "%s" . %s
  ?item wdt:P345 ?imdb ; wdt:P31 ?type .
  OPTIONAL { ?item wdt:P577 ?date . BIND(YEAR(?date) AS ?year) }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul" . }
}"""
# Two queries, not a UNION: Wikidata times out on the combined one
_LINKS = (
    "?me wdt:P179 ?series . ?item p:P179 ?part . ?part ps:P179 ?series . OPTIONAL { ?part pq:P1545 ?ord }",
    "?me (wdt:P155|wdt:P156)+ ?item .",  # only when the film is in no series
)


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _https(url: Any) -> str | None:
    return url if isinstance(url, str) and url.startswith("https://") else None


def _meta_key(imdb: str) -> str:
    return f"cinemeta_series:{imdb}"


async def _series_meta(cache, imdb: str) -> dict[str, Any]:
    """The show's Cinemeta details with a trimmed episode list; {} when Cinemeta could not be reached."""
    cached = cache.get(_meta_key(imdb)) if cache else None
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            res = await client.get(SERIES_META.format(imdb=imdb))
        res.raise_for_status()
        meta = res.json().get("meta") or {}
        videos = {}
        for v in meta.get("videos") or []:
            season, episode = v.get("season"), v.get("episode") or v.get("number")
            if isinstance(season, int) and isinstance(episode, int):
                videos[season, episode] = {
                    "season": season,
                    "episode": episode,
                    "title": v.get("name") or v.get("title") or None,
                    "released": str(v.get("released") or "")[:10] or None,
                    "thumbnail": _https(v.get("thumbnail")),
                }
        result = {
            "title": meta.get("name"),
            "year": _year_of(meta),
            "poster": _https(meta.get("poster")),
            "description": meta.get("description") or None,
            "videos": list(videos.values()),
        }
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        logger.warning(f"Cinemeta series lookup failed for {imdb}: {e}")
        return {}
    airing = not videos or any((v["released"] or "") >= _today() for v in videos.values())
    if cache:
        cache.set(_meta_key(imdb), result, 3600 if airing else 24 * 3600)
    return result


def _watched(seen: dict[str, Any]) -> bool:
    return bool(seen.get("duration_ms")) and (seen.get("position_ms") or 0) >= 0.9 * seen["duration_ms"]


def _list_episodes(videos: list[dict[str, Any]], own: list[dict[str, Any]], progress: dict[str, dict]) -> list[dict]:
    """Every episode with its state, specials last and only those the person has."""
    files: dict[tuple, list[str]] = {}
    for e in own:
        if e["episode"] is not None:
            files.setdefault((e["season"], e["episode"]), []).append(e["id"])
    known = {(v["season"], v["episode"]): v for v in videos}
    for season, episode in files:  # a file Cinemeta does not list is still shown
        blank = {"season": season, "episode": episode, "title": None, "released": None, "thumbnail": None}
        known.setdefault((season, episode), blank)

    today = _today()
    last_out: dict[int, int] = {}  # newest released episode per season
    for (season, episode), v in known.items():
        if v["released"] and v["released"] < today:
            last_out[season] = max(last_out.get(season, 0), episode)

    out = []
    for key in sorted(known, key=lambda k: (k[0] == 0, k)):
        v, ids = known[key], files.get(key, [])
        # Cinemeta dates are often a day off, so an episode is out only from the day after
        is_out = v["released"] < today if v["released"] else key[1] < last_out.get(key[0], 0)
        if ids:
            state = "have"
        elif key[0] == 0:
            continue
        else:
            state = "missing" if is_out else "upcoming"
        file_id = next((i for i in ids if i in progress), ids[0] if ids else None)
        seen = progress.get(file_id) or {}
        position, duration = seen.get("position_ms"), seen.get("duration_ms")
        out.append({
            **v,
            "state": state,
            "file_id": file_id,
            "watched": _watched(seen),
            "position_ms": position,
            "duration_ms": duration,
        })
    return out


def _count(episodes: list[dict[str, Any]]) -> dict[str, int]:
    counts = {state: sum(e["state"] == state for e in episodes) for state in ("have", "missing", "upcoming")}
    return {**counts, "watched": sum(e["watched"] for e in episodes)}


async def series_parts(imdb: str, catalog: dict[str, Any], email: str, supabase_service, cache) -> dict | None:
    """The show's seasons with what the person has, or None when it is not among their files."""
    shows = [s for s in catalog["shows"] if s["imdb_id"] == imdb]
    if not shows:
        return None
    meta = await _series_meta(cache, imdb)
    progress = {r["file_id"]: r for r in supabase_service.list_progress(email, 1000)}
    episodes = _list_episodes(meta.get("videos") or [], [e for s in shows for e in s["episodes"]], progress)
    seasons: dict[int, list] = {}
    for e in episodes:
        seasons.setdefault(e.pop("season"), []).append(e)
    return {
        **{k: meta.get(k) or shows[0][k] for k in ("title", "year", "poster", "description")},
        "seasons": [{"season": s, "episodes": eps} for s, eps in seasons.items()],
        "summary": _count(episodes),
    }


def add_counts(catalog: dict[str, Any], cache, progress: list[dict[str, Any]] = ()) -> dict[str, Any]:
    """What is watched, and have/total on each show from details already cached, so GET /catalog never waits for them."""
    seen = {r["file_id"] for r in progress if _watched(r)}
    for title in (*catalog["movies"], *catalog["shows"]):
        ids = [[f["id"]] for f in title["episodes"]] if "episodes" in title else [[f["id"] for f in title["files"]]]
        # A film is watched when any copy is, a show when every episode here is
        title["watched"] = all(any(i in seen for i in group) for group in ids)
    for show in catalog["shows"]:
        meta = cache.get(_meta_key(show["imdb_id"])) if cache and show["imdb_id"] else None
        show["have"] = show["total"] = None
        if meta and meta["videos"]:
            counts = _count(_list_episodes(meta["videos"], show["episodes"], {}))
            show["have"], show["total"] = counts["have"], counts["have"] + counts["missing"]
    return catalog


def _pick_films(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The films of the smallest series with at least two, so "Iron Man" wins over "Marvel Cinematic Universe"."""
    groups: dict[str, dict] = {}
    for raw in rows:
        row = {k: v["value"] for k, v in raw.items()}
        title, imdb = row.get("itemLabel", ""), row["imdb"]
        is_film = row["type"].rsplit("/", 1)[-1] in FILM_TYPES
        # A label like "Q123" means Wikidata has no readable name
        if not is_film or not IMDB_ID.fullmatch(imdb) or re.fullmatch(r"(Q\d+)?", title):
            continue
        group = groups.setdefault(row.get("series", ""), {"series": row.get("seriesLabel"), "films": {}})
        film = group["films"].setdefault(imdb, {"title": title, "imdb_id": imdb, "year": None, "ord": None})
        if row.get("year"):
            film["year"] = min(film["year"] or 9999, int(row["year"]))
        if re.fullmatch(r"\d+(\.\d+)?", row.get("ord", "")):
            film["ord"] = float(row["ord"])
    big_enough = [g for g in groups.values() if len(g["films"]) > 1 or not g["series"]]
    if not big_enough:
        return {"series": None, "films": []}
    best = min(big_enough, key=lambda g: len(g["films"]))
    films = sorted(best["films"].values(), key=lambda f: (f["ord"] is None, f["ord"] or 0, f["year"] or 9999))
    return {"series": best["series"], "films": [{k: f[k] for k in ("title", "year", "imdb_id")} for f in films]}


def _stem(title: str) -> str:
    """"Iron Man 3" and "Iron Man: Armored" both start from "iron man"."""
    name = re.split(r"[:\u2013-] |:", title)[0].lower().strip()
    return re.sub(r"^the |\s+(\d+|[ivx]+)$", "", name).strip()


def narrow(found: dict[str, Any], imdb: str) -> dict[str, Any]:
    """A universe of dozens of films helps nobody: keep the same-named ones, else the nearest few."""
    films = found["films"]
    at = next((i for i, f in enumerate(films) if f["imdb_id"] == imdb), None)
    if len(films) <= BIG_SERIES or at is None:
        return found
    stem = _stem(films[at]["title"])
    same = [f for f in films if _stem(f["title"]) == stem]
    return {**found, "films": same if len(same) > 1 else films[max(0, at - 3):at + 4]}


async def _film_series(cache, imdb: str) -> dict[str, Any]:
    key = f"wikidata_films2:{imdb}"
    found = cache.get(key) if cache else None
    if found is not None:
        return found
    async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": "TordroidPlus/2"}) as client:
        for link in _LINKS:
            res = await client.get(WIKIDATA, params={"query": _SPARQL % (imdb, link), "format": "json"})
            res.raise_for_status()
            found = narrow(_pick_films(res.json()["results"]["bindings"]), imdb)
            if found["films"]:
                break
    if cache:
        cache.set(key, found, HIT_TTL if found["films"] else MISS_TTL)
    return found


async def next_films(imdb: str, catalog: dict[str, Any], cache) -> dict[str, Any]:
    """The other films of the same series in order, with the person's own file when they have it."""
    found = await _film_series(cache, imdb)
    films = [f for f in found["films"] if f["imdb_id"] != imdb]
    metas = await lookup_all(cache, {("movie", f["title"], f["year"]) for f in films})
    own = {m["imdb_id"]: m["files"][0]["id"] for m in catalog["movies"] if m["imdb_id"]}
    for f in films:
        meta = metas.get(("movie", f["title"], f["year"])) or {}
        f["poster"] = meta.get("poster") if meta.get("imdb_id") == f["imdb_id"] else None
        f["have"], f["file_id"] = f["imdb_id"] in own, own.get(f["imdb_id"])
    return {"series": found["series"], "films": films}
