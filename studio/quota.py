"""Per-day quota ledger for external APIs. Pauses before going over, never after."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from .jobs import Paused
from .models import QuotaUsage

PACIFIC = ZoneInfo("America/Los_Angeles")  # YouTube quotas reset at midnight Pacific

# Daily limits as published by Google (checked 7 Dec 2026). Override in Settings
# if your Google Cloud console shows different numbers.
YOUTUBE_LIMITS = {
    "youtube.general": 10_000,      # units
    "youtube.search": 100,          # search.list calls (own bucket)
    "youtube.insert": 100,          # videos.insert calls (own bucket)
}
YOUTUBE_COSTS = {
    "videos.list": ("youtube.general", 1),
    "channels.list": ("youtube.general", 1),
    "playlistItems.list": ("youtube.general", 1),
    "videos.update": ("youtube.general", 50),
    "thumbnails.set": ("youtube.general", 50),
    "search.list": ("youtube.search", 1),
    "videos.insert": ("youtube.insert", 1),
}


def pacific_day(now: datetime) -> date:
    return now.astimezone(PACIFIC).date()


def next_reset(now: datetime) -> datetime:
    local = now.astimezone(PACIFIC)
    midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), PACIFIC)
    return midnight.astimezone(timezone.utc) + timedelta(minutes=5)


def used(session: Session, bucket: str, now: datetime) -> int:
    row = session.scalars(select(QuotaUsage).where(
        QuotaUsage.day == pacific_day(now), QuotaUsage.bucket == bucket)).first()
    return row.units if row else 0


def spend(session: Session, method: str, now: datetime | None = None,
          limits: dict[str, int] = YOUTUBE_LIMITS, calls: int = 1) -> None:
    """Reserve quota for an API call before making it. Raises Paused if it would go over."""
    now = now or datetime.now(timezone.utc)
    bucket, cost = YOUTUBE_COSTS[method]
    units = cost * calls
    day = pacific_day(now)
    row = session.scalars(select(QuotaUsage).where(
        QuotaUsage.day == day, QuotaUsage.bucket == bucket)).first()
    if row is None:
        row = QuotaUsage(day=day, bucket=bucket, units=0)
        session.add(row)
    if row.units + units > limits[bucket]:
        raise Paused(f"{bucket} quota would exceed {limits[bucket]} "
                     f"({row.units} used today)", next_reset(now))
    row.units += units
    session.flush()
