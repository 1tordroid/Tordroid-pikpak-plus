"""File Metadata Routes"""

import logging

from flask import Blueprint, jsonify, request

from app.api.utils.async_helpers import run_async
from app.api.utils.dependencies import get_cache_manager, get_pikpak_service, get_supabase_service
from app.core.auth import get_current_user, require_auth
from app.services.catalog import build_catalog, walk_videos
from app.services.catalog_parts import IMDB_ID, add_counts, next_films, series_parts
from app.services.family_files import ensure_user_folder, file_in_folder, may_open, public_item, storage_usage
from app.services.subtitles import find_subtitles
from app.utils.validators import sanitize_identifier

logger = logging.getLogger(__name__)

bp = Blueprint("files", __name__)


@bp.route("/file/<file_id>", methods=["GET"])
@require_auth
def get_file(file_id: str):
    """Get metadata for a specific file"""

    async def _async_get_file():
        try:
            user_data = get_current_user()
            if not user_data:
                return jsonify({"error": "Authentication required"}), 401

            is_valid, sanitized_id, error_msg = sanitize_identifier(file_id, "file_id")
            if not is_valid:
                return jsonify(
                    {
                        "error": "Invalid identifier",
                        "message": error_msg
                        or "Path traversal or illegal characters detected in identifier",
                    }
                ), 400

            pikpak_service = get_pikpak_service()
            if not pikpak_service:
                return jsonify({"error": "Service unavailable"}), 503

            if not await may_open(pikpak_service, get_supabase_service(), user_data, sanitized_id):
                return jsonify({"error": "Not found", "message": "That file is not in your files"}), 404
            result = await pikpak_service.get_file(sanitized_id)
            return jsonify(result), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to get file {file_id}: {e}")
            return jsonify({"error": "Could not load this file from PikPak. It may have been deleted."}), 500

    return run_async(_async_get_file())


def _my_folder_context():
    """(email, pikpak, supabase) for the signed-in person, or an error response."""
    user_data = get_current_user()
    if not user_data:
        return None, (jsonify({"error": "Authentication required"}), 401)
    pikpak_service = get_pikpak_service()
    supabase_service = get_supabase_service()
    if not pikpak_service or not supabase_service:
        return None, (jsonify({"error": "Service unavailable"}), 503)
    return (user_data["email"], pikpak_service, supabase_service), None


@bp.route("/my-files", methods=["GET"])
@require_auth
def list_my_files():
    """List the signed-in person's own folder, or a folder inside it (?folder=<id>)"""

    async def _async_list():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, pikpak_service, supabase_service = ctx
        try:
            root_id = await ensure_user_folder(pikpak_service, supabase_service, email)
            folder = request.args.get("folder") or root_id
            if folder != root_id:
                ok, folder, msg = sanitize_identifier(folder, "folder")
                if not ok or not await file_in_folder(pikpak_service, folder, root_id):
                    return jsonify({"error": "Not found", "message": "That folder is not in your files"}), 404
            token = request.args.get("page_token") or None
            page = await pikpak_service.list_files(size=200, parent_id=folder, next_page_token=token)
            items = [public_item(f) for f in page.get("files", [])]
            return jsonify(
                {
                    "folder": folder,
                    "is_root": folder == root_id,
                    "items": items,
                    "next_page_token": page.get("next_page_token") or None,
                }
            ), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to list files for {email}: {e}")
            return jsonify({"error": "Failed to load your files"}), 500

    return run_async(_async_list())


async def _my_catalog(ctx, fresh: bool = False) -> dict:
    """The person's catalogue from a short per-person cache: Home opens often and the folder walk costs PikPak calls"""
    email, pikpak_service, supabase_service = ctx
    cache = get_cache_manager()
    key = f"catalog:{email}"
    cached = cache.get(key) if cache and not fresh else None
    if cached is not None:
        return cached
    root_id = await ensure_user_folder(pikpak_service, supabase_service, email)
    files = await walk_videos(pikpak_service, root_id)
    result, complete = await build_catalog(files, cache)
    if cache and complete:
        cache.set(key, result, ttl=300)
    return result


@bp.route("/catalog", methods=["GET"])
@require_auth
def get_catalog():
    """The person's own videos as movies and shows with Cinemeta posters (?fresh=1 looks through the folder again)"""

    async def _async_catalog():
        ctx, err = _my_folder_context()
        if err:
            return err
        try:
            catalog = await _my_catalog(ctx, fresh=request.args.get("fresh") == "1")
            return jsonify(add_counts(catalog, get_cache_manager(), ctx[2].list_progress(ctx[0], 1000))), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to build the catalogue for {ctx[0]}: {e}")
            return jsonify({"error": "Failed to load your files"}), 500

    return run_async(_async_catalog())


@bp.route("/catalog/series/<imdb_id>", methods=["GET"])
@require_auth
def get_catalog_series(imdb_id: str):
    """All episodes of a show the person has: have, missing or upcoming, and watched"""

    async def _async_series():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, _, supabase_service = ctx
        if not IMDB_ID.fullmatch(imdb_id):
            return jsonify({"error": "Invalid identifier", "message": "Not an IMDb id"}), 400
        try:
            result = await series_parts(imdb_id, await _my_catalog(ctx), email, supabase_service, get_cache_manager())
            if result is None:
                return jsonify({"error": "Not found", "message": "That show is not in your files"}), 404
            return jsonify(result), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to load the episodes of {imdb_id} for {email}: {e}")
            return jsonify({"error": "Failed to load the episodes"}), 500

    return run_async(_async_series())


