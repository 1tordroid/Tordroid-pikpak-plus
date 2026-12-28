"""Episode list of a show and the other films of a film's series."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tests.test_my_files import _headers, _install

SHOW, FILM = "tt6473300", "tt1160419"
WD = "http://www.wikidata.org/entity/"


def _day(offset):
    return (datetime.now(UTC) + timedelta(days=offset)).strftime("%Y-%m-%dT00:00:00.000Z")


def _video(season, number, released, **extra):
    return {"season": season, "number": number, "name": f"S{season}E{number}", "released": released,
            "thumbnail": f"https://img/{season}/{number}.jpg", **extra}


ENDED = [
    _video(0, 1, "2018-01-01T00:00:00.000Z"), _video(0, 2, "2018-01-01T00:00:00.000Z"),
    _video(1, 1, "2018-11-15T00:00:00.000Z", episode=1), _video(1, 2, "2018-11-16T00:00:00.000Z", thumbnail="http://x"),
    _video(1, 3, "2018-11-17T00:00:00.000Z"),
]


@pytest.fixture
def home(test_client, mock_pikpak, memory_supabase, mock_api, monkeypatch):
    """The signed-in person with a drive, Cinemeta and Wikidata that the test fills."""

    class Home:
        videos, series_calls, wikidata_calls, rows = ENDED, 0, [], []
        cinemeta_down = wikidata_down = False

    h = Home()
    h.wikidata_calls = []
    h.drive = _install(mock_pikpak, monkeypatch)
    h.user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=h.user)
    h.root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    h.add = lambda name: h.drive._add(name, "drive#file", h.root)
    h.get = lambda path: test_client.get(path, headers=h.user)

    def cinemeta(request):
        url = str(request.url)
        if "/meta/series/" in url:
            h.series_calls += 1
            if h.cinemeta_down:
                raise httpx.ConnectTimeout("down")
            return httpx.Response(200, json={"meta": {
                "name": "Mirzapur", "releaseInfo": "2018–", "poster": "https://img/m.jpg", "description": "Crime.",
                "videos": h.videos}})
        hits = {"Mirzapur": ("Mirzapur", SHOW, "2018"), "Two": ("Dune: Part Two", "tt15239678", "2024"),
                "Dune": ("Dune", FILM, "2021")}
        for word, (name, imdb, year) in hits.items():
            if word in url:
                return httpx.Response(200, json={"metas": [
                    {"id": imdb, "name": name, "releaseInfo": year, "poster": f"https://img/{imdb}.jpg"}]})
        return httpx.Response(200, json={"metas": []})

    def wikidata(request):
        h.wikidata_calls.append(request)
        if h.wikidata_down:
            raise httpx.ReadTimeout("slow")
        rows = h.rows if "P179" in request.url.params["query"] else []
        return httpx.Response(200, json={"results": {"bindings": rows}})

    mock_api.get(url__startswith="https://v3-cinemeta.strem.io/").mock(side_effect=cinemeta)
    mock_api.get(url__startswith="https://query.wikidata.org/").mock(side_effect=wikidata)
    return h


def _states(data):
    return {(s["season"], e["episode"]): e["state"] for s in data["seasons"] for e in s["episodes"]}


def test_series_states_watched_and_counts(home, memory_supabase, memory_cache, monkeypatch):
    e1, e2 = home.add("Mirzapur.S01E01.mkv"), home.add("Mirzapur.S01E02.mkv")
    memory_supabase.save_progress("user@example.com", e1, 90, 100, "")
    memory_supabase.save_progress("user@example.com", e2, 89, 100, "")
    memory_supabase.save_progress("admin@example.com", e2, 100, 100, "")
    queries, real = [], memory_supabase.list_progress
    monkeypatch.setattr(memory_supabase, "list_progress", lambda *a: queries.append(a) or real(*a))

    show = home.get("/catalog").get_json()["shows"][0]
    assert show["have"] is None and show["total"] is None
    home.series_calls = 0  # the one so far was for genres and rating
    queries.clear()

    data = home.get(f"/catalog/series/{SHOW}").get_json()
    assert (data["title"], data["year"], data["poster"], data["description"]) == ("Mirzapur", 2018, "https://img/m.jpg", "Crime.")
    assert _states(data) == {(1, 1): "have", (1, 2): "have", (1, 3): "missing"}  # no specials: none owned
    assert data["summary"] == {"have": 2, "missing": 1, "upcoming": 0, "watched": 1}
    assert data["seasons"][0]["episodes"][0] == {
        "episode": 1, "title": "S1E1", "released": "2018-11-15", "thumbnail": "https://img/1/1.jpg", "state": "have",
        "file_id": e1, "watched": True, "position_ms": 90, "duration_ms": 100}
    second, third = data["seasons"][0]["episodes"][1:]
    assert second["watched"] is False and second["thumbnail"] is None
    assert (third["file_id"], third["watched"], third["position_ms"], third["duration_ms"]) == (None, False, None, None)
    assert len(queries) == 1

    home.get(f"/catalog/series/{SHOW}")
    assert home.series_calls == 1 and memory_cache.get_ttl(f"cinemeta_series:{SHOW}") == 24 * 3600
    show = home.get("/catalog").get_json()["shows"][0]
    assert (show["have"], show["total"]) == (2, 3)


def test_release_dates_one_day_slack_and_no_date(home, memory_cache):
    home.add("Mirzapur.S01E01.mkv")
    home.videos = [
        _video(1, 1, _day(-9)), _video(1, 2, None), _video(1, 3, _day(-1)), _video(1, 4, _day(0)), _video(1, 5, None),
        _video(1, 6, _day(7)), _video(2, 1, None),
    ]
    data = home.get(f"/catalog/series/{SHOW}").get_json()
    assert _states(data) == {
        (1, 1): "have",
        (1, 2): "missing",  # no date, but a later episode of the season is out
        (1, 3): "missing",
        (1, 4): "upcoming",  # dated today: only missing from tomorrow
        (1, 5): "upcoming", (1, 6): "upcoming", (2, 1): "upcoming",
    }
    assert data["summary"] == {"have": 1, "missing": 2, "upcoming": 4, "watched": 0}
    assert memory_cache.get_ttl(f"cinemeta_series:{SHOW}") == 3600  # still airing


def test_only_owned_specials_last_and_unlisted_files_kept(home):
    special, extra = home.add("Mirzapur.S00E02.mkv"), home.add("Mirzapur.S01E09.mkv")
    data = home.get(f"/catalog/series/{SHOW}").get_json()
    assert [s["season"] for s in data["seasons"]] == [1, 0]
    assert [(e["episode"], e["file_id"]) for e in data["seasons"][1]["episodes"]] == [(2, special)]
    assert (data["seasons"][0]["episodes"][-1]["episode"], data["seasons"][0]["episodes"][-1]["file_id"]) == (9, extra)
    assert data["summary"]["have"] == 2 and data["summary"]["missing"] == 3


def test_series_with_cinemeta_down_shows_own_files(home, memory_cache):
    home.add("Mirzapur.S01E01.mkv")
    home.cinemeta_down = True
    res = home.get(f"/catalog/series/{SHOW}")
    assert res.status_code == 200 and _states(res.get_json()) == {(1, 1): "have"}
    assert res.get_json()["title"] == "Mirzapur" and memory_cache.get(f"cinemeta_series:{SHOW}") is None


def test_not_my_show_bad_ids_and_sign_in(home, test_client, flask_app, memory_supabase):
    admin = _headers(test_client, "admin@example.com", "adminPassword123")
    test_client.get("/my-files", headers=admin)
    admin_root = memory_supabase.get_user_by_email("admin@example.com")["pikpak_folder_id"]
    home.drive._add("Mirzapur.S01E01.mkv", "drive#file", admin_root)
    assert home.get(f"/catalog/series/{SHOW}").status_code == 404 and home.series_calls == 0
    assert test_client.get(f"/catalog/series/{SHOW}", headers=admin).status_code == 200
    for bad in ("tt12", "tt12345678901", "nm0000123", 'tt1160419"', "tt1160419%0A"):
        assert home.get(f"/catalog/series/{bad}").status_code == 400
        assert home.get(f"/catalog/movie/{bad}/next").status_code == 400
    stranger = flask_app.test_client()  # without the sign-in cookie
    assert stranger.get(f"/catalog/series/{SHOW}").status_code == 401
    assert stranger.get(f"/catalog/movie/{FILM}/next").status_code == 401
    assert home.wikidata_calls == []


def _row(title, imdb, series="Q1", label="Dune", ordinal=None, year=None, kind="Q11424"):
    row = {"item": WD + "Q9", "itemLabel": title, "imdb": imdb, "type": WD + kind, "series": WD + series,
           "seriesLabel": label, "ord": ordinal, "year": year}
    return {k: {"value": v} for k, v in row.items() if v is not None}


def test_next_films_in_order_with_own_file(home, memory_cache):
    mine = home.add("Dune.Part.Two.2024.mkv")
    home.rows = [
        _row("Dune: Part Three", "tt31378509", ordinal="3", year="2026"),
        _row("Dune: Part Two", "tt15239678", ordinal="2", year="2025"),
        _row("Dune: Part Two", "tt15239678", ordinal="2", year="2024"),
        _row("Dune", FILM, ordinal="1", year="2021"),
        _row("Dune: The Show", "tt10466872", kind="Q5398426"),
        _row("Q12345", "tt7777777"),
        *[_row(f"Other {n}", f"tt99999{n}", series="Q2", label="All films") for n in range(10, 16)],
    ]
    data = home.get(f"/catalog/movie/{FILM}/next").get_json()
    assert data == {"series": "Dune", "films": [
        {"title": "Dune: Part Two", "year": 2024, "imdb_id": "tt15239678", "poster": "https://img/tt15239678.jpg",
         "have": True, "file_id": mine},
        {"title": "Dune: Part Three", "year": 2026, "imdb_id": "tt31378509", "poster": None,
         "have": False, "file_id": None},
    ]}
    home.get(f"/catalog/movie/{FILM}/next")
    assert len(home.wikidata_calls) == 1 and home.wikidata_calls[0].headers["user-agent"] == "TordroidPlus/2"
    assert memory_cache.get_ttl(f"wikidata_films2:{FILM}") == 30 * 24 * 3600


def test_next_films_empty_or_down(home, memory_cache):
    home.wikidata_down = True
    res = home.get(f"/catalog/movie/{FILM}/next")
    assert res.status_code == 200 and res.get_json() == {"series": None, "films": []}
    assert memory_cache.get(f"wikidata_films2:{FILM}") is None
    home.wikidata_down = False
    assert home.get(f"/catalog/movie/{FILM}/next").get_json() == {"series": None, "films": []}
    assert memory_cache.get_ttl(f"wikidata_films2:{FILM}") == 24 * 3600
    assert len(home.wikidata_calls) == 3  # failed once, then series and follows/followed by


def test_huge_series_is_narrowed():
    from app.services.catalog_parts import narrow

    names = ["Iron Man", "The Incredible Hulk", "Iron Man 2", "Thor", "Captain America: The First Avenger", "The Avengers", "Iron Man 3",
             "Thor: The Dark World", "Guardians", "Avengers: Age of Ultron", "Ant-Man", "Doctor Strange", "Black Widow", "Eternals"]
    found = {"series": "Universe", "films": [{"title": n, "year": 2008, "imdb_id": f"tt{i:07d}"} for i, n in enumerate(names)]}

    def titles(i):
        return [f["title"] for f in narrow(found, f"tt{i:07d}")["films"]]

    assert titles(0) == titles(6) == ["Iron Man", "Iron Man 2", "Iron Man 3"]
    assert titles(3) == ["Thor", "Thor: The Dark World"]
    assert titles(5) == ["The Avengers", "Avengers: Age of Ultron"]
    assert titles(11) == ["Guardians", "Avengers: Age of Ultron", "Ant-Man", "Doctor Strange", "Black Widow", "Eternals"]
    small = {"series": "Toy Story", "films": found["films"][:4]}
    assert narrow(small, "tt0000000") == small
    assert narrow(found, "tt9999999") == found
