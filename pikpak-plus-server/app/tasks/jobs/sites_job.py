"""Twice a day: have any torrent sites moved?"""
import logging

from celery import shared_task

from app.core.config import AppConfig
from app.utils.common import CacheManager

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.jobs.sites_job.check_sites")
def check_sites():
    from app.services.torrent_sites import check_all

    moved = check_all(CacheManager(AppConfig.TASK_CACHE_TTL, AppConfig.REDIS_URL))
    logger.info(f"Torrent site check done, moved: {moved or 'none'}")
    return moved
