"""GET /subtitles/<file_id>: OpenSubtitles Stremio add-on, IMDb id via Cinemeta."""

from __future__ import annotations

import httpx

from tests.test_catalog import _cinemeta
from tests.test_my_files import _headers, _install

OPENSUBS = "https://opensubtitles-v3.strem.io/"


def _setup(test_client, mock_pikpak, memory_supabase, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    test_client.get("/my-files", headers=user)
    root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    return drive, user, root


def _opensubs(mock_api, calls, subs):
    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"subtitles": subs})

    mock_api.get(url__startswith=OPENSUBS).mock(side_effect=respond)


def test_movie_subtitles_sorted_capped_and_cached(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch):
    drive, user, root = _setup(test_client, mock_pikpak, memory_supabase, monkeypatch)
    fid = drive._add("The.Matrix.1999.1080p.BluRay.x264-GRP.mkv", "drive#file", root)
    _cinemeta(mock_api, [])
    calls = []
    subs = [{"id": str(i), "url": f"https://s/{lang}{i}.srt", "lang": lang}
            for i, lang in enumerate(["spa", "xyz", "eng", "hin", "eng", "eng", "eng", "ara", "fre"])]
    subs.append({"id": "h", "url": "http://insecure/eng.srt", "lang": "eng"})
    _opensubs(mock_api, calls, subs)

    res = test_client.get(f"/subtitles/{fid}", headers=user)
    assert res.status_code == 200
    data = res.get_json()
    assert data["imdb_id"] == "tt0133093"
    assert calls == [OPENSUBS + "subtitles/movie/tt0133093.json"]
    labels = [s["label"] for s in data["subtitles"]]
    assert labels == ["English"] * 3 + ["Hindi", "Arabic", "French", "Spanish", "XYZ"]
    assert data["subtitles"][0] == {"lang": "eng", "label": "English", "url": "https://s/eng2.srt"}
    assert all(s["url"].startswith("https://") for s in data["subtitles"])

    test_client.get(f"/subtitles/{fid}", headers=user)
    assert len(calls) == 1
    assert memory_cache.get_ttl("subtitles:movie:tt0133093") == 24 * 3600


def test_episode_title_from_folder(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch):
    drive, user, root = _setup(test_client, mock_pikpak, memory_supabase, monkeypatch)
    show = drive._add("Breaking Bad", "drive#folder", root)
    s1 = drive._add("Season 1", "drive#folder", show)
    fid = drive._add("S01E03.mkv", "drive#file", s1)
    _cinemeta(mock_api, [])
    calls = []
    _opensubs(mock_api, calls, [])

    data = test_client.get(f"/subtitles/{fid}", headers=user).get_json()
    assert data == {"imdb_id": "tt0903747", "subtitles": []}
    assert calls == [OPENSUBS + "subtitles/series/tt0903747:1:3.json"]
    assert memory_cache.get_ttl("subtitles:series:tt0903747:1:3") == 6 * 3600  # empty results: shorter


def test_strem_io_down_returns_empty(test_client, mock_pikpak, memory_supabase, memory_cache, mock_api, monkeypatch):
    drive, user, root = _setup(test_client, mock_pikpak, memory_supabase, monkeypatch)
    fid = drive._add("The.Matrix.1999.mkv", "drive#file", root)
    _cinemeta(mock_api, [])
    mock_api.get(url__startswith=OPENSUBS).mock(side_effect=httpx.ConnectTimeout("down"))

    res = test_client.get(f"/subtitles/{fid}", headers=user)
    assert res.status_code == 200
    assert res.get_json() == {"imdb_id": "tt0133093", "subtitles": []}
    assert memory_cache.get("subtitles:movie:tt0133093") is None  # retried next time


def test_not_in_my_folder(test_client, mock_pikpak, memory_supabase, mock_api, monkeypatch):
    drive, user, root = _setup(test_client, mock_pikpak, memory_supabase, monkeypatch)
    other = drive._add("someone-else", "drive#folder", "")
    fid = drive._add("The.Matrix.1999.mkv", "drive#file", other)
    assert test_client.get(f"/subtitles/{fid}", headers=user).status_code == 404
    assert test_client.get(f"/subtitles/{root}", headers=user).status_code == 404


def test_subtitles_require_sign_in(test_client):
    assert test_client.get("/subtitles/f1").status_code == 401
