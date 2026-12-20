"""WebDAV Generation Job - Periodically generate WebDAV clients."""
import logging
from datetime import UTC, datetime, timedelta

import redis
from celery import shared_task

from app.core.config import AppConfig
from app.services.pikpak_service import PikPakService
from app.services.webdav import WebDAVManager
from app.utils.common import CacheManager

logger = logging.getLogger(__name__)


@shared_task(bind=True, name='app.tasks.jobs.webdav_job.scheduled_webdav_generation')
def scheduled_webdav_generation(self):
    """
    Generate WebDAV clients every 24 hours.
    """
    run_time = datetime.now(UTC)
    logger.info(
        f"Running scheduled WebDAV generation job at {run_time.isoformat()}Z...")

    redis_client = None
    try:
        # Initialize services locally
        redis_client = redis.from_url(
            AppConfig.REDIS_URL, decode_responses=True)
        cache_manager = CacheManager(
            AppConfig.TASK_CACHE_TTL, AppConfig.REDIS_URL)

        # Initialize PikPak and generate WebDAV clients with clean socket teardown
        from app.tasks.utils import run_job_async, update_redis_status

        pikpak_user = AppConfig.PIKPAK_USER or ""
        pikpak_pass = AppConfig.PIKPAK_PASS or ""

        async def _do_webdav():
            pikpak_service = PikPakService(pikpak_user, pikpak_pass)
            try:
                await pikpak_service.ensure_logged_in()

                # Create a local WebDAV manager
                local_webdav_manager = WebDAVManager(
                    pikpak_service=pikpak_service,
                    ttl_hours=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS,
                    cache_manager=cache_manager
                )

                # Generate WebDAV clients
                result = await local_webdav_manager.create_daily_webdav_clients()

                if result.get('success'):
                    logger.info(
                        f"WebDAV generation completed: {result.get('message')}")
                else:
                    logger.warning(
                        f"WebDAV generation skipped: {result.get('message')}")

                next_webdav_time = run_time + \
                    timedelta(hours=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS)
                update_redis_status(redis_client, run_time,
                                    next_webdav_time, "webdav_generation")
            finally:
                await pikpak_service.aclose()

        run_job_async(_do_webdav)

    except Exception as e:
        from app.services.pikpak_service import RateLimitError

        if isinstance(e, RateLimitError):
            # Rate limited - wait 5 minutes before retry
            logger.warning(
                f"Rate limited by PikPak, will retry in 5 minutes: {e}")
            raise self.retry(exc=e, countdown=300, max_retries=3)

        logger.error(f"Scheduled WebDAV generation failed: {e}", exc_info=True)
        raise self.retry(exc=e, countdown=300, max_retries=3)
    finally:
        if redis_client:
            redis_client.close()


ENDED_CHECK_KEY = "webdav_ended_check"


def _when(raw) -> datetime:
    value = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def groups_to_replace(ended_users: list[dict]) -> set[str]:
    """The WebDAV groups whose logins people who just ran out of time knew."""
    from app.services.webdav.constants import webdav_group

    return {webdav_group(_when(u["access_expires_at"]), _when(u["created_at"])) for u in ended_users if u.get("created_at")}


@shared_task(bind=True, name='app.tasks.jobs.webdav_job.replace_ended_groups')
def replace_ended_groups(self):
    """
    Every few minutes: if anyone's access ended since the last run, replace only
    their group's WebDAV logins, so their saved login stops working in VLC etc.
    """
    now = datetime.now(UTC)
    redis_client = redis.from_url(AppConfig.REDIS_URL, decode_responses=True)
    since = redis_client.get(ENDED_CHECK_KEY) or (now - timedelta(minutes=15)).isoformat()
    try:
        from supabase import create_client

        from app.services.supabase_service import SupabaseService
        from app.tasks.utils import run_job_async

        service = SupabaseService(create_client(AppConfig.SUPABASE_URL or "", AppConfig.SUPABASE_KEY or ""))
        groups = groups_to_replace(service.users_access_ended_between(since, now.isoformat()))
        if groups:
            cache_manager = CacheManager(AppConfig.TASK_CACHE_TTL, AppConfig.REDIS_URL)

            async def _replace():
                pikpak_service = PikPakService(AppConfig.PIKPAK_USER or "", AppConfig.PIKPAK_PASS or "")
                try:
                    await pikpak_service.ensure_logged_in()
                    manager = WebDAVManager(pikpak_service=pikpak_service,
                                            ttl_hours=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS,
                                            cache_manager=cache_manager)
                    for group in sorted(groups):
                        await manager.rotate_group(group)
                finally:
                    await pikpak_service.aclose()

            run_job_async(_replace)
            logger.info(f"Replaced WebDAV logins for groups: {sorted(groups)}")
        # Only move the window forward once the work is done, so a failure is retried
        redis_client.set(ENDED_CHECK_KEY, now.isoformat())
        return sorted(groups)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Replacing WebDAV logins after access ended failed: {e}", exc_info=True)
        raise self.retry(exc=e, countdown=300, max_retries=3)
