"""Live progress of cloud downloads, shared by every phone that polls GET /tasks."""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

UNFINISHED = ("PHASE_TYPE_RUNNING", "PHASE_TYPE_PENDING")
FAILED = "PHASE_TYPE_ERROR"
LIVE_KEY = "live_tasks"
LOCK_KEY = "live_tasks_lock"
REFRESH_SECONDS = 4
FAILED_SECONDS = 30  # wait after a PikPak error before asking again
WINDOW_SECONDS = 60
MIN_SPAN_SECONDS = 20
WATCH_KEY = "task_watch"
WATCH_DAYS = 7
CACHED_SECONDS = 30  # finished this soon after it was added: PikPak already had the file
_FIELDS = ("id", "phase", "progress", "message", "file_id", "file_size", "updated_time")


def task_info(row: dict[str, Any] | None) -> dict[str, Any]:
    """The PikPak task inside a public_actions row (data.task.task), or {}."""
    info: Any = row
    for key in ("data", "task", "task"):
        info = info.get(key) if isinstance(info, dict) else None
    return info if isinstance(info, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _speed(samples: list[list], size: int) -> tuple[int | None, int | None]:
    """(bytes per second, seconds left) over the sampled window, None when it cannot be known."""
    # shortcut: PikPak only gives whole percents, so very large files get a coarse speed, or None between steps
    (t0, p0), (t1, p1) = samples[0], samples[-1]
    if size <= 0 or t1 - t0 < MIN_SPAN_SECONDS or p1 <= p0:
        return None, None
    speed = int(size * (p1 - p0) / 100 / (t1 - t0))
    return (speed, int(size * (100 - p1) / 100 / speed)) if speed else (None, None)


def _age(task: dict[str, Any], now: float) -> float | None:
    try:
        return now - datetime.fromisoformat(str(task.get("created_time")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def watch(tasks: list[dict[str, Any]], cache_manager, now: float) -> dict[str, dict[str, Any]]:
    """Remember when each download last moved and whether PikPak had it ready, for a week.

    PikPak gives no error for a download that hangs, at 0 or at 99 percent, so every change is
    logged too (no names, no links) to learn how those end.
    """
    seen = cache_manager.get(WATCH_KEY) or {}
    for task in tasks:
        key, phase, progress = task.get("id"), task.get("phase"), _int(task.get("progress"))
        old, age = seen.get(key) or {}, _age(task, now)
        if not key or (not old and phase not in UNFINISHED and (age is None or age > CACHED_SECONDS)):
            continue  # an old finished task that was never watched: nothing is known about it
        state = [phase, progress, str(task.get("message") or "")[:80]]
        if old.get("state") == state:
            if phase in UNFINISHED and old.get("cached") is None and age is not None and age > CACHED_SECONDS:
                old["cached"] = False
            continue
        cached = old.get("cached")
        if cached is None and age is not None:
            cached = True if phase == "PHASE_TYPE_COMPLETE" and age <= CACHED_SECONDS else False if age > CACHED_SECONDS else None
        moved = old.get("state", [None, None])[1] != progress or not old
        logger.info(
            "task_watch id=%s age=%s phase=%s progress=%s message=%r size=%s held=%ss",
            hashlib.sha256(str(key).encode()).hexdigest()[:8], int(age) if age is not None else "?", phase, progress,
            state[2] if state[2] in ("Saving", "Saved", "Pending") else state[2][:40], task.get("file_size"), int(now - old.get("since", now)),
        )
        seen[key] = {"state": state, "since": now if moved else old["since"], "at": now, "cached": cached}
    seen = {k: v for k, v in seen.items() if now - v["at"] < WATCH_DAYS * 86400}
    cache_manager.set(WATCH_KEY, seen, WATCH_DAYS * 86400)
    return seen


async def fetch_live(pikpak_service, cache_manager) -> dict[str, dict[str, Any]]:
    """PikPak's tasks by id, at most one PikPak call per REFRESH_SECONDS; {} when nothing is known."""
    redis = getattr(cache_manager, "redis_client", None)
    if not redis or not pikpak_service:
        return {}
    previous = cache_manager.get(LIVE_KEY) or {}
    # Long expiry while the call runs, so a slow PikPak is never asked twice at once
    if not redis.set(LOCK_KEY, "1", nx=True, ex=90):
        return previous
    wait = FAILED_SECONDS
    try:
        result = await pikpak_service.get_offline_tasks(max_retries=1)
        now, live = time.time(), {}
        for task in result.get("tasks", []):
            entry = {k: task.get(k) for k in _FIELDS}
            if entry["phase"] in UNFINISHED:
                # Percent, not bytes: a magnet's size changes once its metadata is known
                old = (previous.get(task["id"]) or {}).get("samples") or []
                samples = [s for s in old if now - s[0] <= WINDOW_SECONDS]
                entry["samples"] = [*samples, [now, _int(entry["progress"])]]
                entry["speed_bps"], entry["eta_seconds"] = _speed(entry["samples"], _int(entry["file_size"]))
            live[task["id"]] = entry
        for key, known in watch(result.get("tasks", []), cache_manager, now).items():
            if key in live and live[key]["phase"] in UNFINISHED:
                live[key]["since"] = known["since"]
        cache_manager.set(LIVE_KEY, live, WINDOW_SECONDS)
        wait = REFRESH_SECONDS
        return live
    finally:
        redis.set(LOCK_KEY, "1", ex=wait)


async def overlay_live(rows: list[dict[str, Any]], pikpak_service, cache_manager, supabase_service) -> None:
    """Put the live state on the unfinished rows and store the ones that just finished or failed."""
    everything = [i for i in map(task_info, rows) if i.get("id")]
    infos = [i for i in everything if i.get("phase") in UNFINISHED]
    if not infos:
        _mark_cached(everything, cache_manager)
        return
    try:
        live = await fetch_live(pikpak_service, cache_manager)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Live task status unavailable, using stored rows: {e}")
        live = {}
    ended = []
    for info in infos:
        task = live.get(info.get("id")) or {}
        for key in ("phase", "progress", "message", "file_id", "file_size"):
            if task.get(key) is not None:
                info[key] = task[key]
        info["speed_bps"], info["eta_seconds"] = task.get("speed_bps"), task.get("eta_seconds")
        if info["phase"] in UNFINISHED and task.get("since"):
            info["stalled_seconds"] = max(0, int(time.time() - task["since"]))
        if task.get("phase") in ("PHASE_TYPE_COMPLETE", FAILED):
            ended.append(task)
    if ended:
        try:
            supabase_service.update_task_statuses(ended)
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to store finished tasks: {e}")
    _mark_cached(everything, cache_manager)


def _mark_cached(infos: list[dict[str, Any]], cache_manager) -> None:
    """cached: True when PikPak had the file at once, False when it had to fetch it, None unknown."""
    seen = (cache_manager.get(WATCH_KEY) if cache_manager else None) or {}
    for info in infos:
        info["cached"] = (seen.get(info["id"]) or {}).get("cached")


async def current_phase(info: dict[str, Any], pikpak_service) -> tuple[str | None, bool]:
    """(phase right now, whether PikPak still knows the task). Raises when PikPak cannot be asked."""
    result = await pikpak_service.get_offline_tasks(max_retries=1)
    for task in result.get("tasks", []):
        if task.get("id") == info.get("id"):
            return task.get("phase"), True
    return info.get("phase"), False
