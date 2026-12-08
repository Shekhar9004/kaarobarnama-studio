"""Publish slot picking: 1-2 hours apart, inside your window, never in the past."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


def next_publish_slot(taken: list[datetime], earliest: datetime, gap_minutes: int,
                      window_start: time, window_end: time, tz: str = "Asia/Kolkata",
                      round_to_minutes: int = 15, max_days: int = 14) -> datetime:
    """First slot at or after `earliest` that is `gap_minutes` from every taken slot.

    `taken` must include videos already scheduled on the channel (read from
    YouTube before scheduling), not only the ones this app made.
    """
    if not 60 <= gap_minutes <= 120:
        raise ValueError("gap must be between 60 and 120 minutes")
    zone = ZoneInfo(tz)
    gap = timedelta(minutes=gap_minutes)
    t = earliest.astimezone(zone)
    # round up
    extra = (-(t.minute % round_to_minutes)) % round_to_minutes
    t = (t + timedelta(minutes=extra)).replace(second=0, microsecond=0)
    limit = t + timedelta(days=max_days)
    taken_local = sorted(x.astimezone(zone) for x in taken)
    while t < limit:
        start = datetime.combine(t.date(), window_start, zone)
        end = datetime.combine(t.date(), window_end, zone)
        if t < start:
            t = start
            continue
        if t > end:
            t = datetime.combine(t.date() + timedelta(days=1), window_start, zone)
            continue
        clash = next((x for x in taken_local if abs(x - t) < gap), None)
        if clash is None:
            return t
        t = clash + gap
    raise RuntimeError("no free slot in the next two weeks")
