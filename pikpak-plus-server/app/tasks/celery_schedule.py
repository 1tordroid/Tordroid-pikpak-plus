from datetime import timedelta

from celery.schedules import crontab

from app.core.config import AppConfig

# Define the schedule for periodic tasks
beat_schedule = {
    'task-status-update': {
        'task': 'app.tasks.jobs.task_status_job.scheduled_task_status_update',
        'schedule': crontab(minute=f'*/{AppConfig.TASK_STATUS_UPDATE_INTERVAL_MINUTES}'),
        'kwargs': {'source': 'scheduled'}
    },
    # No 'cleanup-job': it permanently deleted every portal download each day.
    # Family downloads now stay in each person's folder until they delete them.
    'invite-tidy': {
        'task': 'app.tasks.jobs.invite_tidy_job.tidy_invite_codes',
        'schedule': crontab(hour=3, minute=0),
    },
    'torrent-sites': {
        'task': 'app.tasks.jobs.sites_job.check_sites',
        'schedule': crontab(hour='4,16', minute=20),
    },
    'webdav-ended-groups': {
        'task': 'app.tasks.jobs.webdav_job.replace_ended_groups',
        'schedule': timedelta(minutes=5),
    },
    'webdav-generation': {
        'task': 'app.tasks.jobs.webdav_job.scheduled_webdav_generation',
        'schedule': timedelta(hours=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS),
    },
    'statistics-collection': {
        'task': 'app.tasks.jobs.statistics_job.collect_daily_statistics',
        # Run every hour to ensure daily stats are collected
        'schedule': crontab(minute=0),
    },
    'scheduler-heartbeat': {
        'task': 'app.tasks.jobs.heartbeat_job.scheduler_heartbeat',
        'schedule': crontab(minute='*'),  # Run every minute
    },
}
