"""WebDAV Client Manager"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import AppConfig
from app.utils.time_utils import normalize_utc_iso, to_utc_iso

from .constants import PERMANENT_LOGINS, PLANET_EMOJIS, PLANET_NAMES, WEBDAV_GROUPS

logger = logging.getLogger(__name__)


class ClientManager:
    """Manages WebDAV client lifecycle"""

    def __init__(
        self, pikpak_service, traffic_checker, ttl_hours: int = 24, cache_manager=None
    ):
        self.pikpak_service = pikpak_service
        self.traffic_checker = traffic_checker
        self.ttl_hours = ttl_hours
        self.cache_manager = cache_manager
        self.active_clients: list[dict[str, Any]] = []
        self.creation_timestamp: datetime | None = None

    def is_client_refresh_needed(self) -> bool:
        """
        Check if WebDAV clients need to be refreshed based on TTL

        Returns:
            bool: True if clients need to be refreshed, False otherwise
        """
        if self.creation_timestamp is None:
            # No clients have been created yet
            return True

        # Check if the time since creation exceeds the TTL (in hours)
        elapsed_time = datetime.now(UTC) - self.creation_timestamp
        return elapsed_time.total_seconds() > (self.ttl_hours * 3600)

    async def create_daily_webdav_clients(self) -> dict[str, Any]:
        """
        Create the 10 WebDAV logins (all groups), delete old ones

        Returns:
            dict: Result with created clients or error message
        """
        try:
            # Check if downstream traffic is available
            if not await self.traffic_checker.is_downstream_traffic_available():
                logger.warning(
                    "Downstream traffic exhausted, skipping WebDAV client creation"
                )
                return {
                    "success": False,
                    "message": "Downstream traffic quota exhausted",
                    "clients": [],
                }

            # Clean up old clients first (permanent ones are kept)
            await self.cleanup_expired_clients()
            kept = await self._permanent_apps()

            created_clients = []
            server_url = "https://dav.mypikpak.com"

            for planet_name in PLANET_NAMES:
                if planet_name in kept:
                    created_clients.append(self._client_from_app(planet_name, kept[planet_name], server_url))
                    continue
                client_info = await self._create_client(planet_name, server_url)
                if client_info:
                    created_clients.append(client_info)

            # Store active clients and timestamp
            self.active_clients = created_clients
            self.creation_timestamp = datetime.now(UTC)

            # Cache the active clients in Redis as well for immediate access
            if self.cache_manager:
                cache_key = "webdav_active_clients"
                webdav_result = {
                    "available": True,
                    "message": f"Created {len(created_clients)} WebDAV clients",
                    "clients": created_clients,
                }
                # Cache for the duration specified in WEBDAV_GENERATION_INTERVAL_HOURS (24 hours)
                webdav_cache_ttl_seconds = (
                    AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS * 3600
                )
                self.cache_manager.set(
                    cache_key, webdav_result, ttl=webdav_cache_ttl_seconds
                )
                logger.info(
                    f"Caching WebDAV clients for {AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS} hours ({webdav_cache_ttl_seconds} seconds) matching WEBDAV_GENERATION_INTERVAL_HOURS"
                )

            logger.info(f"Successfully created {len(created_clients)} WebDAV clients")

            return {
                "success": True,
                "message": f"Created {len(created_clients)} WebDAV clients",
                "clients": created_clients,
            }

        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to create daily WebDAV clients: {e}")
            return {"success": False, "message": f"Error: {e!s}", "clients": []}

    async def _create_client(self, planet_name: str, server_url: str = "https://dav.mypikpak.com") -> dict[str, Any] | None:
        """Create one read-only WebDAV login; None if PikPak refused or it could not be made read-only."""
        try:
            result = await self.pikpak_service.create_webdav_application(planet_name)
            username = result.get("username", "")
            password = result.get("password", "")

            # Clients must be read-only; never hand out a writable one
            try:
                read_only_result = await self.pikpak_service.modify_webdav_application(
                    username, password, {"read_only": True}
                )
                logger.info(f"Set WebDAV client {planet_name} as read-only: {read_only_result}")
            except Exception as e:  # noqa: BLE001
                logger.error(f"Failed to set read-only for {planet_name}, deleting client: {e}")
                try:
                    await self.pikpak_service.delete_webdav_application(username, password)
                except Exception as delete_error:  # noqa: BLE001
                    logger.error(f"Failed to delete writable WebDAV client {planet_name}: {delete_error}")
                return None

            created_at = datetime.now(UTC)
            expires_at = created_at + timedelta(hours=self.ttl_hours)
            logger.info(f"Created WebDAV client: {planet_name}")
            return {
                "planetName": planet_name,
                "planetEmoji": PLANET_EMOJIS.get(planet_name, "🪐"),
                "username": username,
                "password": password,
                "serverUrl": server_url,
                "createdAt": to_utc_iso(created_at),
                "expiresAt": to_utc_iso(expires_at),
                "ttlHours": self.ttl_hours,
                "readOnly": True,
            }
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to create WebDAV client for {planet_name}: {e}")
            return None

    async def _permanent_apps(self) -> dict[str, dict[str, Any]]:
        """Permanent logins that still exist at PikPak, by name."""
        result = await self.pikpak_service.get_webdav_applications()
        return {a.get("application_name"): a for a in result.get("applications", [])
                if a.get("application_name") in PERMANENT_LOGINS and a.get("username") and a.get("password")}

    def _client_from_app(self, planet_name: str, app: dict[str, Any], server_url: str) -> dict[str, Any]:
        return {
            "planetName": planet_name,
            "planetEmoji": PLANET_EMOJIS.get(planet_name, "🪐"),
            "username": app["username"],
            "password": app["password"],
            "serverUrl": server_url,
            "createdAt": normalize_utc_iso(app.get("created_at")) if app.get("created_at") else to_utc_iso(datetime.now(UTC)),
            "expiresAt": None,
            "ttlHours": None,
            "readOnly": True,
            "permanent": True,
        }

    async def rotate_group(self, group: str) -> int:
        """
        Replace only one group's logins (used when a member of that group runs out of time).
        Other groups keep theirs. Returns how many new logins were made.
        """
        names = [n for n in WEBDAV_GROUPS[group] if n not in PERMANENT_LOGINS]
        if not names:
            return 0
        current = (self._get_cached_clients() or {}).get("clients", [])
        if not current:
            # We no longer know the old logins, so replace them all (PikPak allows only 10)
            result = await self.create_daily_webdav_clients()
            return len(result.get("clients", []))
        for client in current:
            if client.get("planetName") in names and client.get("username") and client.get("password"):
                try:
                    await self.pikpak_service.delete_webdav_application(client["username"], client["password"])
                except Exception as e:  # noqa: BLE001
                    logger.error(f"Failed to delete WebDAV client {client.get('planetName')}: {e}")
        kept = [c for c in current if c.get("planetName") not in names]
        fresh = [c for c in [await self._create_client(n) for n in names] if c]
        self.active_clients = sorted(kept + fresh, key=lambda c: PLANET_NAMES.index(c["planetName"]) if c.get("planetName") in PLANET_NAMES else 99)
        if self.cache_manager:
            self.cache_manager.set(
                "webdav_active_clients",
                {"available": True, "message": f"{len(self.active_clients)} active clients", "clients": self.active_clients},
                ttl=AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS * 3600,
            )
        logger.info(f"Replaced WebDAV group {group}: {len(fresh)} new logins")
        return len(fresh)

    async def cleanup_expired_clients(self) -> int:
        """
        Delete all existing WebDAV clients (cleanup before creating new ones)
        This method is called by the scheduled job to refresh the clients every 24 hours
        or when traffic quota is available for new clients.

        Returns:
            int: Number of clients deleted
        """
        try:
            # Get current WebDAV applications
            result = await self.pikpak_service.get_webdav_applications()
            applications = result.get("applications", [])

            deleted_count = 0

            for app in applications:
                if app.get("application_name") in PERMANENT_LOGINS:
                    continue
                try:
                    username = app.get("username", "")
                    password = app.get("password", "")

                    if username and password:
                        await self.pikpak_service.delete_webdav_application(
                            username, password
                        )
                        deleted_count += 1
                        logger.info(f"Deleted WebDAV client: {username}")

                except Exception as e:  # noqa: BLE001
                    logger.error(f"Failed to delete WebDAV client {username}: {e}")
                    continue

            logger.info(f"Cleaned up {deleted_count} WebDAV clients (daily refresh)")

            # Clear the cache since clients have been deleted
            if self.cache_manager:
                cache_key = "webdav_active_clients"
                # Use TTL of 0 to effectively delete the key
                self.cache_manager.set(
                    cache_key,
                    {
                        "available": True,
                        "message": "No WebDAV clients currently active. They will be created on the next scheduled run.",
                        "clients": [],
                    },
                    ttl=1,
                )  # Expire immediately
                logger.info("Cleared WebDAV clients cache after cleanup")

            return deleted_count

        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to cleanup WebDAV clients: {e}")
            return 0

    def _get_cached_clients(self) -> dict[str, Any] | None:
        """
        Get existing WebDAV clients from cache or memory.
        """
        cache_key = "webdav_active_clients"
        cached_result = None

        logger.debug(f"Cache manager exists: {self.cache_manager is not None}")

        if self.cache_manager:
            cached_result = self.cache_manager.get(cache_key)
            if cached_result is not None:
                client_count = len(cached_result.get("clients", []))
                logger.debug(
                    f"Cache hit for active WebDAV clients ({client_count} clients)"
                )

        # If not in cache, check memory
        if cached_result is None and self.active_clients:
            logger.debug(f"Found {len(self.active_clients)} clients in memory")
            cached_result = {
                "available": True,
                "message": f"{len(self.active_clients)} active clients",
                "clients": self.active_clients,
            }
            # Cache it for future requests
            if self.cache_manager:
                webdav_cache_ttl_seconds = (
                    AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS * 3600
                )
                self.cache_manager.set(
                    cache_key, cached_result, ttl=webdav_cache_ttl_seconds
                )
                logger.debug(
                    f"Cached clients from memory for {AppConfig.WEBDAV_GENERATION_INTERVAL_HOURS} hours ({webdav_cache_ttl_seconds} seconds)"
                )

        return cached_result

    async def _resolve_client_availability(
        self, cached_result: dict[str, Any] | None, traffic_available: bool
    ) -> dict[str, Any]:
        """
        Resolve client availability based on cache and traffic status.
        Creates new clients if necessary.
        """
        # If we have clients (from cache or memory)
        if cached_result and cached_result.get("clients"):
            logger.debug(
                f"Returning {len(cached_result['clients'])} clients from cache/memory"
            )
            # Update availability based on traffic status
            if not traffic_available:
                # Traffic exhausted but clients exist - show them with warning
                logger.debug(
                    "Traffic exhausted but returning existing clients with warning"
                )
                return {
                    "available": False,
                    "message": "Downstream traffic quota exhausted. WebDAV clients exist but cannot be used until traffic is available.",
                    "clients": cached_result["clients"],
                }
            else:
                # Traffic available and clients exist - all good
                return {
                    "available": True,
                    "message": cached_result.get(
                        "message", f"{len(cached_result['clients'])} active clients"
                    ),
                    "clients": cached_result["clients"],
                }

        # No clients exist
        logger.debug("No clients found in cache or memory")
        if not traffic_available:
            # No traffic and no clients
            logger.debug("No traffic available and no clients - returning empty result")
            return {
                "available": False,
                "message": "Downstream traffic quota exhausted. No WebDAV clients available.",
                "clients": [],
            }
        else:
            # Traffic available but no clients yet - create them immediately
            logger.debug(
                "Traffic available but no clients - triggering immediate creation"
            )

            # Trigger creation in background (or await it if we want immediate result)
            # Since the user wants them "on load", we should await it here
            creation_result = await self.create_daily_webdav_clients()

            if creation_result.get("success"):
                return {
                    "available": True,
                    "message": creation_result.get("message"),
                    "clients": creation_result.get("clients"),
                }
            else:
                return {
                    "available": False,
                    "message": f"Failed to create clients: {creation_result.get('message')}",
                    "clients": [],
                }

    async def get_active_clients(self) -> dict[str, Any]:
        """
        Get list of active WebDAV clients with TTL info

        Returns:
            dict: Active clients or message if none available
        """
        try:
            logger.debug("=== WebDAV Service get_active_clients Debug ===")
            # First, try to get existing clients from cache or memory
            cached_result = self._get_cached_clients()

            # Now check if downstream traffic is available
            logger.debug("Checking downstream traffic availability...")
            traffic_available = (
                await self.traffic_checker.is_downstream_traffic_available()
            )
            logger.debug(f"Traffic available: {traffic_available}")

            result = await self._resolve_client_availability(
                cached_result, traffic_available
            )
            # Lists cached by older versions carry "...+00:00Z" timestamps
            for client in result.get("clients") or []:
                for key in ("createdAt", "expiresAt"):
                    if key in client:
                        client[key] = normalize_utc_iso(client[key])
            return result

        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to get active clients: {e}")
            return {"available": False, "message": f"Error: {e!s}", "clients": []}
