"""Live download status on GET /tasks, real cancel and retry."""

from __future__ import annotations

import pytest

from app.services import live_tasks
from PikPakAPI import PikpakNotFoundError

GB = 1024**3
MAGNET = "magnet:?xt=urn:btih:d08842472665427b6f649f08fb0ce3a8c7843d69"


class FakeCloud:
    """PikPak's task list, counting calls."""

    def __init__(self):
        self.tasks, self.list_calls, self.deleted, self.retried, self.added = [], 0, [], [], []
        self.error = None

    async def get_offline_tasks(self, max_retries=3):
        self.list_calls += 1
        if self.error:
            raise self.error
        return {"tasks": [dict(t) for t in self.tasks]}

    async def delete_task(self, task_id, delete_files=False):
        self.deleted.append((task_id, delete_files))

    async def retry_task(self, task_id):
        self.retried.append(task_id)
        return {}

    async def add_download(self, url, parent_id=None):
        self.added.append((url, parent_id))
        return {"task": {"id": "new", "phase": "PHASE_TYPE_RUNNING", "progress": 0}}


@pytest.fixture
def cloud(mock_pikpak, monkeypatch):
    fake = FakeCloud()
    for name in ("get_offline_tasks", "delete_task", "retry_task", "add_download"):
        monkeypatch.setattr(mock_pikpak, name, getattr(fake, name))
    return fake


@pytest.fixture
def clock(monkeypatch, memory_redis):
    """Moves time on; the refresh lock and nothing else expires."""

    class Clock:
        now = 1000.0

        def tick(self, seconds):
            self.now += seconds
            memory_redis.delete(live_tasks.LOCK_KEY)

    c = Clock()
    monkeypatch.setattr(live_tasks.time, "time", lambda: c.now)
    return c


def _task(phase="RUNNING", progress=10, **extra):
    return {"id": "t1", "phase": f"PHASE_TYPE_{phase}", "progress": progress, "message": "", "file_id": "f1",
            "file_size": str(GB), "params": {"predict_speed": "73819750400"}, **extra}


def _seed(supabase, phase="RUNNING", email="user@example.com"):
    task = {"id": "t1", "phase": f"PHASE_TYPE_{phase}", "progress": 3, "name": "a.mkv"}
    return supabase.log_action(MAGNET, {"upload_type": "X", "task": task}, user_email=email)


def _get(client, headers):
    res = client.get("/tasks", headers=headers)
    assert res.status_code == 200
    return res.get_json()["data"][0]["data"]["task"]["task"]


def _stored(supabase):
    return supabase.actions[0]["data"]["task"]["task"]


def test_overlay_and_one_call_for_quick_polls(test_client, auth_headers, memory_supabase, memory_redis, cloud):
    _seed(memory_supabase)
    cloud.tasks = [_task(progress=42, message="Saving")]
    first, second = _get(test_client, auth_headers), _get(test_client, auth_headers)
    assert first == second
    assert (first["progress"], first["message"], first["file_id"], first["file_size"]) == (42, "Saving", "f1", str(GB))
    assert first["name"] == "a.mkv" and first["speed_bps"] is None and first["eta_seconds"] is None
    assert cloud.list_calls == 1 and memory_redis.ttl(live_tasks.LOCK_KEY) == 4
    assert _stored(memory_supabase)["progress"] == 3  # running progress is not written


def test_finished_page_needs_no_pikpak_call(test_client, auth_headers, memory_supabase, cloud):
    _seed(memory_supabase, "COMPLETE")
    assert "speed_bps" not in _get(test_client, auth_headers)
    assert cloud.list_calls == 0


@pytest.mark.parametrize("phase", ["COMPLETE", "ERROR"])
def test_end_state_is_stored(test_client, auth_headers, memory_supabase, cloud, clock, phase):
    _seed(memory_supabase)
    cloud.tasks = [_task(phase, 100, file_id="done")]
    assert _get(test_client, auth_headers)["phase"] == f"PHASE_TYPE_{phase}"
    assert _stored(memory_supabase)["phase"] == f"PHASE_TYPE_{phase}" and _stored(memory_supabase)["file_id"] == "done"
    clock.tick(5)
    _get(test_client, auth_headers)
    assert cloud.list_calls == 1


