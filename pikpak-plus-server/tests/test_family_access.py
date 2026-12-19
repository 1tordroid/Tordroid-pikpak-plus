"""Tordroid Plus: time-limited family invite codes and access end dates."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import AppConfig


def _admin_headers(test_client):
    res = test_client.post("/login", json={"email": "admin@example.com", "password": "adminPassword123"})
    return {"Authorization": f"Bearer {res.get_json()['token']}"}


def _make_code(test_client, **body):
    res = test_client.post("/admin/invite-codes", json={"access_days": 10, **body}, headers=_admin_headers(test_client))
    assert res.status_code == 201, res.get_json()
    return res.get_json()["invite_code"]


def test_code_gives_its_days_and_session_ends_with_access(test_client, memory_supabase):
    code = _make_code(test_client, access_days=10, max_uses=1)
    assert code["code"].startswith("FAM-") and len(code["code"]) == 13

    res = test_client.post(
        "/register",
        json={"email": "mummy@example.com", "password": "secret123", "invite_code": code["code"].lower()},
    )
    assert res.status_code == 201
    data = res.get_json()
    ends = datetime.fromisoformat(data["user"]["access_expires_at"])
    assert timedelta(days=9, hours=23) < ends - datetime.now(UTC) <= timedelta(days=10)

    # A 24 h session for a 10-day account is 24 h; it is never longer than access
    claims = jwt.decode(data["token"], AppConfig.JWT_SECRET_KEY, algorithms=["HS256"])
    assert claims["exp"] <= ends.timestamp() + 1

    # Single-use code is now used up
    res = test_client.post(
        "/register",
        json={"email": "papa@example.com", "password": "secret123", "invite_code": code["code"]},
    )
    assert res.status_code == 403
    assert memory_supabase.get_user_by_email("papa@example.com") is None


def test_revoked_and_lapsed_codes_are_refused(test_client, memory_supabase):
    revoked = _make_code(test_client, max_uses=5)
    res = test_client.post(f"/admin/invite-codes/{revoked['id']}/revoke", headers=_admin_headers(test_client))
    assert res.status_code == 200
    lapsed = _make_code(test_client, max_uses=5)
    stored = next(r for r in memory_supabase.invite_codes if r["id"] == lapsed["id"])
    stored["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    for code in (revoked, lapsed):
        res = test_client.post(
            "/register", json={"email": "x@example.com", "password": "secret123", "invite_code": code["code"]}
        )
        assert res.status_code == 403


def test_expired_account_cannot_sign_in_until_a_new_code(test_client, memory_supabase):
    memory_supabase.set_user_access_expiry("user@example.com", (datetime.now(UTC) - timedelta(days=1)).isoformat())
    creds = {"email": "user@example.com", "password": "userPassword123"}

    res = test_client.post("/login", json=creds)
    assert res.status_code == 403
    assert res.get_json()["code"] == "access_expired"

    code = _make_code(test_client, access_days=30)
    res = test_client.post("/redeem-invite", json={**creds, "invite_code": "bad-code"})
    assert res.status_code == 403
    res = test_client.post("/redeem-invite", json={**creds, "password": "wrong", "invite_code": code["code"]})
    assert res.status_code == 401
    res = test_client.post("/redeem-invite", json={**creds, "invite_code": code["code"]})
    assert res.status_code == 200
    ends = datetime.fromisoformat(res.get_json()["user"]["access_expires_at"])
    # Counted from now, because the old end date had passed
    assert timedelta(days=29, hours=23) < ends - datetime.now(UTC) <= timedelta(days=30)

    assert test_client.post("/login", json=creds).status_code == 200


def test_redeem_adds_to_remaining_days_and_skips_unlimited_accounts(test_client, memory_supabase):
    memory_supabase.set_user_access_expiry("user@example.com", (datetime.now(UTC) + timedelta(days=5)).isoformat())
    code = _make_code(test_client, access_days=10, max_uses=2)
    res = test_client.post(
        "/redeem-invite", json={"email": "user@example.com", "password": "userPassword123", "invite_code": code["code"]}
    )
    ends = datetime.fromisoformat(res.get_json()["user"]["access_expires_at"])
    assert timedelta(days=14, hours=23) < ends - datetime.now(UTC) <= timedelta(days=15)

    # Admins (no limit) are told they do not need one, and no use is taken
    res = test_client.post(
        "/redeem-invite", json={"email": "admin@example.com", "password": "adminPassword123", "invite_code": code["code"]}
    )
    assert res.status_code == 400
    assert memory_supabase.invite_codes[-1]["uses"] == 1


def test_admin_sets_access_and_non_admins_cannot(test_client, memory_supabase):
    headers = _admin_headers(test_client)
    res = test_client.patch("/admin/users/user@example.com/access", json={"action": "extend", "days": 7}, headers=headers)
    assert res.status_code == 200
    assert res.get_json()["access_expires_at"]
    res = test_client.patch("/admin/users/user@example.com/access", json={"action": "end"}, headers=headers)
    assert test_client.post("/login", json={"email": "user@example.com", "password": "userPassword123"}).status_code == 403
    res = test_client.patch("/admin/users/user@example.com/access", json={"action": "unlimited"}, headers=headers)
    assert memory_supabase.get_user_by_email("user@example.com")["access_expires_at"] is None
    for bad in ({"action": "extend", "days": 0}, {"action": "extend", "days": "5"}, {"action": "forever"}):
        assert test_client.patch("/admin/users/user@example.com/access", json=bad, headers=headers).status_code == 400
    assert test_client.patch("/admin/users/nobody@example.com/access", json={"action": "end"}, headers=headers).status_code == 404

    user_token = test_client.post("/login", json={"email": "user@example.com", "password": "userPassword123"}).get_json()["token"]
    user_headers = {"Authorization": f"Bearer {user_token}"}
    assert test_client.post("/admin/invite-codes", json={"access_days": 5}, headers=user_headers).status_code == 403
    assert test_client.get("/admin/invite-codes", headers=user_headers).status_code == 403
    assert test_client.post("/admin/invite-codes", json={"access_days": 9999}, headers=headers).status_code == 400


def test_login_is_rate_limited_per_ip(test_client):
    bad = {"email": "user@example.com", "password": "wrong"}
    ip = {"CF-Connecting-IP": "203.0.113.9"}
    codes = [test_client.post("/login", json=bad, headers=ip).status_code for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    # Another address is not affected
    assert test_client.post("/login", json=bad, headers={"CF-Connecting-IP": "203.0.113.10"}).status_code == 401


def test_turnstile_required_when_configured(test_client, monkeypatch):
    import app.core.turnstile as ts

    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-secret")
    seen = []
    monkeypatch.setattr(ts, "verify_token", lambda token: seen.append(token) or token == "good")
    creds = {"email": "user@example.com", "password": "userPassword123"}

    res = test_client.post("/login", json=creds)
    assert res.status_code == 403 and res.get_json()["code"] == "turnstile_failed"
    assert test_client.post("/login", json={**creds, "turnstile_token": "bad"}).status_code == 403
    assert test_client.post("/login", json={**creds, "turnstile_token": "good"}).status_code == 200
    body = {"email": "n@example.com", "password": "secret123", "invite_code": "test-family-invite"}
    assert test_client.post("/register", json=body).status_code == 403
    assert test_client.post("/register", json={**body, "turnstile_token": "good"}).status_code == 201
    assert seen == ["bad", "good", "good"]


def test_tidy_removes_only_old_finished_codes():
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from app.services.supabase_service import SupabaseService

    now = datetime.now(UTC)
    rows = [
        {"id": 1, "uses": 1, "max_uses": 1, "revoked": False, "expires_at": None},  # used up
        {"id": 2, "uses": 0, "max_uses": 1, "revoked": True, "expires_at": None},  # revoked
        {"id": 3, "uses": 0, "max_uses": 1, "revoked": False, "expires_at": (now - timedelta(days=1)).isoformat()},  # lapsed
        {"id": 4, "uses": 0, "max_uses": 3, "revoked": False, "expires_at": None},  # still usable
    ]
    client = MagicMock()
    table = client.table.return_value
    table.select.return_value.lt.return_value.execute.return_value.data = rows
    removed = SupabaseService(client).delete_finished_invite_codes(30)
    assert removed == 3
    table.delete.return_value.in_.assert_called_once_with("id", [1, 2, 3])
