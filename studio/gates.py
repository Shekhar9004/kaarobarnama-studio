"""Approval gates. The only code that may move a project past a gate.

Rules enforced here (and tested):
- A decision applies only to the stage the project is currently waiting at.
- An approval is bound to the SHA-256 of the exact asset version reviewed.
- If an asset changes after approval, that approval and every later one are
  invalidated, and the project goes back to waiting at that stage.
- Nothing here is ever called by the scheduler or a timer; only by the
  dashboard on an explicit click.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .hashing import combine
from .models import (
    Approval, Asset, AuditLog, Decision, Package, Project, ProjectState, ScriptVersion,
    Stage, TopicCandidate,
)

STAGE_ORDER: list[Stage] = [Stage.topic, Stage.script, Stage.voiceover, Stage.video, Stage.upload]

PENDING: dict[Stage, ProjectState] = {
    Stage.topic: ProjectState.topic_pending,
    Stage.script: ProjectState.script_pending,
    Stage.voiceover: ProjectState.voiceover_pending,
    Stage.video: ProjectState.video_pending,
    Stage.upload: ProjectState.upload_pending,
}
CHANGES: dict[Stage, ProjectState] = {
    Stage.topic: ProjectState.topic_changes_requested,
    Stage.script: ProjectState.script_changes_requested,
    Stage.voiceover: ProjectState.voiceover_changes_requested,
    Stage.video: ProjectState.video_changes_requested,
    Stage.upload: ProjectState.upload_changes_requested,
}
# Where a project goes after its gate is approved.
AFTER_APPROVAL: dict[Stage, ProjectState] = {
    Stage.topic: ProjectState.script_generating,
    Stage.script: ProjectState.voiceover_generating,
    Stage.voiceover: ProjectState.producing,
    Stage.video: ProjectState.upload_pending,  # package is built during production
    Stage.upload: ProjectState.upload_approved,
}
# States in which the generator for a stage is allowed to deliver a new version.
GENERATING: dict[Stage, set[ProjectState]] = {
    Stage.topic: {ProjectState.topic_changes_requested},
    Stage.script: {ProjectState.script_generating, ProjectState.script_changes_requested},
    Stage.voiceover: {ProjectState.voiceover_generating, ProjectState.voiceover_changes_requested},
    Stage.video: {ProjectState.producing, ProjectState.video_changes_requested},
    Stage.upload: {ProjectState.upload_changes_requested},
}


class GateError(Exception):
    """Raised when a decision or transition would break a gate rule."""


@dataclass(frozen=True)
class GateStatus:
    stage: Stage
    approved: bool
    asset_sha256: Optional[str]
    reason: str


# ------------------------------------------------------------------ hashes
def current_hash(session: Session, project: Project, stage: Stage) -> Optional[str]:
    """SHA-256 of the version of a stage's asset that is current right now."""
    if stage is Stage.topic:
        cand = session.get(TopicCandidate, project.candidate_id)
        return cand.sha256 if cand else None
    if stage is Stage.script:
        sv = session.scalars(
            select(ScriptVersion).where(ScriptVersion.project_id == project.id)
            .order_by(ScriptVersion.version.desc()).limit(1)
        ).first()
        return sv.sha256 if sv else None
    if stage is Stage.voiceover:
        hashes = session.scalars(
            select(Asset.sha256).where(
                Asset.project_id == project.id, Asset.kind == "audio", Asset.is_current.is_(True)
            ).order_by(Asset.scene_number, Asset.id)
        ).all()
        return combine(hashes) if hashes else None
    if stage is Stage.video:
        render = session.scalars(
            select(Asset).where(
                Asset.project_id == project.id, Asset.kind == "render", Asset.is_current.is_(True)
            ).order_by(Asset.id.desc()).limit(1)
        ).first()
        return render.sha256 if render else None
    if stage is Stage.upload:
        pkgs = session.scalars(
            select(Package.sha256).where(Package.project_id == project.id, Package.is_current.is_(True))
            .order_by(Package.platform)
        ).all()
        video = current_hash(session, project, Stage.video)
        if not pkgs or not video:
            return None
        return combine([video, *pkgs])
    raise ValueError(stage)


def latest_decision(session: Session, project_id: int, stage: Stage) -> Optional[Approval]:
    return session.scalars(
        select(Approval).where(Approval.project_id == project_id, Approval.stage == stage)
        .order_by(Approval.id.desc()).limit(1)
    ).first()


