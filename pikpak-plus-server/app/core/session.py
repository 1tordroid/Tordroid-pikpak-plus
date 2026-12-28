"""What a session token is worth right now.

The token only says who signed in. Whether that still counts (account there, not blocked,
access not ended, password not changed since, not signed out, right phone) is asked here on
every request, so an admin's change works within seconds instead of when the token runs out.
"""

import base64
import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask import g

logger = logging.getLogger(__name__)

STATE_SECONDS = 30
# If the database is unreachable, the last known state still counts for this long
LAST_KNOWN_SECONDS = 24 * 3600
PROOF_WINDOW_SECONDS = 300


class AccountStateUnavailable(Exception):
    """The database gave no answer and nothing is remembered: not a reason to sign anybody out."""


def _redis():
    from app.api.utils.dependencies import get_redis_client

    return get_redis_client()


def _get(key: str) -> str | None:
    try:
        return _redis().get(key)
    except Exception:  # noqa: BLE001  (no Redis: ask the database)
        return None


def _set(key: str, value: str, seconds: int) -> None:
    try:
        _redis().setex(key, max(int(seconds), 1), value)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Session store unavailable: {e}")


def forget_account(email: str) -> None:
    """Call after any change to an account, so the next request sees it."""
    try:
        _redis().delete(f"acct:{email.strip().lower()}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Account cache not cleared: {e}")


def _account(email: str) -> dict[str, Any]:
    from app.api.utils.dependencies import get_supabase_service

    email = email.strip().lower()
    cached = _get(f"acct:{email}")
    if cached:
        return json.loads(cached)
    try:
        row = get_supabase_service().get_account_state(email)
    except Exception as e:  # noqa: BLE001
        logger.error(f"Account state unavailable: {e}")
        last = _get(f"acct-last:{email}")
        if last:
            return json.loads(last)
        raise AccountStateUnavailable() from e
    state = {
        "exists": row is not None,
        **{k: (row or {}).get(k) for k in ("is_admin", "blocked", "access_expires_at", "sessions_valid_after")},
    }
    text = json.dumps(state, default=str)
    _set(f"acct:{email}", text, STATE_SECONDS)
    _set(f"acct-last:{email}", text, LAST_KNOWN_SECONDS)
    return state


def _token_key(token: str) -> str:
    return "revoked:" + hashlib.sha256(token.encode()).hexdigest()


def revoke(token: str, payload: dict[str, Any], grace: int = 0) -> None:
    """End one session, [grace] seconds from now, for as long as the token would have lived."""
    now = time.time()
    _set(_token_key(token), str(now + grace), int(payload.get("exp", now)) - int(now) + 60)


def check(token: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """The payload with today's rights, or None when this session no longer counts."""
    ended = _get(_token_key(token))
    if ended and float(ended) <= time.time():
        return None
    state = _account(payload["email"])
    if not state["exists"]:
        return None
    if state["blocked"]:
        g.account_blocked = True
        return None
    from app.services.user_service import UserService

    ends = UserService.access_ends_at(state)
    if ends is not None and ends <= datetime.now(UTC):
        return None
    valid_after = state["sessions_valid_after"]
    if valid_after:
        since = datetime.fromisoformat(str(valid_after).replace("Z", "+00:00"))
        if int(payload.get("iat", 0)) < int(since.timestamp()):
            return None
    return {**payload, "is_admin": bool(state["is_admin"])}


def load_device_key(text: Any) -> ec.EllipticCurvePublicKey | None:
    """A P-256 public key (base64 of its DER form), or None."""
    try:
        key = serialization.load_der_public_key(base64.b64decode(text, validate=True))
    except Exception:  # noqa: BLE001
        return None
    return key if isinstance(key, ec.EllipticCurvePublicKey) and key.curve.name == "secp256r1" else None


def proof_ok(token: str, device_key: str, proof: str) -> bool:
    """[proof] is "<unix seconds>.<base64 signature>" over "<unix seconds>.<token>", made by the phone's own key."""
    try:
        stamp, signature = proof.split(".", 1)
        if abs(time.time() - int(stamp)) > PROOF_WINDOW_SECONDS:
            return False
        load_device_key(device_key).verify(
            base64.b64decode(signature, validate=True), f"{stamp}.{token}".encode(), ec.ECDSA(hashes.SHA256())
        )
        return True
    except (InvalidSignature, ValueError, AttributeError):
        return False
