"""Database models. Every metric is nullable with a reason, never estimated."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


# ---------------------------------------------------------------- enums
class Platform(str, enum.Enum):
    youtube = "youtube"
    youtube_shorts = "youtube_shorts"
    instagram = "instagram"


class Stage(str, enum.Enum):
    """The five approval gates, in order."""
    topic = "topic"
    script = "script"
    voiceover = "voiceover"
    video = "video"
    upload = "upload"


class Decision(str, enum.Enum):
    approved = "approved"
    changes_requested = "changes_requested"
    rejected = "rejected"
    invalidated = "invalidated"  # written by the system when an approved asset changes


class ProjectState(str, enum.Enum):
    topic_pending = "topic_pending"
    topic_changes_requested = "topic_changes_requested"
    script_generating = "script_generating"
    script_pending = "script_pending"
    script_changes_requested = "script_changes_requested"
    voiceover_generating = "voiceover_generating"
    voiceover_pending = "voiceover_pending"
    voiceover_changes_requested = "voiceover_changes_requested"
    producing = "producing"
    video_pending = "video_pending"
    video_changes_requested = "video_changes_requested"
    upload_pending = "upload_pending"
    upload_changes_requested = "upload_changes_requested"
    upload_approved = "upload_approved"
    uploading = "uploading"
    scheduled = "scheduled"
    published = "published"
    rejected = "rejected"
    failed = "failed"


class ProjectFormat(str, enum.Enum):
    reel = "reel"          # YouTube Short + Instagram Reel, 30-60 s
    long_form = "long_form"


class Risk(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"


class JobState(str, enum.Enum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"
    paused = "paused"  # stopped by the usage guard or quota ledger


class UploadState(str, enum.Enum):
    preflight_failed = "preflight_failed"
    dry_run = "dry_run"
    uploading = "uploading"
    uploaded = "uploaded"      # YouTube returned a video id
    scheduled = "scheduled"    # private + publishAt confirmed
    failed = "failed"


# ---------------------------------------------------------------- research
class ResearchRun(Timestamped, Base):
    __tablename__ = "research_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_date: Mapped[date] = mapped_column(Date, unique=True)
    status: Mapped[str] = mapped_column(String(32), default="started")
    source_counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    errors: Mapped[list[Any]] = mapped_column(default=list)


class SourceVideo(Timestamped, Base):
    __tablename__ = "source_video"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[Platform] = mapped_column(Enum(Platform))
    external_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(512))
    title: Mapped[str] = mapped_column(Text)
    creator_name: Mapped[Optional[str]] = mapped_column(String(256))
    creator_id: Mapped[Optional[str]] = mapped_column(String(128))
    creator_followers: Mapped[Optional[int]] = mapped_column(Integer)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    category: Mapped[Optional[str]] = mapped_column(String(64))
    discovered_via: Mapped[str] = mapped_column(String(64))  # e.g. "vidiq_outliers", "youtube_search"
    snapshots: Mapped[list["MetricSnapshot"]] = relationship(back_populates="video")


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshot"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("source_video.id", ondelete="CASCADE"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(64))
    views: Mapped[Optional[int]] = mapped_column(Integer)
    likes: Mapped[Optional[int]] = mapped_column(Integer)
    comments: Mapped[Optional[int]] = mapped_column(Integer)
    # {"likes": "hidden by creator", ...} for every metric that was not returned
    unavailable: Mapped[dict[str, Any]] = mapped_column(default=dict)
    video: Mapped[SourceVideo] = relationship(back_populates="snapshots")


class VideoAnalysis(Timestamped, Base):
    __tablename__ = "video_analysis"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("source_video.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"))
    analysis: Mapped[dict[str, Any]] = mapped_column(default=dict)  # hook, first_3s, structure, ...
    model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))


class VideoScore(Base):
    __tablename__ = "video_score"
    __table_args__ = (UniqueConstraint("video_id", "run_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("source_video.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"))
    parts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    total: Mapped[float] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(8))
    missing_inputs: Mapped[list[Any]] = mapped_column(default=list)
    accumulated: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------------------------------------------------------- topics
class Topic(Timestamped, Base):
    __tablename__ = "topic"
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(String(256), unique=True)
    category: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    embedding: Mapped[Optional[list[Any]]] = mapped_column(JSON)
    times_proposed: Mapped[int] = mapped_column(Integer, default=0)
    last_proposed_on: Mapped[Optional[date]] = mapped_column(Date)


class TopicCandidate(Timestamped, Base):
    __tablename__ = "topic_candidate"
    __table_args__ = (UniqueConstraint("run_id", "topic_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"))
    topic_id: Mapped[int] = mapped_column(ForeignKey("topic.id"))
    rank: Mapped[int] = mapped_column(Integer)
    brief: Mapped[dict[str, Any]] = mapped_column(default=dict)  # title_hi, angle, facts, hook, ...
    sha256: Mapped[str] = mapped_column(String(64))
    originality: Mapped[Optional[float]] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(8))


# ---------------------------------------------------------------- production
class Project(Timestamped, Base):
    __tablename__ = "project"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("topic_candidate.id"), unique=True)
    format: Mapped[ProjectFormat] = mapped_column(Enum(ProjectFormat), default=ProjectFormat.reel)
    state: Mapped[ProjectState] = mapped_column(Enum(ProjectState), default=ProjectState.topic_pending)
    slug: Mapped[str] = mapped_column(String(128), unique=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text)
    candidate: Mapped[TopicCandidate] = relationship()


class ScriptVersion(Timestamped, Base):
    __tablename__ = "script_version"
    __table_args__ = (UniqueConstraint("project_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    text_hi: Mapped[str] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer)
    est_duration_seconds: Mapped[int] = mapped_column(Integer)
    parent_version: Mapped[Optional[int]] = mapped_column(Integer)
    change_request: Mapped[Optional[str]] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))


class Claim(Base):
    __tablename__ = "claim"
    id: Mapped[int] = mapped_column(primary_key=True)
    script_version_id: Mapped[int] = mapped_column(ForeignKey("script_version.id", ondelete="CASCADE"))
    sentence: Mapped[str] = mapped_column(Text)
    source_url: Mapped[Optional[str]] = mapped_column(String(1024))
    source_date: Mapped[Optional[date]] = mapped_column(Date)
    check_status: Mapped[str] = mapped_column(String(32), default="unchecked")


class Scene(Base):
    __tablename__ = "scene"
    __table_args__ = (UniqueConstraint("script_version_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    script_version_id: Mapped[int] = mapped_column(ForeignKey("script_version.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    start_seconds: Mapped[Optional[float]] = mapped_column(Float)
    narration: Mapped[str] = mapped_column(Text)
    direction: Mapped[dict[str, Any]] = mapped_column(default=dict)  # tone, speed, pauses, visual, prompts, ...


class Asset(Timestamped, Base):
    __tablename__ = "asset"
    __table_args__ = (UniqueConstraint("project_id", "kind", "sha256"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))  # audio, image, clip, music, sfx, render, thumbnail, captions
    path: Mapped[str] = mapped_column(String(1024))
    sha256: Mapped[str] = mapped_column(String(64))
    generator_or_source: Mapped[str] = mapped_column(String(256))
    licence: Mapped[Optional[str]] = mapped_column(String(256))
    licence_url: Mapped[Optional[str]] = mapped_column(String(1024))
    scene_number: Mapped[Optional[int]] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)


class Package(Timestamped, Base):
    __tablename__ = "package"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    platform: Mapped[Platform] = mapped_column(Enum(Platform))
    titles: Mapped[list[Any]] = mapped_column(default=list)
    chosen_title: Mapped[Optional[str]] = mapped_column(String(256))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(default=list)
    chapters: Mapped[list[Any]] = mapped_column(default=list)
    pinned_comment: Mapped[Optional[str]] = mapped_column(Text)
    thumbnail_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("asset.id"))
    video_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("asset.id"))
    category_id: Mapped[str] = mapped_column(String(8), default="27")  # Education
    language: Mapped[str] = mapped_column(String(8), default="hi")
    privacy: Mapped[str] = mapped_column(String(16), default="private")
    publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    contains_synthetic_media: Mapped[bool] = mapped_column(Boolean, default=False)
    immediate_public_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    sha256: Mapped[str] = mapped_column(String(64))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)


class ComplianceReport(Timestamped, Base):
    __tablename__ = "compliance_report"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    video_sha256: Mapped[str] = mapped_column(String(64))
    overall_risk: Mapped[Risk] = mapped_column(Enum(Risk))
    rules_checked_on: Mapped[date] = mapped_column(Date)
    issues: Mapped[list["ComplianceIssue"]] = relationship(back_populates="report")


class ComplianceIssue(Base):
    __tablename__ = "compliance_issue"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("compliance_report.id", ondelete="CASCADE"))
    rule: Mapped[str] = mapped_column(String(64))
    severity: Mapped[Risk] = mapped_column(Enum(Risk))
    evidence: Mapped[str] = mapped_column(Text)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text)
    report: Mapped[ComplianceReport] = relationship(back_populates="issues")


# ---------------------------------------------------------------- gates (append-only)
class Approval(Base):
    __tablename__ = "approval"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"), index=True)
    stage: Mapped[Stage] = mapped_column(Enum(Stage))
    decision: Mapped[Decision] = mapped_column(Enum(Decision))
    asset_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    comment: Mapped[Optional[str]] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(64))  # "shekhar" via dashboard, or "system"
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- publishing
class UploadJob(Timestamped, Base):
    __tablename__ = "upload_job"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    platform: Mapped[Platform] = mapped_column(Enum(Platform))
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    state: Mapped[UploadState] = mapped_column(Enum(UploadState))
    publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    privacy: Mapped[str] = mapped_column(String(16), default="private")
    external_video_id: Mapped[Optional[str]] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    request_log: Mapped[dict[str, Any]] = mapped_column(default=dict)


class PublishedVideo(Timestamped, Base):
    __tablename__ = "published_video"
    __table_args__ = (UniqueConstraint("platform", "external_video_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    platform: Mapped[Platform] = mapped_column(Enum(Platform))
    external_video_id: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(String(512))
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class AnalyticsSnapshot(Base):
    __tablename__ = "analytics_snapshot"
    __table_args__ = (UniqueConstraint("published_video_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    published_video_id: Mapped[int] = mapped_column(ForeignKey("published_video.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)  # only values the API returned
    unavailable: Mapped[dict[str, Any]] = mapped_column(default=dict)


# ---------------------------------------------------------------- system
class Job(Timestamped, Base):
    __tablename__ = "job"
    __table_args__ = (Index("ix_job_pick", "state", "next_run_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    state: Mapped[JobState] = mapped_column(Enum(JobState), default=JobState.queued)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lease_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    leased_by: Mapped[Optional[str]] = mapped_column(String(64))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON)


class QuotaUsage(Base):
    __tablename__ = "quota_usage"
    __table_args__ = (UniqueConstraint("day", "bucket"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date)  # in the quota's own reset time zone
    bucket: Mapped[str] = mapped_column(String(64))
    units: Mapped[int] = mapped_column(Integer, default=0)


class UsageReading(Base):
    __tablename__ = "usage_reading"
    id: Mapped[int] = mapped_column(primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    limit_name: Mapped[str] = mapped_column(String(64))  # claude_5h, claude_7d, vidiq_credits, ...
    percent_used: Mapped[Optional[float]] = mapped_column(Float)  # None = not readable
    source: Mapped[str] = mapped_column(String(128))
    note: Mapped[Optional[str]] = mapped_column(Text)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[Optional[int]] = mapped_column(Integer)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Setting(Timestamped, Base):
    __tablename__ = "setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
