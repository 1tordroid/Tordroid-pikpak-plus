"""Small fixed-window rate limits for the sign-in endpoints, kept in Redis."""

import logging
from functools import wraps

from flask import jsonify, request

logger = logging.getLogger(__name__)


def client_ip() -> str:
    # shortcut: trusts CF-Connecting-IP / X-Forwarded-For because the server is
    # reachable only through the Cloudflare Tunnel; if a port is ever opened
    # to the internet, these headers can be forged and this must change.
    cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
    if cf_ip:
        return cf_ip
    xff = request.headers.get("X-Forwarded-For", "")
    first = xff.split(",")[0].strip()
    return first or request.remote_addr or "unknown"


def over_limit(name: str, limit: int, window_seconds: int):
    """Count this request; the 429 answer once its address is above `limit` per window, else None.

    Fails open (allows the request) if Redis is unavailable, so a Redis
    outage cannot lock the family out.
    """
    from app.api.utils.dependencies import get_redis_client

    redis_client = get_redis_client()
    if redis_client is None:
        return None
    key = f"ratelimit:{name}:{client_ip()}"
    try:
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, window_seconds)
        if count <= limit:
            return None
        retry = redis_client.ttl(key)
        if int(retry) < 0:  # a lost expiry must not shut an address out for good
            redis_client.expire(key, window_seconds)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Rate limit check skipped ({name}): {e}")
        return None
    response = jsonify(
        {
            "error": "Too many attempts",
            "message": "Too many attempts. Please wait a few minutes and try again.",
        }
    )
    response.headers["Retry-After"] = str(max(int(retry), 1))
    return response, 429


def rate_limit(name: str, limit: int, window_seconds: int):
    """Allow `limit` requests per client IP per window; then answer 429."""

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            return over_limit(name, limit, window_seconds) or f(*args, **kwargs)

        return wrapper

    return decorator
