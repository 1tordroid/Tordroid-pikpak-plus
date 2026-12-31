"""Poster catalogue: file-name parser, grouping and the GET /catalog route."""

from __future__ import annotations

import httpx
import pytest

from app.services.catalog import parse_media_name
from tests.test_my_files import _headers, _install

PARSE_CASES = [
    ("The.Matrix.1999.1080p.BluRay.x264-GROUP.mkv", "The Matrix", 1999, None, None),
    ("Inception (2010) [1080p] [YTS.MX].mp4", "Inception", 2010, None, None),
    ("Blade.Runner.2049.2017.2160p.UHD.BluRay.x265-TERMiNAL.mkv", "Blade Runner 2049", 2017, None, None),
    ("2001.A.Space.Odyssey.1968.720p.BRRip.mkv", "2001 A Space Odyssey", 1968, None, None),
    ("Breaking.Bad.S01E02.720p.HDTV.x264-CTU.mkv", "Breaking Bad", None, 1, 2),
    ("the_office_us_s03e10_hdtv.avi", "the office us", None, 3, 10),
    ("Friends.1x05.The.One.With.mp4", "Friends", None, 1, 5),
    ("Stranger Things - Season 2 Episode 3.mkv", "Stranger Things", None, 2, 3),
    ("Dark.S02.1080p.WEB-DL.mkv", "Dark", None, 2, None),
    ("[SubsPlease] Frieren - S01E12 (1080p) [ABCD1234].mkv", "Frieren", None, 1, 12),
    ("Dune.Part.Two.2024.1080p.WEB-DL.DDP5.1.Atmos.H.264-FLUX.mkv", "Dune Part Two", 2024, None, None),
    ("Oppenheimer.2023.IMAX.2160p.WEBRip.HEVC.AAC5.1.mkv", "Oppenheimer", 2023, None, None),
    ("Parasite 2019 HDRip AAC.mp4", "Parasite", 2019, None, None),
    ("The.Last.of.Us.2023.S01E01.1080p.WEB.H264.mkv", "The Last of Us", 2023, 1, 1),
    ("Severance.S02E05.2160p.ATVP.WEB-DL.DDP5.1.HDR.H.265-NTb.mkv", "Severance", None, 2, 5),
    ("Home.Movie-RELEASE.mp4", "Home Movie", None, None, None),
    ("Spirited Away.mkv", "Spirited Away", None, None, None),
    ("S01E03.mkv", None, None, 1, 3),
]


@pytest.mark.parametrize("name,title,year,season,episode", PARSE_CASES)
def test_parse_media_name(name, title, year, season, episode):
    p = parse_media_name(name)
    assert (p["title"], p["year"], p["season"], p["episode"]) == (title, year, season, episode)
    assert p["type"] == ("series" if season is not None else "movie")


def _cinemeta(mock_api, calls):
    def respond(request):
        calls.append(str(request.url))
        url = str(request.url)
        if "/meta/movie/tt0133093" in url:
            return httpx.Response(200, json={"meta": {"genres": ["Action", "Sci-Fi"], "imdbRating": "8.7"}})
        if "/meta/series/" in url:
            return httpx.Response(503)
        if "/movie/" in url and "Matrix" in url:
            return httpx.Response(200, json={"metas": [
                {"id": "tt0000001", "name": "The Matrix Remake", "year": "2030", "poster": "p0"},
                {"id": "tt0133093", "name": "The Matrix", "year": "1999", "poster": "https://img/matrix.jpg",
                 "description": "Neo."},
            ]})
        if "/series/" in url and "Breaking" in url:
            return httpx.Response(200, json={"metas": [
                {"id": "tt0903747", "name": "Breaking Bad", "releaseInfo": "2008-2013", "poster": "https://img/bb.jpg"},
            ]})
        return httpx.Response(200, json={"metas": []})

    mock_api.get(url__startswith="https://v3-cinemeta.strem.io/").mock(side_effect=respond)


