"""Local HTTP API used by the dashboard. Decisions require the dashboard password."""
from __future__ import annotations

import hmac
from typing import Iterator, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings, get_settings
from ..db import make_engine, make_session_factory
from ..gates import GateError, STAGE_ORDER, decide, gate_status
from ..models import Base, Decision, Job, Project, Stage, UsageReading


class DecisionIn(BaseModel):
    stage: Stage
    decision: Decision
    reviewed_sha256: str
    comment: Optional[str] = None


def create_app(settings: Optional[Settings] = None,
               factory: Optional[sessionmaker[Session]] = None) -> FastAPI:
    settings = settings or get_settings()
    if factory is None:
        engine = make_engine(settings.database_url)
        Base.metadata.create_all(engine)  # migrations are the source of truth; this is a safety net
        factory = make_session_factory(engine)
    app = FastAPI(title="Kaarobarnama Studio", version="0.1.0")

    def db() -> Iterator[Session]:
        s = factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def require_password(x_dashboard_password: str = Header(default="")) -> None:
        if not hmac.compare_digest(x_dashboard_password, settings.dashboard_password):
            raise HTTPException(401, "wrong dashboard password")

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "publishing_enabled": settings.publishing_enabled,
                "daily_reels": settings.daily_reels}

    @app.get("/projects", dependencies=[Depends(require_password)])
    def projects(session: Session = Depends(db)) -> list[dict]:
        rows = session.scalars(select(Project).order_by(Project.id.desc()).limit(200)).all()
        return [{"id": p.id, "slug": p.slug, "format": p.format.value, "state": p.state.value,
                 "title_hi": p.candidate.brief.get("title_hi"),
                 "rank": p.candidate.rank} for p in rows]

    @app.get("/projects/{pid}/gates", dependencies=[Depends(require_password)])
    def gates(pid: int, session: Session = Depends(db)) -> list[dict]:
        p = session.get(Project, pid)
        if p is None:
            raise HTTPException(404)
        return [{"stage": g.stage.value, "approved": g.approved, "sha256": g.asset_sha256,
                 "reason": g.reason} for g in (gate_status(session, p, s) for s in STAGE_ORDER)]

    @app.post("/projects/{pid}/decisions", dependencies=[Depends(require_password)])
    def post_decision(pid: int, body: DecisionIn, session: Session = Depends(db)) -> dict:
        p = session.get(Project, pid)
        if p is None:
            raise HTTPException(404)
        try:
            row = decide(session, p, body.stage, body.decision, body.reviewed_sha256,
                         actor="shekhar", comment=body.comment)
        except GateError as e:
            raise HTTPException(409, str(e))
        return {"id": row.id, "state": p.state.value}

    @app.get("/jobs", dependencies=[Depends(require_password)])
    def jobs(session: Session = Depends(db)) -> list[dict]:
        rows = session.scalars(select(Job).order_by(Job.id.desc()).limit(100)).all()
        return [{"id": j.id, "type": j.type, "state": j.state.value, "attempts": j.attempts,
                 "next_run_at": j.next_run_at.isoformat(), "error": j.last_error} for j in rows]

    @app.get("/usage", dependencies=[Depends(require_password)])
    def usage(session: Session = Depends(db)) -> list[dict]:
        rows = session.scalars(select(UsageReading).order_by(UsageReading.id.desc()).limit(50)).all()
        return [{"limit": r.limit_name, "percent_used": r.percent_used, "source": r.source,
                 "note": r.note, "read_at": r.read_at.isoformat()} for r in rows]

    return app