@bp.route("/catalog/movie/<imdb_id>/next", methods=["GET"])
@require_auth
def get_catalog_next_films(imdb_id: str):
    """Other films of the same series, and which of them the person has"""

    async def _async_next():
        ctx, err = _my_folder_context()
        if err:
            return err
        if not IMDB_ID.fullmatch(imdb_id):
            return jsonify({"error": "Invalid identifier", "message": "Not an IMDb id"}), 400
        try:
            return jsonify(await next_films(imdb_id, await _my_catalog(ctx), get_cache_manager())), 200
        except Exception as e:  # noqa: BLE001
            logger.warning(f"No film series for {imdb_id}: {e!r}")
            return jsonify({"series": None, "films": []}), 200

    return run_async(_async_next())


@bp.route("/subtitles/<file_id>", methods=["GET"])
@require_auth
def get_subtitles(file_id: str):
    """Subtitles for one of the person's own videos, from the OpenSubtitles Stremio add-on"""

    async def _async_subtitles():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, pikpak_service, supabase_service = ctx
        ok, clean_id, msg = sanitize_identifier(file_id, "file_id")
        if not ok:
            return jsonify({"error": "Invalid identifier", "message": msg}), 400
        try:
            root_id = await ensure_user_folder(pikpak_service, supabase_service, email)
            info = await file_in_folder(pikpak_service, clean_id, root_id)
            if not info:
                return jsonify({"error": "Not found", "message": "That file is not in your files"}), 404
            return jsonify(await find_subtitles(pikpak_service, get_cache_manager(), info, root_id)), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to find subtitles for {file_id} ({email}): {e}")
            return jsonify({"error": "Failed to find subtitles"}), 500

    return run_async(_async_subtitles())


@bp.route("/my-files/<file_id>", methods=["DELETE"])
@require_auth
def delete_my_file(file_id: str):
    """Move one of the person's own files or folders to the PikPak trash"""

    async def _async_delete():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, pikpak_service, supabase_service = ctx
        ok, clean_id, msg = sanitize_identifier(file_id, "file_id")
        if not ok:
            return jsonify({"error": "Invalid identifier", "message": msg}), 400
        try:
            root_id = await ensure_user_folder(pikpak_service, supabase_service, email)
            # Only things inside the person's folder; never the folder itself
            if clean_id == root_id or not await file_in_folder(pikpak_service, clean_id, root_id):
                return jsonify({"error": "Not found", "message": "That file is not in your files"}), 404
            await pikpak_service.delete_to_trash([clean_id])
            _files_changed(email)
            logger.info(f"{email} moved {clean_id} to trash")
            return jsonify({"success": True}), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to delete {file_id} for {email}: {e}")
            return jsonify({"error": "Failed to delete the file"}), 500

    return run_async(_async_delete())


def _files_changed(email: str) -> None:
    """The next Home and Storage show it at once instead of after the cache runs out"""
    cache = get_cache_manager()
    if cache:
        cache.forget(f"catalog:{email}", f"usage:{email}")


@bp.route("/my-files/<file_id>/restore", methods=["POST"])
@require_auth
def restore_my_file(file_id: str):
    """Undo a delete: bring one of the person's own files or folders back from the trash"""

    async def _async_restore():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, pikpak_service, supabase_service = ctx
        ok, clean_id, msg = sanitize_identifier(file_id, "file_id")
        if not ok:
            return jsonify({"error": "Invalid identifier", "message": msg}), 400
        try:
            root_id = await ensure_user_folder(pikpak_service, supabase_service, email)
            parent = await pikpak_service.trashed_from(clean_id)
            if not parent or not (parent == root_id or await file_in_folder(pikpak_service, parent, root_id)):
                return jsonify({"error": "Not found", "message": "That file is not in your trash"}), 404
            await pikpak_service.untrash([clean_id])
            _files_changed(email)
            return jsonify({"success": True}), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to restore {file_id} for {email}: {e}")
            return jsonify({"error": "Could not bring it back. It is still in the PikPak trash."}), 500

    return run_async(_async_restore())


@bp.route("/usage", methods=["GET"])
@require_auth
def get_usage():
    """How much the person's own files take; the admin also sees every family folder"""

    async def _async_usage():
        ctx, err = _my_folder_context()
        if err:
            return err
        email, pikpak_service, supabase_service = ctx
        cache, key = get_cache_manager(), f"usage:{email}"
        try:
            result = cache.get(key) if cache else None
            if result is None:
                everyone = bool(get_current_user().get("is_admin"))
                result = await storage_usage(pikpak_service, supabase_service, email, everyone)
                if cache:
                    cache.set(key, result, ttl=600)
            return jsonify(result), 200
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to add up the storage for {email}: {e}")
            return jsonify({"error": "Could not add up the storage"}), 500

    return run_async(_async_usage())