def test_pikpak_down_or_task_unknown_keeps_stored_row(test_client, auth_headers, memory_supabase, memory_redis, cloud, clock):
    _seed(memory_supabase)
    cloud.error = RuntimeError("HTTP 429")
    assert _get(test_client, auth_headers)["progress"] == 3
    assert memory_redis.ttl(live_tasks.LOCK_KEY) == 30  # leave a limited PikPak alone for longer
    _get(test_client, auth_headers)
    assert cloud.list_calls == 1
    clock.tick(30)
    cloud.error = None
    info = _get(test_client, auth_headers)
    assert (info["phase"], info["progress"], info["speed_bps"]) == ("PHASE_TYPE_RUNNING", 3, None)


def test_redis_error_keeps_stored_row(test_client, auth_headers, memory_supabase, memory_redis, cloud, monkeypatch):
    _seed(memory_supabase)

    def broken(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(memory_redis, "set", broken)
    assert _get(test_client, auth_headers)["progress"] == 3


def test_speed_is_measured_never_invented(test_client, auth_headers, memory_supabase, cloud, clock):
    _seed(memory_supabase)

    def poll(progress, wait=10, **extra):
        clock.tick(wait)
        cloud.tasks = [_task(progress=progress, **extra)]
        info = _get(test_client, auth_headers)
        return info["speed_bps"], info["eta_seconds"]

    assert poll(10) == (None, None)
    assert poll(12) == (None, None)  # 10 s is too short to tell
    speed, eta = poll(14)
    assert speed == int(GB * 0.04 / 20) and eta == int(GB * 0.86 / speed)
    assert poll(14, wait=61) == (None, None)  # old samples dropped
    assert poll(14, wait=30) == (None, None)  # no step seen: unknown
    assert poll(20, wait=10, file_size="0") == (None, None)


@pytest.mark.parametrize("stored, live, deleted", [
    ("RUNNING", "RUNNING", [("t1", True)]),
    ("PENDING", "PENDING", [("t1", True)]),
    ("ERROR", "ERROR", [("t1", True)]),
    ("RUNNING", "COMPLETE", []),  # finished since the last sync: its files must stay
    ("COMPLETE", "COMPLETE", []),
    ("RUNNING", None, []),  # already gone at PikPak
])
def test_cancel(test_client, auth_headers, memory_supabase, cloud, stored, live, deleted):
    row = _seed(memory_supabase, stored)
    cloud.tasks = [_task(live)] if live else []
    assert test_client.delete(f"/tasks/{row['id']}", headers=auth_headers).status_code == 200
    assert cloud.deleted == deleted and memory_supabase.actions == []


def test_cancel_race_and_failure(test_client, auth_headers, memory_supabase, mock_pikpak, cloud, monkeypatch):
    row = _seed(memory_supabase)
    cloud.error = RuntimeError("down")
    assert test_client.delete(f"/tasks/{row['id']}", headers=auth_headers).status_code == 502
    assert len(memory_supabase.actions) == 1 and cloud.deleted == []

    async def gone(task_id, delete_files=False):
        raise PikpakNotFoundError("task not found")

    cloud.error, cloud.tasks = None, [_task()]
    monkeypatch.setattr(mock_pikpak, "delete_task", gone)
    assert test_client.delete(f"/tasks/{row['id']}", headers=auth_headers).status_code == 200


def test_other_persons_task_is_404(test_client, auth_headers, memory_supabase, cloud):
    row = _seed(memory_supabase, "ERROR", email="admin@example.com")
    cloud.tasks = [_task("ERROR")]
    assert test_client.delete(f"/tasks/{row['id']}", headers=auth_headers).status_code == 404
    assert test_client.post(f"/tasks/{row['id']}/retry", headers=auth_headers).status_code == 404
    assert test_client.post(f"/tasks/{row['id']}/retry").status_code == 401
    assert cloud.list_calls == 0 and len(memory_supabase.actions) == 1


def test_retry_at_pikpak_keeps_the_row(test_client, auth_headers, memory_supabase, memory_cache, cloud, monkeypatch):
    monkeypatch.setattr(memory_cache, "invalidate_tasks", lambda: None)  # the real one keeps the live list
    row = _seed(memory_supabase)
    cloud.tasks = [_task("ERROR")]
    _get(test_client, auth_headers)  # the failure is now in the live cache too
    res = test_client.post(f"/tasks/{row['id']}/retry", headers=auth_headers)
    assert res.status_code == 200 and cloud.retried == ["t1"] and cloud.added == []
    info = res.get_json()["task"]["task"]
    assert (info["id"], info["phase"], info["progress"]) == ("t1", "PHASE_TYPE_PENDING", 0)
    assert [a["id"] for a in memory_supabase.actions] == [row["id"]]
    assert _get(test_client, auth_headers)["phase"] == "PHASE_TYPE_PENDING" and cloud.list_calls == 2


@pytest.mark.parametrize("listed", [False, True])
def test_retry_adds_the_link_again_when_pikpak_forgot_it(
    test_client, auth_headers, memory_supabase, mock_pikpak, cloud, monkeypatch, listed
):
    async def gone(task_id):
        raise PikpakNotFoundError("task not found")

    monkeypatch.setattr(mock_pikpak, "retry_task", gone)
    memory_supabase.set_user_folder_id("user@example.com", "my-folder")
    row = _seed(memory_supabase, "ERROR")
    cloud.tasks = [_task("ERROR")] if listed else []
    assert test_client.post(f"/tasks/{row['id']}/retry", headers=auth_headers).status_code == 200
    assert cloud.added == [(MAGNET, "my-folder")]
    assert len(memory_supabase.actions) == 1 and _stored(memory_supabase)["id"] == "new"
    assert memory_supabase.actions[0]["data"]["url"] == MAGNET


def test_retry_refused_or_pikpak_down(test_client, auth_headers, memory_supabase, cloud):
    row = _seed(memory_supabase, "ERROR")
    cloud.tasks = [_task("RUNNING")]
    assert test_client.post(f"/tasks/{row['id']}/retry", headers=auth_headers).status_code == 409
    cloud.error = RuntimeError("down")
    assert test_client.post(f"/tasks/{row['id']}/retry", headers=auth_headers).status_code == 502
    assert cloud.retried == cloud.added == []


def _made(clock, seconds_ago):
    from datetime import UTC, datetime
    return datetime.fromtimestamp(clock.now - seconds_ago, UTC).isoformat()


def test_stuck_at_99_is_reported(test_client, auth_headers, memory_supabase, cloud, clock):
    _seed(memory_supabase)
    made = _made(clock, 0)
    cloud.tasks = [_task(progress=98, created_time=made)]
    _get(test_client, auth_headers)
    clock.tick(60)
    cloud.tasks = [_task(progress=99, created_time=made)]
    info = _get(test_client, auth_headers)
    assert info["stalled_seconds"] == 0 and info["cached"] is False
    clock.tick(900)
    assert _get(test_client, auth_headers)["stalled_seconds"] == 900


def test_cached_only_when_ready_at_once(memory_cache):
    from datetime import UTC, datetime

    def task(id, phase, progress, age):
        return {"id": id, "phase": f"PHASE_TYPE_{phase}", "progress": progress, "message": "", "created_time": datetime.fromtimestamp(5000 - age, UTC).isoformat()}

    seen = live_tasks.watch([task("fast", "COMPLETE", 100, 4), task("slow", "RUNNING", 0, 31), task("new", "RUNNING", 0, 3), task("old", "COMPLETE", 100, 9999)], memory_cache, 5000)
    assert (seen["fast"]["cached"], seen["slow"]["cached"], seen["new"]["cached"]) == (True, False, None)
    assert "old" not in seen  # never watched, so nothing is claimed about it


def test_watch_log_has_no_names(memory_cache, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="app.services.live_tasks"):
        live_tasks.watch([{"id": "secret-id", "name": "Family film.mkv", "phase": "PHASE_TYPE_RUNNING", "progress": 99, "message": "Saving"}], memory_cache, 5000)
    assert "progress=99" in caplog.text
    assert "Family" not in caplog.text and "secret-id" not in caplog.text
