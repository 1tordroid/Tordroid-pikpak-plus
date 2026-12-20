"""Torrent site addresses for the app's search"""
from flask import Blueprint, jsonify

from app.api.utils.dependencies import get_cache_manager
from app.core.auth import require_auth
from app.services.torrent_sites import current

bp = Blueprint("sites", __name__)


@bp.route("/sites", methods=["GET"])
@require_auth
def get_sites():
    """Where each torrent site lives now; the app falls back to its built-in list"""
    return jsonify(current(get_cache_manager()))
