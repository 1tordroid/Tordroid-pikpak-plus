"""A session counts only while the account, the sign-in and the phone still do."""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.core import session


def _login(client, email="user@example.com", password="userPassword123"):
    token = client.post("/login", json={"email": email, "password": password, "remember": True}).get_json()["token"]
    client.delete_cookie("access_token")
    return token


def _ask(client, token, **headers):
    return client.get("/progress", headers={"Authorization": f"Bearer {token}", **headers})


class Phone:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())

    @property
    def public(self):
        der = self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        return base64.b64encode(der).decode()

    def proof(self, token, at=None):
        stamp = str(int(at if at is not None else time.time()))
        return f"{stamp}." + base64.b64encode(self.key.sign(f"{stamp}.{token}".encode(), ec.ECDSA(hashes.SHA256()))).decode()


def _bind(client, phone, token):
    client.delete_cookie("access_token")
    return client.post("/session/device", json={"public_key": phone.public}, headers={"Authorization": f"Bearer {token}"})


def test_sign_out_ends_the_session(test_client):
    token = _login(test_client)
    assert _ask(test_client, token).status_code == 200
    assert test_client.post("/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert _ask(test_client, token).status_code == 401


def test_block_and_access_end_work_at_once(test_client, admin_headers, memory_supabase):
    token = _login(test_client)
    assert _ask(test_client, token).status_code == 200
    test_client.post("/admin/users/user@example.com/block", headers=admin_headers)
    res = _ask(test_client, token)
    assert res.status_code == 403 and res.get_json()["error"] == "Account blocked"
    test_client.post("/admin/users/user@example.com/unblock", headers=admin_headers)
    assert _ask(test_client, token).status_code == 200
    test_client.patch("/admin/users/user@example.com/access", headers=admin_headers, json={"action": "end"})
    assert _ask(test_client, token).status_code == 401


def test_password_change_ends_older_sessions(test_client, admin_headers, memory_supabase):
    token = _login(test_client)
    memory_supabase.users["user@example.com"]["sessions_valid_after"] = (datetime.now(UTC) + timedelta(seconds=5)).isoformat()
    session.forget_account("user@example.com")
    assert _ask(test_client, token).status_code == 401


def test_admin_rights_come_from_the_database(test_client, admin_headers, memory_supabase):
    assert test_client.get("/admin/users", headers=admin_headers).status_code == 200
    memory_supabase.update_user_admin_status("admin@example.com", False)
    session.forget_account("admin@example.com")
    assert test_client.get("/admin/users", headers=admin_headers).status_code == 403


def test_database_outage_signs_nobody_out(test_client, memory_supabase, memory_redis, monkeypatch):
    token = _login(test_client)
    assert _ask(test_client, token).status_code == 200

    def down(_email):
        raise ConnectionError("down")

    monkeypatch.setattr(memory_supabase, "get_account_state", down)
    memory_redis.delete("acct:user@example.com")
    assert _ask(test_client, token).status_code == 200  # last known state
    memory_redis.flushdb()
    assert _ask(test_client, token).status_code == 503


def test_bound_session_needs_the_phones_key(test_client):
    phone, token = Phone(), _login(test_client)
    bound = _bind(test_client, phone, token).get_json()["token"]
    assert _ask(test_client, token).status_code == 200  # a few minutes' grace for the old one

    assert _ask(test_client, bound, **{"X-App-Proof": phone.proof(bound)}).status_code == 200
    for bad in ("", "x", "1.x", phone.proof(token), Phone().proof(bound), phone.proof(bound, time.time() - 3600)):
        res = _ask(test_client, bound, **{"X-App-Proof": bad})
        assert res.status_code == 401 and res.get_json()["code"] == "proof_failed", bad
        assert abs(res.get_json()["now"] - time.time()) < 5


def test_binding_keeps_the_end_date_and_refuses_bad_keys(test_client, flask_app):
    import jwt

    token = _login(test_client)
    bound = _bind(test_client, Phone(), token).get_json()["token"]
    ends = [jwt.decode(t, options={"verify_signature": False})["exp"] for t in (token, bound)]
    assert abs(ends[0] - ends[1]) <= 1
    for key in ("", "AAAA", 5, "x" * 300):
        res = test_client.post("/session/device", json={"public_key": key}, headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 400


def test_grace_ends(test_client, monkeypatch):
    token = _login(test_client)
    _bind(test_client, Phone(), token)
    now = time.time()
    monkeypatch.setattr(session.time, "time", lambda: now + 400)
    assert _ask(test_client, token).status_code == 401


@pytest.mark.parametrize("path", ["/file/other", "/media/other"])
def test_other_peoples_files_stay_closed(test_client, mock_pikpak, monkeypatch, path):
    async def elsewhere(file_id, raw=False):
        return {"id": file_id, "name": "x", "parent_id": ""}

    monkeypatch.setattr(mock_pikpak, "get_file", elsewhere)
    token = _login(test_client)
    assert test_client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 404


def test_flood_is_limited(test_client, monkeypatch):
    monkeypatch.setattr("app.api.routes.REQUESTS_PER_MINUTE", 3)
    codes = [test_client.get("/config").status_code for _ in range(5)]
    assert codes[:3] == [200] * 3 and codes[3:] == [429] * 2
    assert test_client.get("/health/live").status_code != 429
