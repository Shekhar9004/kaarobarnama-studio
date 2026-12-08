from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from studio.config import Settings
from studio.hashing import sha256_file
from studio.integrations.youtube import (
    ChannelVideo, FakeYouTubeClient, PublishingDisabled, RealYouTubeClient,
)
from studio.models import (
    Asset, ComplianceIssue, ComplianceReport, Package, ProjectState, Risk, UploadState,
)
from studio.uploader import run_upload
from tests.test_gates import walk_to_upload_approved

NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)


def test_defaults_are_safe(monkeypatch):
    for k in ("PUBLISHING_ENABLED", "ALLOW_IMMEDIATE_PUBLIC"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert s.publishing_enabled is False and s.allow_immediate_public is False


def test_real_client_cannot_be_created_in_tests(tmp_path):
    with pytest.raises(PublishingDisabled):
        RealYouTubeClient(publishing_enabled=True, oauth_client_file=tmp_path / "c.json")


@pytest.fixture
def ready(session, project, tmp_path):
    """A project with every gate approved and a real file on disk."""
    walk_to_upload_approved(session, project)
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"fake mp4 bytes")
    render = session.query(Asset).filter_by(kind="render").one()
    render.path, render.sha256 = str(video), sha256_file(video)
    pkg = session.query(Package).one()
    pkg.publish_at = NOW + timedelta(hours=10)
    # hashes changed -> re-approve video and upload through the normal gates
    from studio.gates import asset_changed, current_hash, decide
    from studio.models import Decision, Stage
    asset_changed(session, project, Stage.video, "real file attached")
    decide(session, project, Stage.video, Decision.approved,
           current_hash(session, project, Stage.video), "shekhar")
    decide(session, project, Stage.upload, Decision.approved,
           current_hash(session, project, Stage.upload), "shekhar")
    session.add(ComplianceReport(project_id=project.id, video_sha256=render.sha256,
                                 overall_risk=Risk.low, rules_checked_on=NOW.date()))
    session.flush()
    return project


def test_dry_run_never_calls_upload(session, ready):
    yt = FakeYouTubeClient()
    job = run_upload(session, ready, yt, publishing_enabled=False, allow_immediate_public=False, now=NOW)
    assert job.state is UploadState.dry_run, job.last_error
    assert [c for c, _ in yt.calls] == ["list_channel_videos"]
    assert ready.state is ProjectState.upload_approved


def test_missing_approval_blocks_upload(session, project):
    yt = FakeYouTubeClient()
    job = run_upload(session, project, yt, publishing_enabled=True, allow_immediate_public=False, now=NOW)
    assert job.state is UploadState.preflight_failed
    assert not any(c == "upload" for c, _ in yt.calls)


def test_open_high_risk_issue_blocks_upload(session, ready):
    rep = session.query(ComplianceReport).one()
    session.add(ComplianceIssue(report_id=rep.id, rule="unsourced_claim", severity=Risk.high,
                                evidence="₹500 crore claim has no source"))
    session.flush()
    session.refresh(rep)
    yt = FakeYouTubeClient()
    job = run_upload(session, ready, yt, publishing_enabled=True, allow_immediate_public=False, now=NOW)
    assert job.state is UploadState.preflight_failed and "high-risk" in job.last_error


def test_duplicate_title_on_channel_blocks_upload(session, ready):
    yt = FakeYouTubeClient(channel=[ChannelVideo("abc", "t", "public", None, None)])
    job = run_upload(session, ready, yt, publishing_enabled=True, allow_immediate_public=False, now=NOW)
    assert "same title" in job.last_error


def test_immediate_public_needs_both_switches(session, ready):
    session.query(Package).one().privacy = "public"
    yt = FakeYouTubeClient()
    job = run_upload(session, ready, yt, publishing_enabled=True, allow_immediate_public=True, now=NOW)
    assert "immediate public" in job.last_error


def test_enabled_upload_goes_private_and_scheduled(session, ready):
    yt = FakeYouTubeClient()
    job = run_upload(session, ready, yt, publishing_enabled=True, allow_immediate_public=False, now=NOW)
    assert job.state is UploadState.scheduled and job.external_video_id
    req = [a for c, a in yt.calls if c == "upload"][0]
    assert req.privacy == "private" and req.publish_at is not None
    assert ready.state is ProjectState.scheduled
    # running it again cannot upload twice
    job2 = run_upload(session, ready, yt, publishing_enabled=True, allow_immediate_public=False, now=NOW)
    assert job2.state is not UploadState.uploading
    assert sum(1 for c, _ in yt.calls if c == "upload") == 1
