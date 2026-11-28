"""
A session cookie that no longer verifies is cleared on 401.

The web app's edge proxy sends anyone with an access_token cookie from
/login to /dashboard without checking it, and the dashboard sends anyone
the API refuses back to /login. An expired cookie, or one signed with an old
JWT secret, therefore looped between the two pages until it expired.
"""
from __future__ import annotations

import datetime

import jwt


def _cleared(response, name="access_token"):
    cookies = response.headers.getlist("Set-Cookie")
    return any(
        c.startswith(f"{name}=;") and ("Max-Age=0" in c or "Expires=Thu, 01 Jan 1970" in c)
        for c in cookies
    )


def test_invalid_cookie_is_cleared(test_client):
    test_client.set_cookie("access_token", "not-a-jwt")
    res = test_client.get("/me")
    assert res.status_code == 401
    assert _cleared(res)


def test_cookie_signed_with_old_secret_is_cleared(test_client):
    old = jwt.encode(
        {
            "email": "user@example.com",
            "is_admin": False,
            "exp": datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1),
        },
        "an-older-secret-that-is-no-longer-in-use-0123456789",
        algorithm="HS256",
    )
    test_client.set_cookie("access_token", old)
    res = test_client.get("/me")
    assert res.status_code == 401
    assert _cleared(res)


def test_legacy_token_cookie_is_cleared_on_admin_routes(test_client):
    test_client.set_cookie("token", "garbage")
    res = test_client.get("/admin/users")
    assert res.status_code == 401
    assert _cleared(res, "token")


def test_valid_cookie_is_kept(test_client, user_token):
    test_client.set_cookie("access_token", user_token)
    res = test_client.get("/me")
    assert res.status_code != 401
    assert not _cleared(res)


def test_valid_cookie_kept_when_bearer_header_is_bad(test_client, user_token):
    """A bad Authorization header must not wipe a good session cookie."""
    test_client.set_cookie("access_token", user_token)
    res = test_client.get("/me", headers={"Authorization": "Bearer null"})
    assert res.status_code == 401
    assert not _cleared(res)


def test_no_cookie_no_set_cookie(test_client):
    res = test_client.get("/me")
    assert res.status_code == 401
    assert not res.headers.getlist("Set-Cookie")
