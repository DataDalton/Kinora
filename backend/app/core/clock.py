"""
The current time in UTC, in the three forms the app uses.

Database columns are timestamp without time zone holding UTC, so values compared with them
or written to them use utcNowNaive. Everything else uses the timezone-aware utcNow, and
timestamps sent to clients use utcNowIso, which ends in Z so browsers read it as UTC.
"""

from datetime import datetime, timezone


def utcNow() -> datetime:
    return datetime.now(timezone.utc)


def utcNowNaive() -> datetime:
    """UTC now without tzinfo, for timestamp without time zone columns."""
    return utcNow().replace(tzinfo=None)


def utcNowIso() -> str:
    """UTC now as ISO 8601 ending in Z, such as 2026-11-29T05:54:17.602692Z."""
    return utcNow().isoformat().replace("+00:00", "Z")
