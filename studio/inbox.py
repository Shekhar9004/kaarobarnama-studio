"""Import the cloud tasks' daily output from the inbox repo into the database.

Layout written by the cloud tasks (one folder per day, IST date):

    inbox/2026-12-08/research.json    collected videos, snapshots, analyses
    inbox/2026-12-08/topics.json      10 ranked topic briefs
    inbox/2026-12-08/scripts/<slug>.json   Reel script drafts

Importing is idempotent: running it twice changes nothing the second time.
Metrics are copied as given; a missing metric stays missing.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .hashing import sha256_json, sha256_text
from .models import (
    AuditLog, Claim, Project, ProjectFormat, ProjectState, ResearchRun, Scene, ScriptVersion,
    Topic, TopicCandidate,
)

REQUIRED_BRIEF_KEYS = {"topic", "category", "rank", "title_hi", "angle", "hook", "facts", "confidence"}


class InboxError(ValueError):
    pass


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return s[:80] or "topic"


def _run(session: Session, day: date) -> ResearchRun:
    run = session.scalars(select(ResearchRun).where(ResearchRun.run_date == day)).first()
    if run is None:
        run = ResearchRun(run_date=day, status="imported")
        session.add(run)
        session.flush()
    return run


def import_topics(session: Session, day: date, data: dict[str, Any]) -> list[Project]:
    briefs = data.get("topics")
    if not isinstance(briefs, list) or not briefs:
        raise InboxError("topics.json has no topics")
    run = _run(session, day)
    projects = []
    for b in briefs:
        missing = REQUIRED_BRIEF_KEYS - set(b)
        if missing:
            raise InboxError(f"topic {b.get('topic')!r} missing {sorted(missing)}")
        for f in b["facts"]:
            if not f.get("source_url"):
                raise InboxError(f"fact without a source in {b['topic']!r}: {f.get('text')!r}")
        name = b["topic"].strip()
        topic = session.scalars(select(Topic).where(Topic.canonical_name == name)).first()
        if topic is None:
            topic = Topic(canonical_name=name, category=b["category"],
                          fingerprint=sha256_text(name.casefold())[:16])
            session.add(topic)
            session.flush()
        cand = session.scalars(select(TopicCandidate).where(
            TopicCandidate.run_id == run.id, TopicCandidate.topic_id == topic.id)).first()
        if cand is not None:
            projects.append(session.scalars(select(Project).where(
                Project.candidate_id == cand.id)).one())
            continue
        topic.times_proposed += 1
        topic.last_proposed_on = day
        cand = TopicCandidate(run_id=run.id, topic_id=topic.id, rank=int(b["rank"]), brief=b,
                              sha256=sha256_json(b), originality=b.get("originality"),
                              confidence=b["confidence"])
        session.add(cand)
        session.flush()
        fmt = ProjectFormat.long_form if b.get("format") == "long_form" else ProjectFormat.reel
        proj = Project(candidate_id=cand.id, format=fmt, state=ProjectState.topic_pending,
                       slug=f"{day.isoformat()}-{slugify(name)}")
        session.add(proj)
        session.flush()
        projects.append(proj)
    session.add(AuditLog(actor="system", action="inbox:topics", detail={"day": day.isoformat(),
                                                                        "count": len(briefs)}))
    session.flush()
    return projects


def import_script_draft(session: Session, project: Project, data: dict[str, Any]) -> ScriptVersion:
    """Store a cloud-drafted script. It stays a draft until both gates are passed."""
    text = data["text_hi"]
    digest = sha256_text(text)
    existing = session.scalars(select(ScriptVersion).where(
        ScriptVersion.project_id == project.id, ScriptVersion.sha256 == digest)).first()
    if existing:
        return existing
    last = session.scalars(select(ScriptVersion).where(ScriptVersion.project_id == project.id)
                           .order_by(ScriptVersion.version.desc())).first()
    sv = ScriptVersion(project_id=project.id, version=(last.version + 1) if last else 1,
                       text_hi=text, word_count=len(text.split()),
                       est_duration_seconds=int(data.get("est_duration_seconds") or 0),
                       parent_version=last.version if last else None,
                       change_request=data.get("change_request"), sha256=digest)
    session.add(sv)
    session.flush()
    for c in data.get("claims", []):
        session.add(Claim(script_version_id=sv.id, sentence=c["sentence"],
                          source_url=c.get("source_url")))
    for i, sc in enumerate(data.get("scenes", []), start=1):
        session.add(Scene(script_version_id=sv.id, number=sc.get("number", i),
                          start_seconds=sc.get("start_seconds"), narration=sc["narration"],
                          direction={k: v for k, v in sc.items()
                                     if k not in {"number", "start_seconds", "narration"}}))
    session.flush()
    return sv


def import_day(session: Session, inbox_dir: Path, day: date) -> dict[str, int]:
    folder = inbox_dir / day.isoformat()
    if not folder.is_dir():
        return {"research_videos": 0, "topics": 0, "scripts": 0}
    counts = {"research_videos": 0, "topics": 0, "scripts": 0}
    research_file = folder / "research.json"
    if research_file.exists():
        from .research.importer import import_research
        data = json.loads(research_file.read_text(encoding="utf-8"))
        import_research(session, data)
        counts["research_videos"] = len(data.get("videos", []))
    topics_file = folder / "topics.json"
    by_slug: dict[str, Project] = {}
    if topics_file.exists():
        projects = import_topics(session, day, json.loads(topics_file.read_text(encoding="utf-8")))
        counts["topics"] = len(projects)
        by_slug = {p.slug: p for p in projects}
    for f in sorted((folder / "scripts").glob("*.json")) if (folder / "scripts").is_dir() else []:
        data = json.loads(f.read_text(encoding="utf-8"))
        proj = by_slug.get(data.get("project_slug", "")) or session.scalars(
            select(Project).where(Project.slug == data.get("project_slug"))).first()
        if proj is None:
            raise InboxError(f"script {f.name} names unknown project {data.get('project_slug')!r}")
        import_script_draft(session, proj, data)
        counts["scripts"] += 1
    return counts
