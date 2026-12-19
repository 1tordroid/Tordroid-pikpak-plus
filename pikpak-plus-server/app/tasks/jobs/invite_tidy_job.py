"""Daily tidy-up of finished family invite codes."""

import logging

from celery import shared_task

from app.core.config import AppConfig

logger = logging.getLogger(__name__)

# Finished codes stay visible in Admin > Invites this long before removal
KEEP_FINISHED_DAYS = 30


@shared_task(bind=True, name="app.tasks.jobs.invite_tidy_job.tidy_invite_codes")
def tidy_invite_codes(self):
    """Delete codes that are used up, revoked or past their date.

    Safe: a code that is not in the database is refused at sign-up, so a
    deleted code can never work again.
    """
    try:
        from supabase import create_client

        from app.services.supabase_service import SupabaseService

        service = SupabaseService(create_client(AppConfig.SUPABASE_URL or "", AppConfig.SUPABASE_KEY or ""))
        removed = service.delete_finished_invite_codes(KEEP_FINISHED_DAYS)
        logger.info(f"Invite tidy-up removed {removed} finished codes")
        return removed
    except Exception as e:  # noqa: BLE001
        logger.error(f"Invite tidy-up failed: {e}")
        return 0
