"""Old Android app builds are refused with HTTP 426 (MIN_APP_VERSION_CODE)."""

from __future__ import annotations

import pytest

from app.core.config import AppConfig


@pytest.fixture
def min_version(monkeypatch):
    monkeypatch.setattr(AppConfig, "MIN_APP_VERSION_CODE", 20)
    monkeypatch.setattr("app.services.app_release.latest", lambda: None)


def test_old_app_gets_426(test_client, auth_headers, min_version):
    for path in ("/tasks", "/api/tasks"):
        res = test_client.get(path, headers={**auth_headers, "X-App-Version": "19"})
        assert res.status_code == 426
        assert res.get_json() == {"error": "Please update the app", "code": "update_required"}


def test_current_app_and_no_header_pass(test_client, auth_headers, min_version):
    assert test_client.get("/tasks", headers={**auth_headers, "X-App-Version": "20"}).status_code == 200
    assert test_client.get("/tasks", headers=auth_headers).status_code == 200
    # a non-integer header is treated like no header
    assert test_client.get("/tasks", headers={**auth_headers, "X-App-Version": "abc"}).status_code == 200


def test_health_and_app_check_never_blocked(test_client, min_version):
    old = {"X-App-Version": "1"}
    for path in ("/health", "/api/health", "/health/live", "/app-check", "/api/app-check"):
        assert test_client.get(path, headers=old).status_code != 426, path


def test_off_by_default(test_client, auth_headers, monkeypatch):
    monkeypatch.setattr(AppConfig, "MIN_APP_VERSION_CODE", 0)
    assert test_client.get("/tasks", headers={**auth_headers, "X-App-Version": "1"}).status_code == 200


def test_refusal_carries_the_update(test_client, auth_headers, min_version, monkeypatch):
    update = {"version": "2.2.2", "notes": ["Fixed"], "apks": {"Tordroid-Plus-2.2.2-universal.apk": "https://x/u.apk"}}
    monkeypatch.setattr("app.services.app_release.latest", lambda: update)
    res = test_client.get("/tasks", headers={**auth_headers, "X-App-Version": "19"})
    assert res.status_code == 426 and res.get_json()["update"] == update


def test_latest_keeps_last_good_answer(monkeypatch):
    from app.services import app_release

    class Res:
        ok = True
        def json(self):
            return {"version": "2.2.2", "notes": ["a"], "apks": {"x.apk": "u"}}
    monkeypatch.setattr(app_release, "_cache", {"at": 0.0, "value": None})
    monkeypatch.setattr(app_release.requests, "get", lambda *a, **k: Res())
    assert app_release.latest()["version"] == "2.2.2"
    def boom(*a, **k):
        raise app_release.requests.ConnectionError()
    monkeypatch.setattr(app_release.requests, "get", boom)
    app_release._cache["at"] = 0.0
    assert app_release.latest()["version"] == "2.2.2"