def test_catalog_groups_posters_and_caches(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=user)
    root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]

    drive._add("The.Matrix.1999.1080p.BluRay.x264-GRP.mkv", "drive#file", root)
    show = drive._add("Breaking Bad", "drive#folder", root)
    s1 = drive._add("Season 1", "drive#folder", show)
    drive._add("Breaking.Bad.S01E02.720p.mkv", "drive#file", s1)
    drive._add("S01E01.mkv", "drive#file", s1)  # title comes from the folder
    drive._add("notes.txt", "drive#file", root)
    drive._add("1080p.mkv", "drive#file", root)
    drive._add("clip.bin", "drive#file", root)
    drive.items[[k for k, v in drive.items.items() if v["name"] == "clip.bin"][0]]["mime_type"] = "video/mp4"
    deep = root
    for i in range(5):
        deep = drive._add(f"d{i}", "drive#folder", deep)
    drive._add("Too.Deep.2001.mkv", "drive#file", deep)

    calls = []
    _cinemeta(mock_api, calls)
    res = test_client.get("/catalog", headers=user)
    assert res.status_code == 200
    data = res.get_json()

    assert [m["title"] for m in data["movies"]] == ["The Matrix"]
    matrix = data["movies"][0]
    assert matrix["year"] == 1999 and matrix["imdb_id"] == "tt0133093"
    assert matrix["poster"] == "https://img/matrix.jpg" and matrix["description"] == "Neo."
    assert matrix["files"][0]["folder"] == "" and {e["folder"] for e in data["shows"][0]["episodes"]} == {show}
    assert not any("clip" in c for c in calls)  # a name that may be private is asked about nowhere
    assert matrix["files"][0]["size"] == 0 and isinstance(matrix["files"][0]["id"], str)

    assert len(data["shows"]) == 1
    bb = data["shows"][0]
    assert bb["title"] == "Breaking Bad" and bb["year"] == 2008 and bb["poster"] == "https://img/bb.jpg"
    assert [(e["season"], e["episode"]) for e in bb["episodes"]] == [(1, 1), (1, 2)]
    assert bb["description"] is None
    assert matrix["genres"] == ["Action", "Sci-Fi"] and matrix["rating"] == 8.7 and matrix["watched"] is False
    assert bb["genres"] == [] and bb["rating"] is None  # no details: the title and poster still show

    assert [o["name"] for o in data["other"]] == ["1080p.mkv", "clip.bin"]
    assert "Too Deep" not in str(data)
    first = len(calls)

    # Hits and misses are cached: a second load makes no calls
    test_client.get("/catalog", headers=user)
    assert len(calls) == first
    assert memory_cache.get("cinemeta3:movie:the matrix:1999")["imdb_id"] == "tt0133093"
    assert memory_cache.get_ttl("cinemeta3:series:breaking bad:") <= 24 * 3600  # asked again tomorrow

    # Watched shows at once although the catalogue itself is kept; ?fresh=1 looks through the folder again
    memory_supabase.save_progress("user@example.com", matrix["files"][0]["id"], 95, 100, "")
    drive._add("Late.Arrival.2016.mkv", "drive#file", root)
    again = test_client.get("/catalog", headers=user).get_json()["movies"]
    assert [m["watched"] for m in again] == [True]
    assert "Late Arrival" in str(test_client.get("/catalog?fresh=1", headers=user).get_json())
    assert memory_cache.get("cinemeta3:movie:late arrival:2016") == {}
    assert memory_cache.get_ttl("cinemeta3:movie:late arrival:2016") == 24 * 3600


def test_catalog_survives_cinemeta_down(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=user)
    root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    drive._add("Inception (2010) 1080p.mp4", "drive#file", root)
    mock_api.get(url__startswith="https://v3-cinemeta.strem.io/").mock(side_effect=httpx.ConnectTimeout("down"))

    data = test_client.get("/catalog", headers=user).get_json()
    assert data["movies"][0]["title"] == "Inception" and data["movies"][0]["poster"] is None
    assert memory_cache.get("cinemeta3:movie:inception:2010") is None  # not cached, retried next load


def test_catalog_caps_lookups(test_client, mock_pikpak, memory_supabase, mock_api, monkeypatch):
    from app.services import catalog

    monkeypatch.setattr(catalog, "MAX_LOOKUPS", 2)
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=user)
    root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    for n in ("Alpha", "Bravo", "Charlie"):
        drive._add(f"{n}.2020.mkv", "drive#file", root)
    calls = []
    _cinemeta(mock_api, calls)
    assert len(test_client.get("/catalog", headers=user).get_json()["movies"]) == 3
    assert len(calls) == 2
    test_client.get("/catalog", headers=user)
    assert len(calls) == 3


def test_catalog_requires_sign_in(test_client):
    assert test_client.get("/catalog").status_code == 401


@pytest.mark.parametrize("kind, title, year, names, expected", [
    # Real Cinemeta answers, 20 Dec 2026
    ("movie", "Big Buck Bunny", 2008, [("Big Buck Massacre", "2026"), ("The Big Bunny", None)], None),
    ("movie", "Big Buck Bunny", None, [("Big Buck Massacre", "2026"), ("The Big Bunny", None)], None),
    ("movie", "KGF Chapter 2", 2022, [("K.G.F: Chapter 2", "2022"), ("John Wick: Chapter 2", "2017")], "K.G.F: Chapter 2"),
    ("movie", "Avengers Endgame", None, [("Avengers: Endgame", "2019"), ("Rifftrax: Avengers: Endgame", "2020")], "Avengers: Endgame"),
    ("movie", "Dune", 1984, [("Dune", "2021"), ("Dune: Part Two", "2024")], None),
    ("movie", "Toy Story 2", None, [("Toy Story 3", "2010")], None),
    ("movie", "Birds of Prey", 2020, [("Birds of Prey and the Fantabulous Emancipation", "2020")], "Birds of Prey and the Fantabulous Emancipation"),
    ("series", "The Office", 2008, [("The Office", "2005-2013"), ("The Office", "2001-2003")], "The Office"),
])
def test_best_match(kind, title, year, names, expected):
    from app.services.catalog import best_match

    match = best_match([{"name": n, "releaseInfo": y} for n, y in names], kind, title, year)
    assert (match or {}).get("name") == expected


