"""Naive-UTC timestamps (the database stores naive datetimes in UTC)."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Same value as the deprecated datetime.utcnow()."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
