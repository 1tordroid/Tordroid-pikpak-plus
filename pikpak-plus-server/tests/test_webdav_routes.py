"""
Integration tests for WebDAV API routes.

Tordroid Plus access policy (the upstream @internal_only IP check could be
reached through the web app's /api rewrite, so it is not used here):
- GET /webdav/applications      admin JWT
- POST /webdav/toggle           admin JWT
- POST /webdav/application      admin JWT
- DELETE /webdav/application    admin JWT
- PATCH /webdav/application     admin JWT
- GET /webdav/active-clients    any signed-in user (it returns WebDAV logins)
"""
from __future__ import annotations

import pytest

ADMIN_ROUTES = [
    ("get", "/webdav/applications", None),
    ("post", "/webdav/toggle", {"enable": True}),
    ("post", "/webdav/application", {"application_name": "Saturn"}),
    ("delete", "/webdav/application", {"username": "user", "password": "pass"}),
    (
        "patch",
        "/webdav/application",
        {"username": "user", "password": "pass", "modify_props": {"read_only": True}},
    ),
]


def _call(test_client, method, path, body, **kwargs):
    if body is None:
        return test_client.open(path, method=method.upper(), **kwargs)
    return test_client.open(path, method=method.upper(), json=body, **kwargs)


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_admin_webdav_routes_reject_anonymous(test_client, method, path, body):
    """No JWT: 401, even from loopback (the old internal-only path)."""
    res = _call(test_client, method, path, body)
    assert res.status_code == 401


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_admin_webdav_routes_reject_private_network_peer(test_client, method, path, body):
    """A request arriving from the web container's private address is not trusted."""
    res = _call(
        test_client,
        method,
        path,
        body,
        headers={"X-Forwarded-For": "172.18.0.5"},
        environ_overrides={"REMOTE_ADDR": "172.18.0.3"},
    )
    assert res.status_code == 401


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_admin_webdav_routes_ignore_internal_token(test_client, internal_headers, method, path, body):
    """X-Internal-Token does not replace an admin sign-in."""
    res = _call(
        test_client,
        method,
        path,
        body,
        headers=internal_headers,
        environ_overrides={"REMOTE_ADDR": "198.51.100.99"},
    )
    assert res.status_code == 401


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_admin_webdav_routes_reject_regular_user(test_client, auth_headers, method, path, body):
    """A family member's JWT is not enough."""
    res = _call(test_client, method, path, body, headers=auth_headers)
    assert res.status_code == 403
    assert res.get_json()["error"] == "Access denied"


def test_get_webdav_applications_admin(test_client, admin_headers):
    """An admin can list WebDAV applications."""
    res = test_client.get("/webdav/applications", headers=admin_headers)
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"
    assert "applications" in data
    assert len(data["applications"]) >= 1


def test_toggle_webdav_success(test_client, admin_headers):
    """Test toggling WebDAV status on/off."""
    res_on = test_client.post("/webdav/toggle", json={"enable": True}, headers=admin_headers)
    assert res_on.status_code == 200
    data_on = res_on.get_json()
    assert data_on["status"] == "ok"
    assert data_on["enabled"] is True

    res_off = test_client.post("/webdav/toggle", json={"enable": False}, headers=admin_headers)
    assert res_off.status_code == 200
    data_off = res_off.get_json()
    assert data_off["status"] == "ok"
    assert data_off["enabled"] is False


def test_toggle_webdav_validation_errors(test_client, admin_headers):
    """Test validation failure for toggle endpoint."""
    res_missing = test_client.post("/webdav/toggle", json={}, headers=admin_headers)
    assert res_missing.status_code == 400

    res_invalid = test_client.post("/webdav/toggle", json={"enable": "yes"}, headers=admin_headers)
    assert res_invalid.status_code == 400


