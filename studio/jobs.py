"""Database-backed job queue. Survives restarts; every job runs at most once per key.

A job is claimed with a lease. If the PC shuts down mid-job, the lease expires
and the next worker start picks the job up again. Handlers must be idempotent.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Job, JobState

log = logging.getLogger(__name__)

Handler = Callable[[Session, Job], Optional[dict[str, Any]]]


class RetryableError(Exception):
    """Network errors, 5xx, timeouts: try again later."""


class PermanentError(Exception):
    """Bad input, 4xx, missing credentials: fail now and show the error."""


class Paused(Exception):
    """Usage guard or quota says stop. The job waits until `resume_at`."""

    def __init__(self, reason: str, resume_at: datetime):
        super().__init__(reason)
        self.reason = reason
        self.resume_at = resume_at


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    # SQLite returns naive datetimes; everything we store is UTC.
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def enqueue(session: Session, type_: str, key: str, payload: Optional[dict[str, Any]] = None,
            run_at: Optional[datetime] = None, max_attempts: int = 5) -> Job:
    """Add a job unless one with the same idempotency key already exists."""
    existing = session.scalars(select(Job).where(Job.idempotency_key == key)).first()
    if existing:
        return existing
    job = Job(type=type_, idempotency_key=key, payload=payload or {},
              next_run_at=run_at or _now(), max_attempts=max_attempts)
    try:
        with session.begin_nested():
            session.add(job)
    except IntegrityError:  # another process enqueued it first
        return session.scalars(select(Job).where(Job.idempotency_key == key)).one()
    return job


def claim(session: Session, worker_id: str, lease: timedelta = timedelta(minutes=15),
          now: Optional[datetime] = None) -> Optional[Job]:
    now = now or _now()
    candidates = session.scalars(
        select(Job).where(
            or_(
                (Job.state.in_([JobState.queued, JobState.paused])) & (Job.next_run_at <= now),
                (Job.state == JobState.running) & (Job.lease_until <= now),
            )
        ).order_by(Job.next_run_at, Job.id).limit(5)
    ).all()
    for job in candidates:
        # Compare-and-set so two workers can never take the same job.
        res = session.execute(
            update(Job).where(Job.id == job.id, Job.state == job.state,
                              Job.attempts == job.attempts)
            .values(state=JobState.running, lease_until=now + lease, leased_by=worker_id,
                    attempts=Job.attempts + 1)
        )
        if res.rowcount == 1:
            session.flush()
            session.refresh(job)
            return job
    return None


def backoff(attempt: int) -> timedelta:
    return timedelta(minutes=min(2 ** attempt, 60))


def run_one(session: Session, handlers: dict[str, Handler], worker_id: str,
            now: Optional[datetime] = None) -> Optional[Job]:
    job = claim(session, worker_id, now=now)
    if job is None:
        return None
    now = now or _now()
    handler = handlers.get(job.type)
    try:
        if handler is None:
            raise PermanentError(f"no handler for job type {job.type!r}")
        job.result = handler(session, job)
        job.state = JobState.done
        job.last_error = None
    except Paused as p:
        job.state = JobState.paused
        job.attempts -= 1  # a pause is not a failed attempt
        job.next_run_at = p.resume_at
        job.last_error = f"paused: {p.reason}"
    except RetryableError as e:
        job.last_error = str(e)
        if job.attempts >= job.max_attempts:
            job.state = JobState.failed
        else:
            job.state = JobState.queued
            job.next_run_at = now + backoff(job.attempts)
    except Exception as e:  # PermanentError and anything unexpected
        log.exception("job %s (%s) failed", job.id, job.type)
        job.state = JobState.failed
        job.last_error = f"{type(e).__name__}: {e}"
    job.lease_until = None
    session.flush()
    return job
