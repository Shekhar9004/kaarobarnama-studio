from __future__ import annotations

import pytest

from studio.gates import (
    GateError, STAGE_ORDER, all_gates_approved, asset_changed, current_hash, decide,
    deliver_version,
)
from studio.inbox import import_script_draft
from studio.models import Asset, Decision, Package, Platform, ProjectState, Stage


def approve(session, p, stage):
    return decide(session, p, stage, Decision.approved, current_hash(session, p, stage), "shekhar")


def add_script(session, p, text="नमस्ते"):
    import_script_draft(session, p, {"text_hi": text, "scenes": [{"narration": text}]})


def add_audio(session, p, sha="a" * 64):
    session.add(Asset(project_id=p.id, kind="audio", path="x.mp3", sha256=sha,
                      generator_or_source="piper", scene_number=1))
    session.flush()


def add_render(session, p, sha="b" * 64):
    a = Asset(project_id=p.id, kind="render", path="x.mp4", sha256=sha, generator_or_source="renderer")
    session.add(a)
    session.flush()
    session.add(Package(project_id=p.id, platform=Platform.youtube_shorts, titles=["t"],
                        chosen_title="t", video_asset_id=a.id, sha256="c" * 64))
    session.flush()


def walk_to_upload_approved(session, p):
    approve(session, p, Stage.topic)
    add_script(session, p)
    deliver_version(session, p, Stage.script)
    approve(session, p, Stage.script)
    add_audio(session, p)
    deliver_version(session, p, Stage.voiceover)
    approve(session, p, Stage.voiceover)
    add_render(session, p)
    deliver_version(session, p, Stage.video)
    approve(session, p, Stage.video)
    approve(session, p, Stage.upload)


def test_full_walk_requires_every_gate(session, project):
    walk_to_upload_approved(session, project)
    assert project.state is ProjectState.upload_approved
    assert all_gates_approved(session, project) == []


def test_cannot_decide_at_a_gate_the_project_is_not_waiting_at(session, project):
    with pytest.raises(GateError):
        decide(session, project, Stage.script, Decision.approved, "x" * 64, "shekhar")


def test_system_can_never_approve(session, project):
    with pytest.raises(GateError):
        decide(session, project, Stage.topic, Decision.approved,
               current_hash(session, project, Stage.topic), "system")


def test_decision_on_stale_version_is_refused(session, project):
    with pytest.raises(GateError, match="changed after you opened it"):
        decide(session, project, Stage.topic, Decision.approved, "0" * 64, "shekhar")


def test_reject_stops_the_topic(session, project):
    decide(session, project, Stage.topic, Decision.rejected,
           current_hash(session, project, Stage.topic), "shekhar", "not for us")
    assert project.state is ProjectState.rejected
    with pytest.raises(GateError):
        deliver_version(session, project, Stage.script)


def test_request_changes_needs_a_comment_and_loops_back(session, project):
    approve(session, project, Stage.topic)
    add_script(session, project)
    deliver_version(session, project, Stage.script)
    h = current_hash(session, project, Stage.script)
    with pytest.raises(GateError):
        decide(session, project, Stage.script, Decision.changes_requested, h, "shekhar", "  ")
    decide(session, project, Stage.script, Decision.changes_requested, h, "shekhar", "shorter hook")
    assert project.state is ProjectState.script_changes_requested
    add_script(session, project, "नया संस्करण")
    deliver_version(session, project, Stage.script)
    assert project.state is ProjectState.script_pending
    assert current_hash(session, project, Stage.script) != h


def test_editing_an_approved_asset_clears_it_and_every_later_gate(session, project):
    walk_to_upload_approved(session, project)
    add_script(session, project, "संपादित स्क्रिप्ट")  # new script version after approval
    asset_changed(session, project, Stage.script, "script edited")
    assert project.state is ProjectState.script_pending
    not_ok = {g.stage for g in all_gates_approved(session, project)}
    assert not_ok == set(STAGE_ORDER[1:])


def test_changed_file_without_explicit_invalidation_still_fails_gate(session, project):
    walk_to_upload_approved(session, project)
    # A new render appears (hash changes) - approval no longer matches.
    for a in session.query(Asset).filter_by(kind="render"):
        a.is_current = False
    add_render(session, project, sha="d" * 64)
    stages = {g.stage for g in all_gates_approved(session, project)}
    assert Stage.video in stages and Stage.upload in stages
