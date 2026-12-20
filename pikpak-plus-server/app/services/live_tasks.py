"""Live progress of cloud downloads, shared by every phone that polls GET /tasks."""

from __future__ import annotations

import logging
import time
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
        cache_manager.set(LIVE_KEY, live, WINDOW_SECONDS)
        wait = REFRESH_SECONDS
        return live
    finally:
        redis.set(LOCK_KEY, "1", ex=wait)


async def overlay_live(rows: list[dict[str, Any]], pikpak_service, cache_manager, supabase_service) -> None:
    """Put the live state on the unfinished rows and store the ones that just finished or failed."""
    infos = [i for i in map(task_info, rows) if i.get("phase") in UNFINISHED]
    if not infos:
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
        if task.get("phase") in ("PHASE_TYPE_COMPLETE", FAILED):
            ended.append(task)
    if ended:
        try:
            supabase_service.update_task_statuses(ended)
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to store finished tasks: {e}")


async def current_phase(info: dict[str, Any], pikpak_service) -> tuple[str | None, bool]:
    """(phase right now, whether PikPak still knows the task). Raises when PikPak cannot be asked."""
    result = await pikpak_service.get_offline_tasks(max_retries=1)
    for task in result.get("tasks", []):
        if task.get("id") == info.get("id"):
            return task.get("phase"), True
    return info.get("phase"), False
