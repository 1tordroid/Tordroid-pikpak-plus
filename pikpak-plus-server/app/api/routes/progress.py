"""Watch position per person: where each family member stopped in each video."""

import logging

from flask import Blueprint, jsonify, request

from app.api.utils.dependencies import get_supabase_service
from app.core.auth import get_current_user, require_auth
from app.utils.validators import get_json_body, sanitize_identifier

logger = logging.getLogger(__name__)

bp = Blueprint("progress", __name__)


@bp.route("/progress", methods=["GET"])
@require_auth
def recent_progress():
    """The person's recently watched videos, newest first (Continue watching)"""
    email = get_current_user()["email"]
    try:
        limit = max(1, min(int(request.args.get("limit", 20)), 50))
    except ValueError:
        limit = 20
    try:
        return jsonify({"items": get_supabase_service().list_progress(email, limit)}), 200
    except Exception as e:  # noqa: BLE001
        logger.error(f"Failed to load progress for {email}: {e}")
        return jsonify({"error": "Failed to load watch history"}), 500


@bp.route("/progress/<file_id>", methods=["GET", "PUT", "DELETE"])
@require_auth
def file_progress(file_id: str):
    """Read, save or forget where the person stopped in one video

    PUT body: {"position_ms": int, "duration_ms": int, "title": str}
    """
    email = get_current_user()["email"]
    ok, file_id, msg = sanitize_identifier(file_id, "file_id")
    if not ok:
        return jsonify({"error": "Invalid identifier", "message": msg}), 400
    service = get_supabase_service()
    try:
        if request.method == "GET":
            return jsonify({"progress": service.get_progress(email, file_id)}), 200
        if request.method == "DELETE":
            service.delete_progress(email, file_id)
            return jsonify({"success": True}), 200

        data, err = get_json_body(request)
        if err:
            return err[0], err[1]
        position, duration = data.get("position_ms"), data.get("duration_ms")
        for value in (position, duration):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 7 * 24 * 3600 * 1000:
                return jsonify({"error": "Bad Request", "message": "position_ms and duration_ms must be whole milliseconds"}), 400
        title = data.get("title") if isinstance(data.get("title"), str) else ""
        service.save_progress(email, file_id, position, duration, title.strip()[:200])
        return jsonify({"success": True}), 200
    except Exception as e:  # noqa: BLE001
        logger.error(f"Progress {request.method} failed for {email}: {e}")
        return jsonify({"error": "Failed to save watch position"}), 500
