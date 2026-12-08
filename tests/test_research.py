from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from studio.models import MetricSnapshot, SourceVideo, VideoScore
from studio.research.collect import collect, normalize
from studio.research.importer import import_research, score_run
from studio.research.scoring import Snap, score, velocity
from studio.research.youtube_api import (
    FileQuotaLedger, QuotaExhausted, YouTubeResearchClient, iso_duration_seconds,
)

NOW = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)


def item(vid, dur="PT45S", views="120000", likes="9000", subs="50000", ch="UC1", hidden=False,
         published="2026-12-07T01:00:00Z"):
    st = {"viewCount": views, "commentCount": "300"}
    if likes is not None:
        st["likeCount"] = likes
    return {"id": vid, "snippet": {"title": f"t {vid}", "channelId": ch, "channelTitle": "C",
                                   "publishedAt": published, "categoryId": "27"},
            "statistics": st, "contentDetails": {"duration": dur}}


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, endpoint, params):
        self.calls.append((endpoint, params))
        if endpoint == "search":
            return {"items": [{"id": {"videoId": "s1"}}, {"id": {"videoId": "s2"}}]}
        if endpoint == "videos" and params.get("chart"):
            return {"items": [item("p1", dur="PT12M")]}
        if endpoint == "videos":
            return {"items": [item(i, likes=None if i == "s2" else "10") for i in params["id"].split(",")]}
        if endpoint == "channels":
            return {"items": [{"id": "UC1", "statistics": {"subscriberCount": "50000",
                                                          "hiddenSubscriberCount": False}}]}
        raise AssertionError(endpoint)


def client(tmp_path, limits=None):
    from studio.quota import YOUTUBE_LIMITS
    return YouTubeResearchClient(FakeTransport(), FileQuotaLedger(tmp_path / "q.json",
                                                                  limits or YOUTUBE_LIMITS),
                                 lambda: NOW)


def test_iso_duration():
    assert iso_duration_seconds("PT1H2M3S") == 3723
    assert iso_duration_seconds("PT45S") == 45
    assert iso_duration_seconds(None) is None


def test_hidden_metrics_are_marked_unavailable_not_filled():
    v = normalize(item("x", likes=None), "t", {"UC1": {"statistics": {"hiddenSubscriberCount": True}}}, NOW)
    assert v["snapshot"]["likes"] is None and "likes" in v["snapshot"]["unavailable"]
    assert v["creator_followers"] is None and "creator_followers" in v["snapshot"]["unavailable"]
    assert v["platform"] == "youtube_shorts"


def test_collect_dedupes_and_records_sources(tmp_path):
    data = collect(client(tmp_path), date(2026, 12, 8), queries=["a", "b"])
    ids = sorted(v["external_id"] for v in data["videos"])
    assert ids == ["p1", "s1", "s2"]
    assert data["complete"] and data["source_counts"]["youtube_most_popular_IN"] == 1
    p1 = next(v for v in data["videos"] if v["external_id"] == "p1")
    assert p1["platform"] == "youtube"


def test_collect_stops_cleanly_when_search_quota_runs_out(tmp_path):
    from studio.quota import YOUTUBE_LIMITS
    c = client(tmp_path, {**YOUTUBE_LIMITS, "youtube.search": 3})
    data = collect(c, date(2026, 12, 8), queries=["a", "b", "c"])
    assert not data["complete"] and any("quota" in e for e in data["errors"])
    assert data["videos"]  # what was found is still kept
    with pytest.raises(QuotaExhausted):
        c.search("again")


def test_velocity_uses_recent_snapshots_and_audience_size():
    pub = NOW - timedelta(hours=24)
    small, _, acc = velocity(pub, [Snap(NOW - timedelta(hours=2), 100_000), Snap(NOW, 140_000)], 50_000, NOW)
    big, _, _ = velocity(pub, [Snap(NOW - timedelta(hours=2), 100_000), Snap(NOW, 140_000)], 20_000_000, NOW)
    assert small > big and not acc


def test_old_or_stalled_video_is_accumulated_and_capped():
    old = NOW - timedelta(days=200)
    v, _, acc = velocity(old, [Snap(NOW, 50_000_000)], 1_000_000, NOW)
    assert acc
    res = score({k: 100 for k in ("topic_demand", "hook", "curiosity", "storytelling",
                                  "audience_relevance", "originality")}, v, acc)
    assert res.total <= 40


def test_missing_inputs_rescale_and_lower_confidence():
    res = score({"hook": 80, "curiosity": 60}, 50)
    assert res.missing_inputs == ["topic_demand", "storytelling", "audience_relevance", "originality"]
    assert res.coverage == 0.5 and res.confidence == "medium"
    assert 50 <= res.total <= 80
    assert score({}, None).total == 0 and score({}, None).confidence == "low"


def test_import_and_score_is_idempotent(session, tmp_path):
    data = collect(client(tmp_path), date(2026, 12, 8), queries=["a"])
    data["snapshots"] = [{"external_id": "s1", "fetched_at": (NOW + timedelta(hours=1)).isoformat(),
                          "source": "youtube_data_api", "views": 130000, "likes": 10, "comments": 1,
                          "unavailable": {}}]
    run = import_research(session, data)
    import_research(session, data)
    assert session.query(SourceVideo).count() == 3
    assert session.query(MetricSnapshot).count() == 4
    scores = score_run(session, run, NOW + timedelta(hours=1))
    score_run(session, run, NOW + timedelta(hours=1))
    assert session.query(VideoScore).count() == 3
    s1 = next(s for s in scores if s.video_id == session.query(SourceVideo).filter_by(external_id="s1").one().id)
    assert s1.parts["_velocity_detail"]["recent_vph"] == pytest.approx(10000.0)
    assert "hook" in s1.missing_inputs  # no analysis yet: disclosed, not guessed
