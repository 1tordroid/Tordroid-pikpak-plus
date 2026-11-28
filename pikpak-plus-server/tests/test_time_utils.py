"""
API timestamps are ISO 8601 UTC with a Z suffix (e.g. 2026-11-28T10:00:00Z).

Older versions appended "Z" to an offset-aware value ("...+00:00Z"), which is
not valid ISO 8601. These tests cover the formatter, the repair of such
stored values, and the WebDAV client list the API hands out.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services.webdav.clients import ClientManager
from app.utils.time_utils import normalize_utc_iso, to_utc_iso, utc_now_iso

ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def test_to_utc_iso_aware_utc():
    dt = datetime(2026, 11, 28, 10, 0, 0, 123456, tzinfo=UTC)
    assert to_utc_iso(dt) == "2026-11-28T10:00:00Z"


def test_to_utc_iso_converts_other_offsets_to_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    dt = datetime(2026, 11, 28, 15, 30, 0, tzinfo=ist)
    assert to_utc_iso(dt) == "2026-11-28T10:00:00Z"


def test_to_utc_iso_treats_naive_as_utc():
    assert to_utc_iso(datetime(2026, 11, 28, 10, 0, 0)) == "2026-11-28T10:00:00Z"


def test_utc_now_iso_format():
    assert ISO_UTC.match(utc_now_iso())


@pytest.mark.parametrize(
    "stored,expected",
    [
        ("2026-11-28T10:00:00.123456+00:00Z", "2026-11-28T10:00:00Z"),  # old broken form
        ("2026-11-28T10:00:00+00:00", "2026-11-28T10:00:00Z"),
        ("2026-11-28T10:00:00Z", "2026-11-28T10:00:00Z"),
        ("2026-11-28T10:00:00.5Z", "2026-11-28T10:00:00Z"),
        ("2026-11-28T15:30:00+05:30", "2026-11-28T10:00:00Z"),
    ],
)
def test_normalize_utc_iso(stored, expected):
    assert normalize_utc_iso(stored) == expected


@pytest.mark.parametrize("value", [None, "", "Pending (Starting...)", 12345])
def test_normalize_utc_iso_leaves_other_values(value):
    assert normalize_utc_iso(value) == value


class _Traffic:
    async def is_downstream_traffic_available(self):
        return True


class _PikPak:
    def __init__(self):
        self.created = 0

    async def get_webdav_applications(self):
        return {"applications": []}

    async def create_webdav_application(self, name):
        self.created += 1
        return {"username": f"user_{name}", "password": "pw"}

    async def modify_webdav_application(self, username, password, props):
        return {"status": "ok"}

    async def delete_webdav_application(self, username, password):
        return {"status": "ok"}


class _Cache:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ttl=None):
        self.data[key] = value


@pytest.mark.asyncio
async def test_new_webdav_clients_use_iso_utc():
    manager = ClientManager(_PikPak(), _Traffic(), ttl_hours=24, cache_manager=_Cache())
    result = await manager.create_daily_webdav_clients()
    assert result["success"] is True
    assert result["clients"]
    for client in result["clients"]:
        assert ISO_UTC.match(client["createdAt"]), client["createdAt"]
        assert ISO_UTC.match(client["expiresAt"]), client["expiresAt"]
        created = datetime.fromisoformat(client["createdAt"])
        expires = datetime.fromisoformat(client["expiresAt"])
        assert expires - created == timedelta(hours=24)


@pytest.mark.asyncio
async def test_cached_webdav_clients_from_older_versions_are_repaired():
    cache = _Cache()
    cache.set(
        "webdav_active_clients",
        {
            "available": True,
            "message": "8 active clients",
            "clients": [
                {
                    "username": "u",
                    "password": "p",
                    "serverUrl": "https://dav.mypikpak.com",
                    "createdAt": "2026-11-28T10:00:00.123456+00:00Z",
                    "expiresAt": "2026-11-29T10:00:00.123456+00:00Z",
                }
            ],
        },
    )
    manager = ClientManager(_PikPak(), _Traffic(), ttl_hours=24, cache_manager=cache)
    result = await manager.get_active_clients()
    client = result["clients"][0]
    assert client["createdAt"] == "2026-11-28T10:00:00Z"
    assert client["expiresAt"] == "2026-11-29T10:00:00Z"
