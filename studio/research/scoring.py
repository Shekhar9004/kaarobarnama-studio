"""Viral potential score, 0-100, with confidence and missing inputs disclosed.

Weights (Shekhar's model):
    topic_demand 20, velocity 20, hook 15, curiosity 15, storytelling 10,
    audience_relevance 10, originality 10

- `velocity` is computed here from real snapshots. The other six are 0-100
  rubric scores supplied by the analysis step; any that is missing is left out
  and the remaining weights are rescaled.
- Confidence = share of total weight that had real data:
  High >= 80%, Medium 50-79%, Low < 50%.
- A video older than 30 days, or whose recent views per hour fell below 10% of
  its lifetime average, is "accumulated": its total is capped at 40 so it can
  never rank as trending.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

WEIGHTS: dict[str, float] = {
    "topic_demand": 20, "velocity": 20, "hook": 15, "curiosity": 15,
    "storytelling": 10, "audience_relevance": 10, "originality": 10,
}
ACCUMULATED_AGE_DAYS = 30
ACCUMULATED_CAP = 40.0
# Velocity blends absolute speed with speed relative to audience size, so a
# small channel's breakout counts but a 14-view video on a 1-subscriber
# channel does not. Calibrated on the first real run (8 Dec 2026).
VELOCITY_FULL_SCALE = 1_000.0       # views/hour per 1,000 subscribers
VELOCITY_FULL_SCALE_ABS = 20_000.0  # views/hour
MIN_VIEWS_FOR_FULL_VELOCITY = 5_000


@dataclass
class Snap:
    at: datetime
    views: Optional[int]


@dataclass
class ScoreResult:
    total: float
    parts: dict[str, float]
    confidence: str
    coverage: float
    missing_inputs: list[str] = field(default_factory=list)
    accumulated: bool = False
    velocity_detail: dict[str, Optional[float]] = field(default_factory=dict)


def _hours(a: datetime, b: datetime) -> float:
    return max((b - a).total_seconds() / 3600.0, 0.0)


def _log_scale(x: float, full: float) -> float:
    if x <= 0:
        return 0.0
    return 100.0 * min(1.0, math.log10(1 + x) / math.log10(1 + full))


def velocity(published_at: Optional[datetime], snaps: list[Snap], subscribers: Optional[int],
             now: datetime) -> tuple[Optional[float], dict[str, Optional[float]], bool]:
    """Returns (score 0-100 or None, detail, accumulated)."""
    snaps = sorted((s for s in snaps if s.views is not None), key=lambda s: s.at)
    detail: dict[str, Optional[float]] = {"lifetime_vph": None, "recent_vph": None,
                                          "per_1k_subs": None, "age_days": None}
    if published_at is None or not snaps:
        return None, detail, False
    age_h = _hours(published_at, snaps[-1].at)
    detail["age_days"] = round(age_h / 24, 2)
    lifetime = snaps[-1].views / age_h if age_h > 0 else None
    detail["lifetime_vph"] = lifetime
    recent = None
    if len(snaps) >= 2 and _hours(snaps[-2].at, snaps[-1].at) >= 0.5:
        recent = (snaps[-1].views - snaps[-2].views) / _hours(snaps[-2].at, snaps[-1].at)
        detail["recent_vph"] = recent
    vph = recent if recent is not None else lifetime
    if vph is None:
        return None, detail, False
    accumulated = age_h / 24 > ACCUMULATED_AGE_DAYS or (
        recent is not None and lifetime and recent < 0.1 * lifetime)
    absolute = _log_scale(vph, VELOCITY_FULL_SCALE_ABS)
    if subscribers:
        rel = vph / (subscribers / 1000.0)
        detail["per_1k_subs"] = rel
        score = 0.5 * absolute + 0.5 * _log_scale(rel, VELOCITY_FULL_SCALE)
    else:
        score = absolute
    # Too few views to call anything a trend.
    score *= min(1.0, snaps[-1].views / MIN_VIEWS_FOR_FULL_VELOCITY)
    return score, detail, bool(accumulated)


def score(rubric: dict[str, Optional[float]], velocity_score: Optional[float],
          accumulated: bool = False) -> ScoreResult:
    inputs = {**{k: rubric.get(k) for k in WEIGHTS if k != "velocity"}, "velocity": velocity_score}
    present = {k: max(0.0, min(100.0, float(v))) for k, v in inputs.items() if v is not None}
    missing = [k for k in WEIGHTS if k not in present]
    covered = sum(WEIGHTS[k] for k in present)
    coverage = covered / sum(WEIGHTS.values())
    total = sum(present[k] * WEIGHTS[k] for k in present) / covered if covered else 0.0
    if accumulated:
        total = min(total, ACCUMULATED_CAP)
    conf = "high" if coverage >= 0.8 else "medium" if coverage >= 0.5 else "low"
    return ScoreResult(round(total, 1), {k: round(v, 1) for k, v in present.items()}, conf,
                       round(coverage, 2), missing, accumulated)


def parse_ts(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
