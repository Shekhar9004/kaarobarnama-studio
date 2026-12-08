"""Import research.json (and later snapshot files) into the database. Idempotent."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import MetricSnapshot, Platform, ResearchRun, SourceVideo, VideoAnalysis, VideoScore
from .scoring import Snap, parse_ts, score, velocity


def _run(session: Session, day: date) -> ResearchRun:
    run = session.scalars(select(ResearchRun).where(ResearchRun.run_date == day)).first()
    if run is None:
        run = ResearchRun(run_date=day, status="imported")
        session.add(run)
        session.flush()
    return run


def _add_snapshot(session: Session, video: SourceVideo, s: dict[str, Any]) -> None:
    at = parse_ts(s["fetched_at"])
    exists = session.scalars(select(MetricSnapshot).where(
        MetricSnapshot.video_id == video.id, MetricSnapshot.fetched_at == at,
        MetricSnapshot.source == s["source"])).first()
    if exists:
        return
    session.add(MetricSnapshot(video_id=video.id, fetched_at=at, source=s["source"],
                               views=s.get("views"), likes=s.get("likes"),
                               comments=s.get("comments"), unavailable=s.get("unavailable") or {}))


def import_research(session: Session, data: dict[str, Any]) -> ResearchRun:
    day = date.fromisoformat(data["run_date"])
    run = _run(session, day)
    run.source_counts = data.get("source_counts", {})
    run.errors = data.get("errors", [])
    run.status = "complete" if data.get("complete", True) else "partial"
    for v in data.get("videos", []):
        platform = Platform(v["platform"])
        row = session.scalars(select(SourceVideo).where(
            SourceVideo.platform == platform, SourceVideo.external_id == v["external_id"])).first()
        if row is None:
            row = SourceVideo(platform=platform, external_id=v["external_id"], url=v["url"],
                              title=v["title"], discovered_via=v["discovered_via"])
            session.add(row)
        for k in ("title", "creator_name", "creator_id", "creator_followers",
                  "duration_seconds", "category"):
            if v.get(k) is not None:
                setattr(row, k, v[k])
        row.published_at = parse_ts(v.get("published_at")) or row.published_at
        session.flush()
        if v.get("snapshot"):
            _add_snapshot(session, row, v["snapshot"])
        if v.get("analysis"):
            if not session.scalars(select(VideoAnalysis).where(
                    VideoAnalysis.video_id == row.id, VideoAnalysis.run_id == run.id)).first():
                session.add(VideoAnalysis(video_id=row.id, run_id=run.id, analysis=v["analysis"],
                                          model=v["analysis"].get("model", "unknown"),
                                          prompt_version=v["analysis"].get("prompt_version", "v1")))
    for s in data.get("snapshots", []):  # second pass for velocity
        row = session.scalars(select(SourceVideo).where(
            SourceVideo.external_id == s["external_id"])).first()
        if row is not None:
            _add_snapshot(session, row, s)
    session.flush()
    return run


def score_run(session: Session, run: ResearchRun, now) -> list[VideoScore]:
    """(Re)compute scores for every video seen in this run."""
    out = []
    analyses = {a.video_id: a.analysis for a in session.scalars(
        select(VideoAnalysis).where(VideoAnalysis.run_id == run.id))}
    since = datetime.combine(run.run_date, time.min, timezone.utc) - timedelta(hours=12)
    vids = session.scalars(select(SourceVideo).join(MetricSnapshot)
                           .where(MetricSnapshot.fetched_at >= since).distinct()).all()
    for v in vids:
        snaps = [Snap(parse_ts(s.fetched_at.isoformat()), s.views) for s in v.snapshots]
        pub = parse_ts(v.published_at.isoformat()) if v.published_at else None
        vel, detail, acc = velocity(pub, snaps, v.creator_followers, now)
        rubric = (analyses.get(v.id) or {}).get("rubric", {})
        res = score(rubric, vel, acc)
        row = session.scalars(select(VideoScore).where(
            VideoScore.video_id == v.id, VideoScore.run_id == run.id)).first()
        if row is None:
            row = VideoScore(video_id=v.id, run_id=run.id, total=0, confidence="low")
            session.add(row)
        row.parts = {**res.parts, "_velocity_detail": detail, "_coverage": res.coverage}
        row.total, row.confidence = res.total, res.confidence
        row.missing_inputs, row.accumulated = res.missing_inputs, res.accumulated
        out.append(row)
    session.flush()
    return out
