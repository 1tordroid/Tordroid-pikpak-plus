"""The newest app release, handed to refused old apps so they can update even when GitHub's API limit is hit."""

from __future__ import annotations

import time

import requests

LATEST_JSON = "https://github.com/1tordroid/Tordroid-Plus-Releases/releases/latest/download/latest.json"
_cache: dict = {"at": 0.0, "value": None}


def latest() -> dict | None:
    """{"version", "notes", "apks": {name: url}} from the newest release, cached 10 minutes; None when unreachable."""
    if time.time() - _cache["at"] < 600:
        return _cache["value"]
    value = None
    try:
        res = requests.get(LATEST_JSON, timeout=5)
        data = res.json() if res.ok else None
        if isinstance(data, dict) and isinstance(data.get("version"), str) and isinstance(data.get("apks"), dict):
            value = {"version": data["version"], "notes": [str(n) for n in data.get("notes", [])][:12], "apks": data["apks"]}
    except (requests.RequestException, ValueError):
        value = None
    # keep the last good answer if this fetch failed
    if value is not None or _cache["value"] is None:
        _cache["value"] = value
    _cache["at"] = time.time()
    return _cache["value"]
