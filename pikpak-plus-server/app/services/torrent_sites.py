"""Addresses of the torrent sites the app searches, kept right without an app update.

A move is followed only when the old address itself sends people to the same name under another
ending (bitsearch.to -> bitsearch.eu), seen twice. Addresses are never taken from search engines or
proxy lists: look-alike copies of torrent sites carry malware.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

logger = logging.getLogger(__name__)

STATE_KEY = "torrent_sites"
CONFIRMATIONS = 2
DEAD_AFTER = 4  # checks in a row without any DNS answer

# Names must match the app's built-in readers
SITES = {
    "Knaben": "https://api.knaben.org", "The Pirate Bay": "https://apibay.org", "1337x": "https://1337x.to",
    "EZTV": "https://eztvx.to", "TheRARBG": "https://therarbg.to", "YourBittorrent": "https://yourbittorrent.com",
    "Nyaa": "https://nyaa.si", "SubsPlease": "https://subsplease.org", "AnimeTosho": "https://animetosho.org",
    "LimeTorrents": "https://www.limetorrents.fun", "BitSearch": "https://bitsearch.eu", "BTDigg": "https://btdig.com",
    "MagnetDL": "https://www.magnetdl.com", "Torrents-CSV": "https://torrents-csv.com", "Internet Archive": "https://archive.org",
    "KickassTorrents": "https://kickasstorrents.to", "TorLock": "https://www.torlock.com",
    "Academic Torrents": "https://academictorrents.com", "TokyoTosho": "https://www.tokyotosho.info",
    "UIndex": "https://uindex.org", "EXT": "https://ext.to", "TorrentDownload": "https://www.torrentdownload.info",
    "TorrentDownloads": "https://www.torrentdownloads.pro",
}
# New sites for apps already installed; add one after looking at it: {"name", "search" with {query}, "enabled"}
EXTRA: list[dict[str, Any]] = []


def site_name(host: str) -> str:
    """"www.limetorrents.fun" -> "limetorrents"."""
    parts = host.lower().strip(".").split(".")
    return parts[-2] if len(parts) > 1 else ""


def same_site(old: str, new: str) -> str | None:
    """The new base address if it is the same name on another ending, else None."""
    target = urlsplit(new)
    try:
        port = target.port
    except ValueError:
        return None
    host = (target.hostname or "").lower()
    if target.scheme != "https" or port or target.username or not host.isascii() or host.replace(".", "").isdigit():
        return None
    old_host = urlsplit(old).hostname or ""
    return f"https://{host}" if host != old_host and site_name(host) == site_name(old_host) != "" else None


def public_host(host: str) -> bool | None:
    """Whether every address is public; None when the name does not exist."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except socket.gaierror:
        return None
    return all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found)


def current(cache) -> dict[str, list[dict[str, Any]]]:
    """What the app gets: every site with its address now."""
    state = (cache.get(STATE_KEY) if cache else None) or {}
    sites = []
    for name, base in SITES.items():
        known = state.get(name) or {}
        # A newer address in the code wins over a move found from an older one
        moved = known.get("base") if known.get("from") == base else None
        sites.append({"name": name, "base": moved or base, "enabled": known.get("dead", 0) < DEAD_AFTER})
    return {"sites": sites, "extra": EXTRA}


def _check(client: httpx.Client, base: str, known: dict[str, Any]) -> dict[str, Any]:
    now = known.get("base") or base
    public = public_host(urlsplit(now).hostname or "")
    if public is None:
        return {**known, "dead": known.get("dead", 0) + 1}
    known = {**known, "dead": 0}
    if not public:
        return known
    try:
        res = client.get(now + "/")
    except httpx.HTTPError:
        return known  # down or refusing our server; phones may still reach it
    target = same_site(now, urljoin(now + "/", res.headers.get("location", ""))) if res.status_code in (301, 308) else None
    if not target or not public_host(urlsplit(target).hostname or ""):
        return {k: v for k, v in known.items() if k not in ("next", "seen")}
    seen = known.get("seen", 0) + 1 if known.get("next") == target else 1
    if seen < CONFIRMATIONS:
        return {**known, "next": target, "seen": seen}
    return {"base": target, "dead": 0}


def check_all(cache) -> list[str]:
    """Look at every site once; returns the names that moved."""
    state, moved = (cache.get(STATE_KEY) or {}), []
    with httpx.Client(timeout=15, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0 (Android) TordroidPlus"}) as client:
        for name, base in SITES.items():
            known = state.get(name) or {}
            if known.get("from") != base:
                known = {}
            try:
                fresh = {**_check(client, base, known), "from": base}
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Site check failed for {name}: {e}")
                continue
            if fresh.get("base") != known.get("base"):
                moved.append(name)
                logger.info(f"Torrent site moved: {name} {known.get('base') or base} -> {fresh['base']}")
            state[name] = fresh
    cache.set(STATE_KEY, state, 400 * 86400)
    return moved
