"""Upload preflight and execution. Refuses unless every rule passes.

With PUBLISHING_ENABLED=false (the default) a passing preflight produces a dry
run: the request is built and logged, and YouTube is not called.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .gates import all_gates_approved
from .hashing import sha256_file
from .integrations.youtube import UploadRequest, YouTubeClient
from .jobs import RetryableError
from .models import (
    Asset, AuditLog, ComplianceReport, Package, Platform, Project, ProjectState,
    PublishedVideo, Risk, UploadJob, UploadState,
)
from .quota import spend

log = logging.getLogger(__name__)


@dataclass
class Preflight:
    ok: bool
    problems: list[str] = field(default_factory=list)
    request: Optional[UploadRequest] = None
    key: Optional[str] = None


def preflight(session: Session, project: Project, client: YouTubeClient,
              allow_immediate_public: bool, now: Optional[datetime] = None) -> Preflight:
    now = now or datetime.now(timezone.utc)
    problems: list[str] = []

    if project.state is not ProjectState.upload_approved:
        problems.append(f"project state is {project.state.value}, not upload_approved")
    for g in all_gates_approved(session, project):
        problems.append(f"{g.stage.value} gate not approved: {g.reason}")

    pkg = session.scalars(select(Package).where(
        Package.project_id == project.id, Package.is_current.is_(True),
        Package.platform.in_([Platform.youtube, Platform.youtube_shorts]))).first()
    if pkg is None:
        return Preflight(False, problems + ["no current YouTube package"])
    video = session.get(Asset, pkg.video_asset_id) if pkg.video_asset_id else None
    if video is None:
        return Preflight(False, problems + ["package has no video file"])

    path = Path(video.path)
    if not path.is_file() or path.stat().st_size == 0:
        problems.append(f"video file missing or empty: {path}")
    elif sha256_file(path) != video.sha256:
        problems.append("video file on disk does not match the approved version")

    report = session.scalars(select(ComplianceReport).where(
        ComplianceReport.project_id == project.id,
        ComplianceReport.video_sha256 == video.sha256).order_by(ComplianceReport.id.desc())).first()
    if report is None:
        problems.append("no compliance report for this exact video")
    else:
        open_high = [i for i in report.issues if i.severity is Risk.high and not i.resolved]
        if open_high:
            problems.append(f"{len(open_high)} unresolved high-risk compliance issue(s)")

    title = pkg.chosen_title or ""
    if not title.strip():
        problems.append("no title chosen")
    if len(title) > 100:
        problems.append("title longer than 100 characters")
    if len(pkg.description) > 5000:
        problems.append("description longer than 5000 characters")

    if pkg.privacy == "public":
        if not (allow_immediate_public and pkg.immediate_public_approved):
            problems.append("immediate public publishing was not explicitly approved")
    elif pkg.privacy == "private":
        if pkg.publish_at is None:
            problems.append("no scheduled publish time")
        elif pkg.publish_at.replace(tzinfo=pkg.publish_at.tzinfo or timezone.utc) <= now:
            problems.append("scheduled publish time is in the past")
    else:
        problems.append(f"unsupported privacy {pkg.privacy!r}")

    # Duplicates: our own records and the channel itself.
    key = f"{project.id}:{video.sha256}"
    if session.scalars(select(UploadJob).where(
            UploadJob.idempotency_key == key,
            UploadJob.state.in_([UploadState.uploaded, UploadState.scheduled]))).first():
        problems.append("this exact video was already uploaded")
    try:
        channel = client.list_channel_videos(50)
    except Exception as e:  # cannot verify -> do not upload
        problems.append(f"could not read the channel to check for duplicates: {e}")
        channel = []
    if any(v.title.strip().casefold() == title.strip().casefold() for v in channel):
        problems.append("a video with the same title is already on the channel")

    thumb = session.get(Asset, pkg.thumbnail_asset_id) if pkg.thumbnail_asset_id else None
    req = UploadRequest(
        file=path, title=title, description=pkg.description, tags=list(pkg.tags),
        category_id=pkg.category_id, language=pkg.language, privacy=pkg.privacy,
        publish_at=pkg.publish_at, contains_synthetic_media=pkg.contains_synthetic_media,
        thumbnail=Path(thumb.path) if thumb else None,
    )
    return Preflight(not problems, problems, req, key)


def run_upload(session: Session, project: Project, client: YouTubeClient,
               publishing_enabled: bool, allow_immediate_public: bool,
               now: Optional[datetime] = None) -> UploadJob:
    now = now or datetime.now(timezone.utc)
    pf = preflight(session, project, client, allow_immediate_public, now)
    key = pf.key or f"{project.id}:no-video"
    job = session.scalars(select(UploadJob).where(UploadJob.idempotency_key == key)).first()
    if job is None:
        job = UploadJob(project_id=project.id, platform=Platform.youtube_shorts,
                        idempotency_key=key, state=UploadState.preflight_failed)
        session.add(job)
    job.request_log = {
        "checked_at": now.isoformat(), "problems": pf.problems,
        "request": None if pf.request is None else {
            "title": pf.request.title, "privacy": pf.request.privacy,
            "publish_at": pf.request.publish_at.isoformat() if pf.request.publish_at else None,
            "file": str(pf.request.file), "synthetic": pf.request.contains_synthetic_media,
        },
    }
    if not pf.ok:
        job.state = UploadState.preflight_failed
        job.last_error = "; ".join(pf.problems)
        session.add(AuditLog(actor="system", action="upload:preflight_failed",
                             project_id=project.id, detail={"problems": pf.problems}))
        session.flush()
        return job

    if not publishing_enabled:
        job.state = UploadState.dry_run
        job.last_error = None
        session.add(AuditLog(actor="system", action="upload:dry_run", project_id=project.id,
                             detail=job.request_log))
        log.info("DRY RUN upload for project %s: %s", project.id, job.request_log)
        session.flush()
        return job

    # Real upload path (only with PUBLISHING_ENABLED=true and a real client).
    assert pf.request is not None
    spend(session, "videos.insert", now)
    project.state = ProjectState.uploading
    job.state = UploadState.uploading
    job.attempts += 1
    session.flush()
    try:
        result = client.upload(pf.request)
    except Exception as e:
        job.state = UploadState.failed
        job.last_error = f"{type(e).__name__}: {e}"
        # Before any retry, the next preflight re-reads the channel, so a
        # slow response that actually succeeded is caught as a duplicate.
        project.state = ProjectState.upload_approved
        session.flush()
        raise RetryableError(job.last_error) from e

    job.external_video_id = result.video_id
    job.state = UploadState.uploaded
    if pf.request.thumbnail:
        spend(session, "thumbnails.set", now)
        client.set_thumbnail(result.video_id, pf.request.thumbnail)
    if result.privacy == "private" and result.publish_at:
        job.state = UploadState.scheduled
        project.state = ProjectState.scheduled
    else:
        project.state = ProjectState.published
    session.add(PublishedVideo(project_id=project.id, platform=job.platform,
                               external_video_id=result.video_id,
                               url=f"https://youtube.com/shorts/{result.video_id}",
                               published_at=result.publish_at))
    session.add(AuditLog(actor="system", action="upload:done", project_id=project.id,
                         detail={"video_id": result.video_id}))
    session.flush()
    return job
