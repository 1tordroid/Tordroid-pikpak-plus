"""The Sun WebDAV login is permanent: refreshes and group changes never touch it."""
import asyncio

from app.services.webdav.clients import ClientManager


class FakeDrive:
    def __init__(self):
        self.apps = {}
        self.n = 0

    async def get_webdav_applications(self):
        return {"applications": [dict(a) for a in self.apps.values()]}

    async def create_webdav_application(self, name):
        self.n += 1
        app = {"application_name": name, "username": f"u{self.n}", "password": f"p{self.n}", "created_at": "2026-12-20T03:44:12Z"}
        self.apps[app["username"]] = app
        return app

    async def modify_webdav_application(self, username, password, props):
        return {"success": True}

    async def delete_webdav_application(self, username, password):
        self.apps.pop(username, None)


class Traffic:
    async def is_downstream_traffic_available(self):
        return True


def _sun(drive):
    return next(a for a in drive.apps.values() if a["application_name"] == "Sun")


def test_sun_survives_refresh_and_group_changes():
    drive = FakeDrive()
    manager = ClientManager(drive, Traffic(), ttl_hours=168)
    first = asyncio.run(manager.create_daily_webdav_clients())
    assert len(first["clients"]) == 10
    sun = _sun(drive)["username"]

    second = asyncio.run(manager.create_daily_webdav_clients())
    assert len(drive.apps) == 10
    assert _sun(drive)["username"] == sun
    assert next(c for c in second["clients"] if c["planetName"] == "Sun")["username"] == sun
    mercury = next(c for c in second["clients"] if c["planetName"] == "Mercury")["username"]

    assert asyncio.run(manager.rotate_group("no-limit")) == 0
    assert asyncio.run(manager.rotate_group("days-1-10")) == 3
    assert _sun(drive)["username"] == sun
    assert len(drive.apps) == 10
    assert mercury not in drive.apps
