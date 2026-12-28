"""Per-person folders in the shared PikPak drive.

Every family member gets `<FAMILY_FOLDER_NAME>/<name>-<tag>/`. Their downloads
go there, and the app only lists or deletes files inside it. (WebDAV logins
still see the whole drive, read-only: PikPak cannot limit them to a folder.)
"""

import asyncio
import hashlib
import logging
import re
from typing import Any

from app.core.config import AppConfig

logger = logging.getLogger(__name__)

FOLDER_KIND = "drive#folder"
# Deepest a file can sit below a person's folder and still be found as theirs
MAX_DEPTH = 12


def folder_label(email: str) -> str:
    """Readable, unique folder name: the email's first part plus a short tag."""
    local = email.split("@", 1)[0]
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", local).strip("-.")[:40] or "member"
    tag = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:4]
    return f"{clean}-{tag}"


async def _find_or_create_folder(pikpak, name: str, parent_id: str) -> str:
    token = None
    while True:
        page = await pikpak.list_files(size=500, parent_id=parent_id, next_page_token=token, kind="folder")
        for item in page.get("files", []):
            if item.get("name") == name and item.get("kind") == FOLDER_KIND:
                return item["id"]
        token = page.get("next_page_token")
        if not token:
            break
    created = await pikpak.create_folder(name=name, parent_id=parent_id or None)
    folder = created.get("file", created)
    return folder["id"]


async def ensure_user_folder(pikpak, supabase, email: str) -> str:
    """Return the person's folder id, creating the folders on first use."""
    user = supabase.get_user_by_email(email) or {}
    if user.get("pikpak_folder_id"):
        return user["pikpak_folder_id"]
    root_id = await _find_or_create_folder(pikpak, AppConfig.FAMILY_FOLDER_NAME, "")
    folder_id = await _find_or_create_folder(pikpak, folder_label(email), root_id)
    supabase.set_user_folder_id(email, folder_id)
    logger.info(f"Folder ready for {email}: {folder_id}")
    return folder_id


async def file_in_folder(pikpak, file_id: str, folder_id: str) -> dict[str, Any] | None:
    """The file's details if it sits somewhere inside folder_id, else None."""
    info = await pikpak.get_file(file_id, raw=True)
    current = info
    for _ in range(MAX_DEPTH):
        parent = current.get("parent_id")
        if not parent:
            return None
        if parent == folder_id:
            return info
        current = await pikpak.get_file(parent, raw=True)
    return None


async def folder_usage(pikpak, folder_id: str, gate: asyncio.Semaphore, depth: int = 0) -> dict[str, int]:
    """Bytes and number of files under folder_id."""
    total, token, folders = {"bytes": 0, "files": 0}, None, []
    while True:
        async with gate:  # only around the call: a parent never holds a place its children wait for
            page = await pikpak.list_files(size=500, parent_id=folder_id, next_page_token=token)
        for item in page.get("files", []):
            if item.get("kind") == FOLDER_KIND:
                folders.append(item["id"])
            else:
                total["bytes"] += int(item.get("size") or 0)
                total["files"] += 1
        token = page.get("next_page_token")
        if not token:
            break
    if depth < MAX_DEPTH:
        for part in await asyncio.gather(*(folder_usage(pikpak, f, gate, depth + 1) for f in folders)):
            total["bytes"] += part["bytes"]
            total["files"] += part["files"]
    return total


async def storage_usage(pikpak, supabase, email: str, everyone: bool) -> dict[str, Any]:
    """What the person's folder holds and, for the admin, what every family folder holds (biggest first)."""
    gate = asyncio.Semaphore(4)
    root_id = await ensure_user_folder(pikpak, supabase, email)
    if not everyone:
        return {"mine": await folder_usage(pikpak, root_id, gate), "people": []}
    family_id = (await pikpak.get_file(root_id, raw=True))["parent_id"]
    page = await pikpak.list_files(size=500, parent_id=family_id, kind="folder")
    folders = [f for f in page.get("files", []) if f.get("kind") == FOLDER_KIND]
    used = await asyncio.gather(*(folder_usage(pikpak, f["id"], gate) for f in folders))
    emails = {folder_label(u["email"]): u["email"] for u in supabase.get_users_list(0, 500)["data"]}
    people = [{"name": emails.get(f["name"], f["name"]), **u} for f, u in zip(folders, used, strict=True)]
    mine = next((u for f, u in zip(folders, used, strict=True) if f["id"] == root_id), {"bytes": 0, "files": 0})
    return {"mine": mine, "people": sorted(people, key=lambda p: -p["bytes"])}


async def lacks_space(pikpak, cache, size: Any) -> bool:
    """True only when PikPak itself says that size bytes do not fit; not knowing never stops anybody."""
    if not isinstance(size, int) or size <= 0:
        return False

    def too_big(storage: Any) -> bool:
        quota = (storage or {}).get("quota") or {}
        limit, usage = int(quota.get("limit") or 0), int(quota.get("usage") or 0)
        return limit > 0 and size > limit - usage

    try:
        known = cache.get("quota_info") if cache else None
        if known and not too_big(known.get("storage")):
            return False
        # The kept numbers can be hours old and somebody may have deleted files since
        return too_big(await pikpak.get_quota_info())
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Free space not known: {e}")
        return False


async def may_open(pikpak, supabase, user: dict[str, Any], file_id: str) -> bool:
    """Whether this file is the person's own: in their folder, or the result of a link they added."""
    from app.api.utils.dependencies import get_redis_client

    if user.get("is_admin"):
        return True
    email = user["email"]
    key = f"own:{email}:{file_id}"
    redis_client = get_redis_client()
    try:
        if redis_client and redis_client.get(key):
            return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Ownership cache unavailable: {e}")
    root_id = await ensure_user_folder(pikpak, supabase, email)
    own = file_id == root_id or await file_in_folder(pikpak, file_id, root_id) is not None
    if not own:
        # Downloads from before personal folders lie elsewhere in the drive
        rows = supabase.get_user_tasks(email, 0, 500).get("data") or []
        own = any((row.get("data") or {}).get("file_id") == file_id for row in rows)
    if own and redis_client:
        try:
            redis_client.setex(key, 3600, "1")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Ownership cache unavailable: {e}")
    return own


def public_item(item: dict[str, Any]) -> dict[str, Any]:
    """Only the fields the app shows."""
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "kind": "folder" if item.get("kind") == FOLDER_KIND else "file",
        "size": int(item.get("size") or 0),
        "mime_type": item.get("mime_type"),
        "created_time": item.get("created_time"),
        "thumbnail": item.get("thumbnail_link"),
    }
