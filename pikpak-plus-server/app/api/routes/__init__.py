"""API Routes Package"""
import logging

from flask import Blueprint, jsonify, request

from app.api.routes import (
    admin,
    auth,
    files,
    health,
    media,
    progress,
    quota,
    shares,
    sites,
    statistics,
    system,
    tasks,
    webdav,
)

from app.core.rate_limit import over_limit
from app.core.session import AccountStateUnavailable

logger = logging.getLogger(__name__)

# Create combined API blueprint
api_bp = Blueprint('api', __name__)

# Register all route blueprints
api_bp.register_blueprint(auth.bp, url_prefix='/')
api_bp.register_blueprint(files.bp, url_prefix='/')
api_bp.register_blueprint(admin.bp, url_prefix='/admin')
api_bp.register_blueprint(tasks.bp, url_prefix='/')
api_bp.register_blueprint(quota.bp, url_prefix='/')
api_bp.register_blueprint(webdav.bp, url_prefix='/')
api_bp.register_blueprint(shares.bp, url_prefix='/')
api_bp.register_blueprint(media.bp, url_prefix='/')
api_bp.register_blueprint(progress.bp, url_prefix='/')
api_bp.register_blueprint(sites.bp, url_prefix='/')
api_bp.register_blueprint(system.bp, url_prefix='/')
api_bp.register_blueprint(statistics.bp, url_prefix='/')
api_bp.register_blueprint(health.bp, url_prefix='/')

# Paths an outdated app must still reach (health probes, the app-check page)
_VERSION_EXEMPT = ('/health', '/health/live', '/health/ready', '/app-check')


# Far above what the app does (it asks every few seconds while downloads run)
REQUESTS_PER_MINUTE = 300


@api_bp.before_request
def limit_requests():
    """One address may not flood the small server."""
    if request.path.removeprefix('/api').startswith('/health'):
        return None
    return over_limit("all", REQUESTS_PER_MINUTE, 60)


@api_bp.errorhandler(AccountStateUnavailable)
def account_state_unavailable(_e):
    return jsonify({"error": "Service unavailable", "message": "The server can't check your account right now. Please try again in a minute."}), 503


@api_bp.before_request
def refuse_old_app_versions():
    """Answer 426 to app builds below MIN_APP_VERSION_CODE; no header (web, scripts) passes."""
    from app.core.config import AppConfig

    raw = request.headers.get('X-App-Version', '').strip()
    if not AppConfig.MIN_APP_VERSION_CODE or not raw.isdigit():
        return None
    path = request.path.removeprefix('/api').rstrip('/') or '/'
    if path in _VERSION_EXEMPT:
        return None
    if int(raw) < AppConfig.MIN_APP_VERSION_CODE:
        from app.services.app_release import latest

        reply = {"error": "Please update the app", "code": "update_required"}
        update = latest()
        if update:
            reply["update"] = update
        return jsonify(reply), 426
    return None


def init_routes(pikpak_service, supabase_service, cache_manager, scheduler, webdav_manager, redis_client=None):
    """
    Initialize routes with required services

    Args:
        pikpak_service: PikPak service instance
        supabase_service: Supabase service instance  
        cache_manager: Cache manager instance
        scheduler: APScheduler instance
        webdav_manager: WebDAV manager instance
        redis_client: Redis client instance
    """
    logger.info("Initializing API routes with services")

    # Initialize services in the global dependencies module
    from app.api.utils.dependencies import init_dependencies
    init_dependencies(
        pikpak=pikpak_service,
        supabase=supabase_service,
        cache=cache_manager,
        scheduler=scheduler,
        webdav_mgr=webdav_manager,
        redis_cli=redis_client
    )

    logger.info("API routes initialized successfully")


__all__ = ['api_bp', 'init_routes']
