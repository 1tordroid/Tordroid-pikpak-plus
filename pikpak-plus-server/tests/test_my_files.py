"""Tordroid Plus: each person's own folder for downloads, listing and delete."""

from __future__ import annotations


class FakeDrive:
    """A tiny PikPak drive: id -> {name, kind, parent_id}."""

    def __init__(self):
        self.items = {}
        self.trashed = []
        self.downloads = []
        self._n = 0

    def _add(self, name, kind, parent):
        self._n += 1
        fid = f"f{self._n}"
        self.items[fid] = {"id": fid, "name": name, "kind": kind, "parent_id": parent}
        return fid

    async def list_files(self, size=100, parent_id=None, next_page_token=None, kind=None):
        files = [i for i in self.items.values() if i["parent_id"] == (parent_id or "") and i["id"] not in self.trashed]
        if kind == "folder":
            files = [i for i in files if i["kind"] == "drive#folder"]
        return {"files": files, "next_page_token": None}

    async def create_folder(self, name, parent_id=None):
        return {"file": {"id": self._add(name, "drive#folder", parent_id or "")}}

    async def get_file(self, file_id, url_type="all", raw=False):
        return dict(self.items[file_id])

    async def delete_to_trash(self, ids):
        self.trashed.extend(ids)
        return {}

    async def add_download(self, url, parent_id=None):
        self.downloads.append(parent_id)
        return {"task": {"id": "t1", "file_id": "x", "phase": "PHASE_TYPE_RUNNING"}}


def _install(mock_pikpak, monkeypatch):
    drive = FakeDrive()
    for name in ("list_files", "create_folder", "get_file", "delete_to_trash", "add_download"):
        monkeypatch.setattr(mock_pikpak, name, getattr(drive, name))
    return drive


def _headers(test_client, email, password):
    token = test_client.post("/login", json={"email": email, "password": password}).get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_each_person_gets_and_only_sees_their_own_folder(test_client, mock_pikpak, memory_supabase, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    admin = _headers(test_client, "admin@example.com", "adminPassword123")

    res = test_client.get("/my-files", headers=user)
    assert res.status_code == 200 and res.get_json()["is_root"] is True
    user_root = memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]
    family_root = drive.items[user_root]["parent_id"]
    assert drive.items[family_root]["name"] == "Tordroid Plus"
    assert drive.items[user_root]["name"].startswith("user-")

    # Same family folder reused; the admin gets a different personal folder
    test_client.get("/my-files", headers=admin)
    admin_root = memory_supabase.get_user_by_email("admin@example.com")["pikpak_folder_id"]
    assert admin_root != user_root and drive.items[admin_root]["parent_id"] == family_root
    assert sum(1 for i in drive.items.values() if i["name"] == "Tordroid Plus") == 1

    movie_dir = drive._add("Movie", "drive#folder", user_root)
    movie = drive._add("movie.mkv", "drive#file", movie_dir)
    admin_file = drive._add("secret.mp4", "drive#file", admin_root)

    listed = test_client.get("/my-files", headers=user).get_json()["items"]
    assert [i["name"] for i in listed] == ["Movie"] and listed[0]["kind"] == "folder"
    inner = test_client.get(f"/my-files?folder={movie_dir}", headers=user).get_json()
    assert [i["name"] for i in inner["items"]] == ["movie.mkv"] and inner["is_root"] is False

    # Someone else's folder, or the family folder above, cannot be opened
    assert test_client.get(f"/my-files?folder={admin_root}", headers=user).status_code == 404
    assert test_client.get(f"/my-files?folder={family_root}", headers=user).status_code == 404

    # Delete: only inside your own folder, never your folder itself
    assert test_client.delete(f"/my-files/{admin_file}", headers=user).status_code == 404
    assert test_client.delete(f"/my-files/{user_root}", headers=user).status_code == 404
    assert test_client.delete(f"/my-files/{movie}", headers=user).status_code == 200
    assert drive.trashed == [movie]


def test_downloads_go_into_the_persons_folder(test_client, mock_pikpak, memory_supabase, monkeypatch):
    drive = _install(mock_pikpak, monkeypatch)
    user = _headers(test_client, "user@example.com", "userPassword123")
    res = test_client.post(
        "/add",
        json={"url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"},
        headers=user,
    )
    assert res.status_code == 200, res.get_json()
    assert drive.downloads == [memory_supabase.get_user_by_email("user@example.com")["pikpak_folder_id"]]


def test_cleanup_is_off(test_client):
    from app.tasks.celery_schedule import beat_schedule

    assert "cleanup-job" not in beat_schedule
    admin = _headers(test_client, "admin@example.com", "adminPassword123")
    assert test_client.post("/admin/cleanup/trigger", headers=admin).status_code == 410