def gate_status(session: Session, project: Project, stage: Stage) -> GateStatus:
    now_hash = current_hash(session, project, stage)
    last = latest_decision(session, project.id, stage)
    if last is None:
        return GateStatus(stage, False, now_hash, "no decision yet")
    if last.decision is not Decision.approved:
        return GateStatus(stage, False, now_hash, f"last decision: {last.decision.value}")
    if now_hash is None or last.asset_sha256 != now_hash:
        return GateStatus(stage, False, now_hash, "asset changed since approval")
    return GateStatus(stage, True, now_hash, "approved for current version")


def all_gates_approved(session: Session, project: Project) -> list[GateStatus]:
    """Returns the gates that are NOT approved for the current versions (empty = all good)."""
    return [g for g in (gate_status(session, project, s) for s in STAGE_ORDER) if not g.approved]


# ------------------------------------------------------------------ decisions
def _waiting_stage(project: Project) -> Optional[Stage]:
    for stage, state in PENDING.items():
        if project.state is state:
            return stage
    return None


def _record(session: Session, project: Project, stage: Stage, decision: Decision,
            asset_hash: Optional[str], comment: Optional[str], actor: str) -> Approval:
    row = Approval(project_id=project.id, stage=stage, decision=decision,
                   asset_sha256=asset_hash, comment=comment, actor=actor)
    session.add(row)
    session.add(AuditLog(actor=actor, action=f"{stage.value}:{decision.value}",
                         project_id=project.id, detail={"sha256": asset_hash, "comment": comment}))
    return row


def decide(session: Session, project: Project, stage: Stage, decision: Decision,
           reviewed_sha256: str, actor: str, comment: Optional[str] = None) -> Approval:
    """Record your decision on the stage the project is waiting at.

    `reviewed_sha256` is the hash the dashboard showed you. If the asset changed
    in the meantime, the decision is refused, so you never approve something you
    did not see.
    """
    if actor == "system":
        raise GateError("the system cannot make approval decisions")
    if decision is Decision.invalidated:
        raise GateError("invalidation is recorded by the system only")
    waiting = _waiting_stage(project)
    if waiting is not stage:
        raise GateError(f"project is not waiting at the {stage.value} gate (state: {project.state.value})")
    now_hash = current_hash(session, project, stage)
    if now_hash is None:
        raise GateError(f"no {stage.value} asset exists to decide on")
    if reviewed_sha256 != now_hash:
        raise GateError("the asset changed after you opened it; please review the new version")
    if decision is Decision.changes_requested and not (comment and comment.strip()):
        raise GateError("say what should change")

    row = _record(session, project, stage, decision, now_hash, comment, actor)
    if decision is Decision.approved:
        if stage is Stage.upload:
            missing = [g for g in all_gates_approved(session, project) if g.stage is not Stage.upload]
            if missing:
                raise GateError("earlier gates are not approved for the current versions: "
                                + ", ".join(g.stage.value for g in missing))
        project.state = AFTER_APPROVAL[stage]
    elif decision is Decision.changes_requested:
        project.state = CHANGES[stage]
    elif decision is Decision.rejected:
        project.state = ProjectState.rejected
    session.flush()
    return row


# ------------------------------------------------------------------ generator side
def deliver_version(session: Session, project: Project, stage: Stage) -> None:
    """Called by a generator after it stores a new version for `stage`.

    Moves the project to wait at that gate. Never approves anything.
    """
    if project.state not in GENERATING[stage]:
        raise GateError(f"{stage.value} output not expected in state {project.state.value}")
    project.state = PENDING[stage]
    session.flush()


def asset_changed(session: Session, project: Project, stage: Stage, reason: str) -> None:
    """An approved asset was edited or regenerated outside the normal loop.

    Invalidates the approval for `stage` and every later stage and puts the
    project back at the `stage` gate.
    """
    if project.state in (ProjectState.uploading, ProjectState.scheduled, ProjectState.published):
        raise GateError("cannot change assets of a video that is uploading or already on YouTube")
    idx = STAGE_ORDER.index(stage)
    for later in STAGE_ORDER[idx:]:
        last = latest_decision(session, project.id, later)
        if last is not None and last.decision is Decision.approved:
            _record(session, project, later, Decision.invalidated, last.asset_sha256, reason, "system")
    project.state = PENDING[stage]
    session.flush()
