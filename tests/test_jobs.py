from __future__ import annotations

from datetime import datetime, timedelta, timezone

from studio.jobs import _aware, Paused, PermanentError, RetryableError, claim, enqueue, run_one
from studio.models import JobState

T0 = datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)


def test_enqueue_is_idempotent(session):
    a = enqueue(session, "x", "k1", run_at=T0)
    b = enqueue(session, "x", "k1", run_at=T0)
    assert a.id == b.id


def test_expired_lease_is_picked_up_after_restart(session):
    enqueue(session, "x", "k", run_at=T0)
    job = claim(session, "w1", lease=timedelta(minutes=5), now=T0)
    assert job and job.state is JobState.running
    assert claim(session, "w2", now=T0 + timedelta(minutes=1)) is None  # still leased
    again = claim(session, "w2", now=T0 + timedelta(minutes=6))  # w1 "crashed"
    assert again and again.id == job.id and again.leased_by == "w2" and again.attempts == 2


def test_retryable_then_permanent_failure(session):
    calls = []

    def flaky(_s, _j):
        calls.append(1)
        raise RetryableError("timeout")

    enqueue(session, "flaky", "k", run_at=T0, max_attempts=2)
    j = run_one(session, {"flaky": flaky}, "w", now=T0)
    assert j.state is JobState.queued and _aware(j.next_run_at) > T0
    j = run_one(session, {"flaky": flaky}, "w", now=T0 + timedelta(hours=2))
    assert j.state is JobState.failed and "timeout" in j.last_error

    def bad(_s, _j):
        raise PermanentError("missing key")

    enqueue(session, "bad", "k2", run_at=T0)
    j = run_one(session, {"bad": bad}, "w", now=T0)
    assert j.state is JobState.failed and j.attempts == 1


def test_pause_does_not_count_as_attempt(session):
    def guarded(_s, _j):
        raise Paused("claude_5h at 85%", T0 + timedelta(hours=3))

    enqueue(session, "g", "k", run_at=T0)
    j = run_one(session, {"g": guarded}, "w", now=T0)
    assert j.state is JobState.paused and j.attempts == 0
    assert claim(session, "w", now=T0 + timedelta(hours=1)) is None
    assert claim(session, "w", now=T0 + timedelta(hours=3, minutes=1)) is not None


def test_done_job_never_runs_twice(session):
    n = []
    enqueue(session, "once", "k", run_at=T0)
    run_one(session, {"once": lambda s, j: n.append(1)}, "w", now=T0)
    enqueue(session, "once", "k", run_at=T0)
    assert run_one(session, {"once": lambda s, j: n.append(1)}, "w", now=T0) is None
    assert n == [1]
