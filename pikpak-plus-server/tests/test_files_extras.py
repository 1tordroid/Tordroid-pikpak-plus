"""Undo a delete, storage per person, room check before adding, and share links with a password."""

from __future__ import annotations

import asyncio

from app.services.pikpak_service import PikPakService
from tests.test_my_files import _headers, _install

MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"


def _drive(mock_pikpak, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)

    async def untrash(ids):
        drive.trashed = [i for i in drive.trashed if i not in ids]

    async def trashed_from(file_id):
        return (await drive.get_file(file_id, raw=True)).get("parent_id") if file_id in drive.trashed else None

    monkeypatch.setattr(mock_pikpak, "untrash", untrash, raising=False)
    monkeypatch.setattr(mock_pikpak, "trashed_from", trashed_from, raising=False)
    return drive


def _root(memory_supabase, email):
    return memory_supabase.get_user_by_email(email)["pikpak_folder_id"]


def test_undo_brings_back_only_your_own_file(test_client, mock_pikpak, memory_supabase, monkeypatch):
    drive = _drive(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    admin = _headers(test_client, "admin@example.com", "adminPassword123")
    for who in (user, admin):
        test_client.get("/my-files", headers=who)
    mine = drive._add("a.mkv", "drive#file", _root(memory_supabase, "user@example.com"))
    theirs = drive._add("b.mkv", "drive#file", _root(memory_supabase, "admin@example.com"))

    assert test_client.delete(f"/my-files/{mine}", headers=user).status_code == 200
    assert test_client.post(f"/my-files/{mine}/restore", headers=user).status_code == 200
    assert drive.trashed == []

    drive.trashed = [theirs]
    assert test_client.post(f"/my-files/{theirs}/restore", headers=user).status_code == 404
    assert drive.trashed == [theirs]


def test_storage_per_person_is_only_for_the_admin(test_client, mock_pikpak, memory_supabase, monkeypatch):
    drive = _drive(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    admin = _headers(test_client, "admin@example.com", "adminPassword123")
    for who in (user, admin):
        test_client.get("/my-files", headers=who)
    root = _root(memory_supabase, "user@example.com")
    inner = drive._add("Show", "drive#folder", root)
    for name, parent, size in (("a.mkv", root, "100"), ("b.mkv", inner, "50")):
        drive.items[drive._add(name, "drive#file", parent)]["size"] = size

    own = test_client.get("/usage", headers=user).get_json()
    assert own == {"mine": {"bytes": 150, "files": 2}, "people": []}
    people = test_client.get("/usage", headers=admin).get_json()["people"]
    assert [(p["name"], p["bytes"]) for p in people] == [("user@example.com", 150), ("admin@example.com", 0)]


def test_a_download_that_does_not_fit_is_not_added(test_client, mock_pikpak, memory_cache, monkeypatch):
    drive = _drive(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")

    async def link_info(url, limit):
        return True, None, {"size": 5000}

    monkeypatch.setattr("app.api.routes.tasks.WhatsLinkService.check_file_size_limit", link_info)
    free = {"now": 4000}

    async def quota():
        return {"quota": {"limit": "10000", "usage": str(10000 - free["now"])}}

    monkeypatch.setattr(mock_pikpak, "get_quota_info", quota)
    res = test_client.post("/add", json={"url": MAGNET}, headers=user)
    assert res.status_code == 507 and res.get_json()["code"] == "STORAGE_FULL" and drive.downloads == []

    # Kept numbers say full, but somebody has deleted files since: ask again before saying no
    memory_cache.set("quota_info", {"storage": {"quota": {"limit": "10000", "usage": "9999"}}})
    free["now"] = 6000
    assert test_client.post("/add", json={"url": MAGNET}, headers=user).status_code == 200


def test_asking_for_a_password_never_returns_an_open_link(test_client, auth_headers, mock_pikpak, monkeypatch):
    stopped = []

    async def delete_share(share_id):
        stopped.append(share_id)

    monkeypatch.setattr(mock_pikpak, "delete_share", delete_share)
    body = {"id": "file_pw_1", "file_name": "a.mkv"}
    assert not test_client.post("/share", headers=auth_headers, json=body).get_json()["pass_code"]
    locked = test_client.post("/share", headers=auth_headers, json={**body, "need_password": True}).get_json()
    assert locked["pass_code"]

    # Stopping one ends the link at PikPak; an id that is not this person's ends nothing
    test_client.delete("/shares/somebody-elses", headers=auth_headers)
    assert stopped == []
    test_client.delete(f"/shares/{locked['share_id']}", headers=auth_headers)
    assert locked["share_id"] in stopped


def test_pikpak_calls_for_the_trash_and_for_ending_a_link(monkeypatch):
    """The answers and the address as PikPak really has them (tried live on 28 Dec 2026)."""
    posts = []

    class Client:
        PIKPAK_API_HOST = "api.example"

        async def file_list(self, size, parent_id, next_page_token, additional_filters):
            assert parent_id == "*" and additional_filters == {"trashed": {"eq": True}}
            if next_page_token is None:
                return {"files": [{"id": "a", "parent_id": "f1"}], "next_page_token": "2"}
            return {"files": [{"id": "b", "parent_id": "f2"}], "next_page_token": ""}

        async def _request_post(self, url, data):
            posts.append((url, data))
            return {}

    service = PikPakService("a@example.com", "x")
    monkeypatch.setattr(service, "_get_client", Client)

    async def once(work):
        return await work()

    monkeypatch.setattr(service, "_execute_with_retry", once)
    assert asyncio.run(service.trashed_from("b")) == "f2"
    assert asyncio.run(service.trashed_from("c")) is None
    asyncio.run(service.delete_share("s1"))
    assert posts == [("https://api.example/drive/v1/share:batchDelete", {"ids": ["s1"]})]
