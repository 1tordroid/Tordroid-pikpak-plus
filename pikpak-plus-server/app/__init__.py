"""Application Factory"""

import json
import logging
import os
import re
import threading
import uuid
from contextvars import ContextVar

import redis
from flask import Flask, g, request
from flask_compress import Compress
from flask_cors import CORS
from supabase import create_client

from app.api.routes import api_bp, init_routes
from app.celery_app import celery_app
from app.core.config import AppConfig
from app.services import PikPakService, SupabaseService, WebDAVManager
from app.services.user_service import UserService
from app.utils.common import CacheManager

__all__ = ["celery_app", "correlation_id", "create_app"]

# Context variable for correlation ID
correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")


# An address, also as it looks inside a URL (%40, %2540) or in JSON
EMAIL = re.compile(r"""[^\s@"<>(),;:/=|\[\]{}]{1,64}(?:@|%(?:25)*40|\\u0040)[^\s@"'<>(),;:/|\[\]{}?&]+""")
_plain_record = logging.LogRecord


def _record_without_addresses(*args, **kwargs):
    """Every handler gets its records from here, also the ones Celery and gunicorn set up"""
    record = _plain_record(*args, **kwargs)
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 - a wrong format string is reported by the handler
        return record
    clean = EMAIL.sub("[user]", message)
    if clean != message:
        record.msg, record.args = clean, None
    if record.exc_info and record.exc_info[0]:
        # Formatters reuse exc_text instead of writing the traceback again
        record.exc_text = EMAIL.sub("[user]", logging.Formatter().formatException(record.exc_info))
    return record


logging.setLogRecordFactory(_record_without_addresses)


class StructuredLogger(logging.Formatter):
    def format(self, record):
        log_data = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        if record.exc_text:
            log_data["exception"] = record.exc_text

        return json.dumps(log_data)


# Configure Logging with environment-based level
log_level = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, log_level, logging.INFO), format="%(message)s"
)
# Apply structured logging
root_logger = logging.getLogger()
for handler in root_logger.handlers:
    handler.setFormatter(StructuredLogger())

logger = logging.getLogger(__name__)

# Reduce verbosity of third-party loggers
# httpx: Only log warnings and errors, not every HTTP request
logging.getLogger("httpx").setLevel(logging.WARNING)

# APScheduler: Reduce noise from scheduler
apscheduler_logger = logging.getLogger("apscheduler")
apscheduler_logger.setLevel(logging.WARNING)

# Reduce werkzeug (Flask) access logs
logging.getLogger("werkzeug").setLevel(logging.WARNING)

# Reduce WebDAV debug noise
logging.getLogger("app.api.routes.webdav").setLevel(logging.INFO)
logging.getLogger("app.services.webdav").setLevel(logging.INFO)

# Filter duplicate worker startup logs - only log from primary worker
_worker_initialized = threading.Event()


def _filter_duplicate_logs():
    """Filter startup logs from non-primary workers"""
    worker_id = os.getenv("WORKER_ID", "0")
    if worker_id != "0":
        # Suppress INFO logs for non-primary workers during initialization
        logging.getLogger("app").setLevel(logging.WARNING)


def create_app():
    """Create and configure the Flask application"""
    # Filter duplicate logs from non-primary workers
    _filter_duplicate_logs()

    app = Flask(__name__)
    app.config.from_object(AppConfig())
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024  # requests are small JSON
    allowed_origins = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5000",
        "http://127.0.0.1:5000",
    ]
    if AppConfig.FRONTEND_URL and AppConfig.FRONTEND_URL not in allowed_origins:
        allowed_origins.append(AppConfig.FRONTEND_URL)

    CORS(
        app,
        supports_credentials=True,
        origins=allowed_origins,
    )
    Compress(app)  # Enable gzip compression for responses

    # Initialize Redis client with connection pooling
    try:
        redis_pool = redis.ConnectionPool.from_url(
            AppConfig.REDIS_URL, decode_responses=True, max_connections=50
        )
        redis_client = redis.Redis(connection_pool=redis_pool)
        logger.info("Redis client initialized with connection pool")
    except Exception as e:  # noqa: BLE001
        logger.error(f"Failed to initialize Redis: {e}")
        redis_client = None

    # Initialize cache manager
    cache_manager = CacheManager(AppConfig.TASK_CACHE_TTL, AppConfig.REDIS_URL)

    # Initialize Supabase client
    supabase_url = AppConfig.SUPABASE_URL or ""
    supabase_key = AppConfig.SUPABASE_KEY or ""
    supabase_client = create_client(supabase_url, supabase_key)
    logger.info("Supabase client initialized successfully")

    # Initialize Supabase service
    supabase_service = SupabaseService(supabase_client)

    # Bootstrap Admin User
    try:
        user_service = UserService(supabase_service)
        user_service.bootstrap_admin_user()
    except Exception as e:  # noqa: BLE001
        logger.error(f"Failed to bootstrap admin user: {e}")

    # Initialize PikPak service
    pikpak_user = AppConfig.PIKPAK_USER or ""
    pikpak_pass = AppConfig.PIKPAK_PASS or ""
    pikpak_service = PikPakService(pikpak_user, pikpak_pass)
    logger.info("PikPak client initialized successfully")

    # Initialize WebDAV manager
    webdav_manager = None
    try:
        webdav_manager = WebDAVManager(
            pikpak_service,
            ttl_hours=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS,
            cache_manager=cache_manager,
        )
        logger.info("WebDAV manager initialized")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"WebDAV manager initialization failed: {e}")

    # Initialize routes with services
    init_routes(
        pikpak_service,
        supabase_service,
        cache_manager,
        None,
        webdav_manager,
        redis_client,
    )

    # Register blueprints (both at root and /api for client/proxy compatibility)
    app.register_blueprint(api_bp, url_prefix="/")
    app.register_blueprint(api_bp, url_prefix="/api", name="api_prefix")

    # Rate Limiter disabled
    # Limiter(
    #     app=app,
    #     key_func=get_remote_address,
    #     storage_uri=AppConfig.REDIS_URL,
    #     default_limits=["2000 per day", "500 per hour"]
    # )

    # Middleware to set correlation ID
    @app.before_request
    def set_correlation_id():
        cid = request.headers.get("X-Correlation-ID", str(uuid.uuid4()))
        correlation_id.set(cid)
        g.correlation_id = cid

    return app
