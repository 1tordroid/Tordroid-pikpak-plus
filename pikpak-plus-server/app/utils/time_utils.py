"""UTC timestamp formatting for API responses.

Every timestamp the API returns is ISO 8601 in UTC with a ``Z`` suffix and
whole seconds, for example ``2026-11-28T10:00:00Z``. Older versions appended
``Z`` to an offset-aware value and produced ``...+00:00Z``, which is not valid
ISO 8601 and which many date parsers reject.
"""

from datetime import UTC, datetime


def to_utc_iso(dt: datetime) -> str:
    """Format a datetime as ISO 8601 UTC, e.g. 2026-11-28T10:00:00Z.

    A naive datetime is taken to be UTC already.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc_now_iso() -> str:
    """The current time as ISO 8601 UTC."""
    return to_utc_iso(datetime.now(UTC))


def normalize_utc_iso(value):
    """Rewrite an ISO 8601 timestamp string as ISO 8601 UTC with a Z suffix.

    Also repairs the invalid ``...+00:00Z`` form that older versions stored
    (for example in cached WebDAV client lists). Values that are not
    timestamp strings are returned unchanged.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    time_part = text[10:-1]  # after the YYYY-MM-DD date
    if text.endswith("Z") and ("+" in time_part or "-" in time_part):
        # "...+00:00Z" or "...-05:00Z": the offset already says which zone it is
        text = text[:-1]
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return value
    return to_utc_iso(parsed)