def test_create_webdav_application_success(test_client, admin_headers):
    """Test creating WebDAV application with valid name."""
    res = test_client.post(
        "/webdav/application",
        json={"application_name": "Earth Streamer"},
        headers=admin_headers,
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"
    assert "application" in data
    assert data["application"]["name"] == "Earth Streamer"


def test_create_webdav_application_validation(test_client, admin_headers):
    """Test missing or invalid application name."""
    res_missing = test_client.post("/webdav/application", json={}, headers=admin_headers)
    assert res_missing.status_code == 400

    res_empty = test_client.post(
        "/webdav/application", json={"application_name": "   "}, headers=admin_headers
    )
    assert res_empty.status_code == 400


def test_delete_webdav_application_success(test_client, admin_headers):
    """Test deleting WebDAV application with valid credentials."""
    res = test_client.delete(
        "/webdav/application",
        json={"username": "dav_user_mercury", "password": "securePass123"},
        headers=admin_headers,
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"
    assert data["deleted"] is True


def test_delete_webdav_application_validation(test_client, admin_headers):
    """Test missing username or password on delete."""
    res1 = test_client.delete(
        "/webdav/application", json={"username": "dav_user"}, headers=admin_headers
    )
    assert res1.status_code == 400

    res2 = test_client.delete(
        "/webdav/application", json={"password": "dav_password"}, headers=admin_headers
    )
    assert res2.status_code == 400


def test_modify_webdav_application_success(test_client, admin_headers):
    """Test modifying WebDAV application properties."""
    res = test_client.patch(
        "/webdav/application",
        json={
            "username": "dav_user_mercury",
            "password": "securePass123",
            "modify_props": {"read_only": True},
        },
        headers=admin_headers,
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"


def test_modify_webdav_application_validation(test_client, admin_headers):
    """Test modify with missing parameters or invalid modify_props."""
    res_missing_props = test_client.patch(
        "/webdav/application",
        json={"username": "dav_user", "password": "pass"},
        headers=admin_headers,
    )
    assert res_missing_props.status_code == 400

    res_invalid_props = test_client.patch(
        "/webdav/application",
        json={"username": "dav_user", "password": "pass", "modify_props": "not_a_dict"},
        headers=admin_headers,
    )
    assert res_invalid_props.status_code == 400


def test_get_active_clients_requires_sign_in(test_client):
    """WebDAV logins are only handed to signed-in family members."""
    res = test_client.get(
        "/webdav/active-clients",
        environ_overrides={"REMOTE_ADDR": "203.0.113.99"},
    )
    assert res.status_code == 401


def test_get_active_clients_signed_in(test_client, auth_headers):
    """A signed-in user gets the active read-only WebDAV clients."""
    res = test_client.get(
        "/webdav/active-clients",
        headers=auth_headers,
        environ_overrides={"REMOTE_ADDR": "203.0.113.99"},
    )
    assert res.status_code == 200
    data = res.get_json()
    assert "available" in data
    assert "clients" in data
    assert "refresh_info" in data
    assert len(data["clients"]) >= 1


def test_member_sees_only_their_group(test_client, auth_headers, admin_headers):
    """Each member gets only their group's logins; the admin sees them all."""
    member = test_client.get("/webdav/active-clients", headers=auth_headers,
                             environ_overrides={"REMOTE_ADDR": "203.0.113.99"}).get_json()
    names = {c["planetName"] for c in member["clients"]}
    assert len(names) == 1 and names <= {"Mercury", "Mars", "Uranus", "Sun"}
    admin = test_client.get("/webdav/active-clients", headers=admin_headers,
                            environ_overrides={"REMOTE_ADDR": "203.0.113.99"}).get_json()
    assert {c["planetName"] for c in admin["clients"]} == {"Mercury", "Mars", "Uranus", "Sun"}


def test_webdav_groups():
    from datetime import UTC, datetime

    from app.services.webdav.constants import PLANET_NAMES, WEBDAV_GROUPS, webdav_group
    from app.tasks.jobs.webdav_job import groups_to_replace

    assert len(PLANET_NAMES) == 10  # PikPak allows 10 WebDAV logins
    end = datetime(2027, 1, 25, tzinfo=UTC)
    assert webdav_group(None, end) == "no-limit"
    assert webdav_group(end, datetime(2026, 12, 3, tzinfo=UTC)) == "days-1-10"
    assert webdav_group(end, datetime(2026, 12, 15, tzinfo=UTC)) == "days-11-20"
    assert webdav_group(end, datetime(2026, 12, 31, tzinfo=UTC)) == "days-21-31"
    assert all(len(v) == 3 for k, v in WEBDAV_GROUPS.items() if k != "no-limit")
    ended = [
        {"email": "a", "created_at": "2026-12-03T10:00:00+00:00", "access_expires_at": "2027-01-02T10:00:00+00:00"},
        {"email": "b", "created_at": "2026-12-05T10:00:00Z", "access_expires_at": "2027-01-04T10:00:00Z"},
        {"email": "c", "created_at": "2026-12-28T10:00:00Z", "access_expires_at": "2027-01-27T10:00:00Z"},
    ]
    assert groups_to_replace(ended) == {"days-1-10", "days-21-31"}
