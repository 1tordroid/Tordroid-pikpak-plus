"""WebDAV Service Constants"""

# Family groups share the 10 PikPak WebDAV logins. A member's group comes from the
# day of the month they joined (and never changes when days are added), so when
# one person's time is up only the three logins their group knows are replaced.
# Accounts with no time limit use "Sun".
WEBDAV_GROUPS = {
    "days-1-10": ["Mercury", "Venus", "Earth"],
    "days-11-20": ["Mars", "Jupiter", "Saturn"],
    "days-21-31": ["Uranus", "Neptune", "Pluto"],
    "no-limit": ["Sun"],
}
PLANET_NAMES = [name for names in WEBDAV_GROUPS.values() for name in names]

# Owner's order (20 Dec 2026): Sun is never replaced. Parents (no time limit) keep one
# login that always works; only the other nine are refreshed.
PERMANENT_LOGINS = {"Sun"}


def webdav_group(access_ends_at, joined_at) -> str:
    """Group for a member: no time limit is "no-limit", else by the day they joined."""
    if access_ends_at is None:
        return "no-limit"
    day = joined_at.day
    return "days-1-10" if day <= 10 else "days-11-20" if day <= 20 else "days-21-31"

# Planet emojis for UI
PLANET_EMOJIS = {
    "Mercury": "☿️",
    "Venus": "♀️",
    "Earth": "🌍",
    "Mars": "♂️",
    "Jupiter": "♃",
    "Saturn": "♄",
    "Uranus": "♅",
    "Neptune": "♆",
    "Pluto": "♇",
    "Sun": "☉",
}
