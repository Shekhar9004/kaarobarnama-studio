from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone

import pytest

from studio.jobs import Paused
from studio.quota import spend
from studio.scheduling import next_publish_slot
from studio.usage_guard import (
    Reading, api_budget, claude_plan_from_statusline_file, credit_balance, evaluate,
)

NOW = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)


def test_guard_stops_at_80_percent():
    d = evaluate([Reading("claude_5h", 80.0, "s"), Reading("vidiq", 10.0, "s")], 80)
    assert not d.allowed and d.blocking[0].limit_name == "claude_5h"
    assert evaluate([Reading("claude_5h", 79.9, "s")], 80).allowed


def test_unreadable_is_reported_not_guessed():
    d = evaluate([Reading("claude_7d", None, "s", "file not found")], 80)
    assert d.allowed and d.unreadable and "fixed caps" in d.summary


def test_statusline_file(tmp_path):
    f = tmp_path / "u.json"
    assert all(r.percent_used is None for r in claude_plan_from_statusline_file(f, NOW))
    f.write_text(json.dumps({"saved_at": NOW.isoformat(), "rate_limits": {
        "five_hour": {"used_percentage": 83}, "seven_day": {"used_percentage": 40}}}))
    r = {x.limit_name: x.percent_used for x in claude_plan_from_statusline_file(f, NOW)}
    assert r == {"claude_5h": 83.0, "claude_7d": 40.0}
    stale = claude_plan_from_statusline_file(f, NOW + timedelta(hours=1))
    assert all(x.percent_used is None and "stale" in x.note for x in stale)


def test_budget_and_credits():
    assert api_budget(8, 10).percent_used == 80
    assert api_budget(5, 0).percent_used is None
    assert credit_balance("vidiq_credits", None, 1000, "vidiq").percent_used is None


def test_quota_pauses_before_going_over(session):
    for _ in range(100):
        spend(session, "videos.insert", NOW)
    with pytest.raises(Paused):
        spend(session, "videos.insert", NOW)
    spend(session, "videos.insert", NOW + timedelta(days=1))  # next Pacific day


def test_publish_slots_respect_gap_and_window():
    ist = timezone(timedelta(hours=5, minutes=30))
    taken = [datetime(2026, 12, 8, 18, 0, tzinfo=ist)]
    s = next_publish_slot(taken, datetime(2026, 12, 8, 17, 10, tzinfo=ist), 90,
                          time(8, 0), time(22, 0))
    assert s.hour == 19 and s.minute == 30
    late = next_publish_slot([], datetime(2026, 12, 8, 22, 30, tzinfo=ist), 90, time(8), time(22))
    assert late.day == 9 and late.hour == 8
    with pytest.raises(ValueError):
        next_publish_slot([], NOW, 30, time(8), time(22))
