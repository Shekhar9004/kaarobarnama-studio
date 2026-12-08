"""Stop automated work at a set share (default 80%) of any usage limit we can read.

Honesty rules:
- A limit we cannot read is reported as "not readable", never estimated.
- When the Claude plan percentage is not readable, the caller falls back to a
  fixed per-run cap, and the dashboard says so.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from .models import UsageReading

STALE_AFTER = timedelta(minutes=15)


@dataclass(frozen=True)
class Reading:
    limit_name: str
    percent_used: Optional[float]  # None = not readable
    source: str
    note: str = ""
    resets_at: Optional[datetime] = None


@dataclass
class GuardDecision:
    allowed: bool
    blocking: list[Reading] = field(default_factory=list)
    unreadable: list[Reading] = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)

    @property
    def summary(self) -> str:
        if self.blocking:
            return "stopped: " + ", ".join(
                f"{r.limit_name} at {r.percent_used:.0f}%" for r in self.blocking)
        if self.unreadable:
            return "running on fixed caps; not readable: " + ", ".join(
                r.limit_name for r in self.unreadable)
        return "all limits below threshold"


def evaluate(readings: list[Reading], stop_percent: float) -> GuardDecision:
    blocking = [r for r in readings if r.percent_used is not None and r.percent_used >= stop_percent]
    unreadable = [r for r in readings if r.percent_used is None]
    return GuardDecision(allowed=not blocking, blocking=blocking,
                         unreadable=unreadable, readings=readings)


def record(session: Session, decision: GuardDecision) -> None:
    for r in decision.readings:
        session.add(UsageReading(limit_name=r.limit_name, percent_used=r.percent_used,
                                 source=r.source, note=r.note or None))
    session.flush()


def resume_time(decision: GuardDecision, now: datetime) -> datetime:
    """Earliest reset among blocking limits, or one hour from now if unknown."""
    times = [r.resets_at for r in decision.blocking if r.resets_at]
    return min(times) if times else now + timedelta(hours=1)


# ------------------------------------------------------------------ providers
def claude_plan_from_statusline_file(path: Path, now: Optional[datetime] = None) -> list[Reading]:
    """Read the file written by scripts/claude_statusline.py.

    Claude Code passes `rate_limits.five_hour.used_percentage` and
    `rate_limits.seven_day.used_percentage` to its status line command on Pro
    and Max plans. The status line script saves them here with a timestamp.
    """
    now = now or datetime.now(timezone.utc)
    names = ("claude_5h", "claude_7d")
    if not path.exists():
        return [Reading(n, None, "claude statusline file", "file not found") for n in names]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved = datetime.fromisoformat(data["saved_at"])
    except (ValueError, KeyError, json.JSONDecodeError) as e:
        return [Reading(n, None, "claude statusline file", f"unreadable: {e}") for n in names]
    if now - saved > STALE_AFTER:
        return [Reading(n, None, "claude statusline file",
                        f"stale: last written {saved.isoformat()}") for n in names]
    limits = data.get("rate_limits") or {}
    out = []
    for name, key in (("claude_5h", "five_hour"), ("claude_7d", "seven_day")):
        pct = (limits.get(key) or {}).get("used_percentage")
        resets = (limits.get(key) or {}).get("resets_at")
        out.append(Reading(
            name, float(pct) if pct is not None else None, "claude statusline file",
            "" if pct is not None else "field not present",
            datetime.fromisoformat(resets) if isinstance(resets, str) else None,
        ))
    return out


def api_budget(spent_usd: float, budget_usd: float) -> Reading:
    """The app's own Anthropic API spend, summed from token counts in responses."""
    if budget_usd <= 0:
        return Reading("anthropic_api_budget", None, "app ledger", "no API budget set")
    return Reading("anthropic_api_budget", 100.0 * spent_usd / budget_usd, "app ledger")


def credit_balance(name: str, used: Optional[float], total: Optional[float], source: str) -> Reading:
    """vidIQ credits, ElevenLabs characters and similar: used vs plan total."""
    if used is None or not total:
        return Reading(name, None, source, "service did not return used/total")
    return Reading(name, 100.0 * used / total, source)