@pytest.mark.parametrize("name, expected", [
    ("Dangal.2016.1080p.mkv", True), ("Dangal (2016).mp4", True), ("Dark.S02E01.mkv", True), ("Movie 720p.mp4", True),
    ("My.Best.Friends.Wedding.1997.BluRay.mkv", True),
    ("VID_20240115_101500.mp4", False), ("WhatsApp Video 2024-01-15 at 10.15.mp4", False), ("Birthday 2024.mp4", False),
    ("Riya school play.mp4", False), ("Trip 2023-08-04.mov", False), ("PXL_20230804_1.mp4", False),
    ("Riya birthday 4k.mp4", False), ("Our wedding 1080p.mp4", False), ("VID_20240115_101500_4K.mp4", False), ("IMG_1234 1080p.mov", False),
    ("WhatsApp Video 2024-01-15 at 10.15 720p.mp4", False), ("Samsung S23 Riya beach.mp4", False), ("The.Show.2024.01.15.1080p.WEB-DL.mkv", True),
])
def test_private_names_are_no_films(name, expected):
    from app.services.catalog import is_release_name

    assert is_release_name(name) is expected


@pytest.mark.parametrize("known, year, poster", [("La Casa de Papel", 2017, "mh"), ("Something else", 2017, None)])
def test_local_name_finds_the_film(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch, known, year, poster):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=user)
    root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    drive._add("La.casa.de.papel.S01E01.1080p.mkv", "drive#file", root)
    mock_api.get(url__startswith="https://v3-cinemeta.strem.io/").mock(return_value=httpx.Response(
        200, json={"metas": [{"id": "tt6468322", "name": "Money Heist", "releaseInfo": "2017-2021", "poster": "mh"}]}))
    mock_api.get(url__startswith="https://query.wikidata.org/").mock(return_value=httpx.Response(
        200, json={"results": {"bindings": [{"n": {"value": known}}]}}))
    assert test_client.get("/catalog", headers=user).get_json()["shows"][0]["poster"] == poster


@pytest.mark.parametrize("folder, name, title", [
    ("Goa trip 2023", "Riya at the beach.mp4", None), ("Riya birthday", "1080p.mp4", None), ("Riya beach", "1080p.mp4", None), ("Riya birthday", "IMG_1234.mp4", None),
    ("Inception (2010) 1080p", "Inception.mp4", "Inception"), ("Dark (2017)", "S01E02.mkv", "Dark"),
])
def test_a_folder_does_not_speak_for_private_videos(folder, name, title):
    import asyncio
    from unittest.mock import patch

    from app.services import catalog

    asked = []

    async def nothing(_cache, keys):
        asked.extend(k[1] for k in keys)
        return {}

    with patch.object(catalog, "lookup_all", nothing):
        asyncio.run(catalog.build_catalog([({"id": "1", "name": name}, (folder,))], None))
    assert asked == ([title] if title else [])


def test_wikidata_down_is_asked_once_and_again_in_an_hour(memory_cache, mock_api):
    import asyncio

    from app.services import catalog

    mock_api.get(url__startswith="https://v3-cinemeta.strem.io/").mock(return_value=httpx.Response(
        200, json={"metas": [{"id": "tt6468322", "name": "Money Heist"}]}))
    wikidata = mock_api.get(url__startswith="https://query.wikidata.org/").mock(return_value=httpx.Response(429))
    keys = {("series", f"Unknown {n}", None) for n in "abcdefgh"}
    found = asyncio.run(catalog.lookup_all(memory_cache, keys))
    assert len(found) == 8 and not any(m.get("poster") for m in found.values())
    assert wikidata.call_count <= 2
    assert memory_cache.get_ttl("cinemeta3:series:unknown a:") <= 3600


def test_a_cache_time_of_nothing_forgets():
    from unittest.mock import MagicMock

    from app.utils.common import CacheManager

    cache = CacheManager(60, "")
    cache.redis_client = MagicMock()
    cache.set("k", None, ttl=0)
    cache.redis_client.delete.assert_called_once_with("k")
    cache.redis_client.setex.assert_not_called()
