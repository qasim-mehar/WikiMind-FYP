"""Compile run lifecycle: exclusion guard, heartbeat, stale-run recovery.

The canonical writer lock (``wikimind.db.locks.with_writer_lock``) is
transaction-scoped.  It serializes individual write transactions, but a
compile run interleaves LLM calls with many short write transactions, so two
concurrent runs on one project could both compile the same pending units and
pay twice.  Run exclusion therefore uses a second, *session-scoped* advisory
lock held for the whole run::

    pg_try_advisory_lock(key_hi, key_lo)

where ``(key_hi, key_lo)`` is the first 64 bits of
``sha256(RUN_GUARD_KEY_PREFIX + canonical_project_id)``.

The two locks live in disjoint key spaces and can never collide:

* the writer lock uses the single-bigint form ``pg_advisory_xact_lock(int8)``,
  which Postgres records with ``pg_locks.objsubid = 1``;
* the run guard uses the two-int4 form, recorded with
  ``pg_locks.objsubid = 2``.  ``writer_lock_held`` also filters on
  ``objsubid = 1``, so it never mistakes the guard for the writer lock.

The guard is session-scoped: it requires a **dedicated connection** for the
run (the CLI, ingest, and webapp all open their own).  A transaction-pooling
proxy or a connection returned to a pool mid-run breaks the assumption, and
the guard is only released by a successful unlock or when the backend exits.
Callers that keep a connection after a failed unlock should close it.

A run refreshes ``jobs.heartbeat_at`` between LLM calls.  At startup the next
run (which already holds the guard, so no live run can exist) marks rows whose
heartbeat is older than :data:`STALE_RUN_MINUTES` terminal instead of leaving
them ``running`` forever.  Recovery never deletes history: ``compile_runs``
becomes ``failed`` with a ``stats.reason`` and ``jobs`` becomes ``crashed``.

Known limits: a process that hangs while holding the guard blocks its
project until the backend dies (recovery cannot run without the guard).
During a mixed-version rollout, an old-code run holds no guard and beats no
heartbeat after job creation, so the stale threshold is what protects it.
"""

from __future__ import annotations

import hashlib
import struct
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import psycopg
from psycopg import pq

from ..db.locks import _lock_key, with_writer_lock
from ..integrity.events import RUN_FINISHED, emit_event
from ..integrity.jobs import set_job_state
from .errors import CompileRunInProgressError

# The guard's key namespace: one 64-bit key derived from this prefix plus the
# canonical project id, used in the two-int4 advisory form (objsubid = 2).
RUN_GUARD_KEY_PREFIX = "wikimind:compile-run:v1:"

# A running row with no heartbeat for this long is considered dead.  The
# pipeline beats every HEARTBEAT_INTERVAL_SECONDS around LLM calls, so this is
# many missed beats, and a genuinely long run with a live heartbeat is never
# recovered.
STALE_RUN_MINUTES = 60
HEARTBEAT_INTERVAL_SECONDS = 30.0

_STALE_REASON = f"stale run: no heartbeat for over {STALE_RUN_MINUTES} minutes"


def _scalar(row: Any) -> Any:
    """Read a one-column row under either tuple or ``dict_row`` factories."""

    if row is None:
        return None
    return next(iter(row.values())) if isinstance(row, dict) else row[0]


def _guard_key(project_id: UUID | str) -> tuple[int, int]:
    """The two signed int4 halves of the project's run-guard key."""

    payload = f"{RUN_GUARD_KEY_PREFIX}{_lock_key(project_id)}".encode()
    return struct.unpack(">ii", hashlib.sha256(payload).digest()[:8])


def _try_lock(conn: psycopg.Connection, key: tuple[int, int]) -> bool:
    return bool(
        _scalar(conn.execute("SELECT pg_try_advisory_lock(%s::int, %s::int)", key).fetchone())
    )


def _unlock(conn: psycopg.Connection, key: tuple[int, int], *, acquired: bool) -> bool:
    """Release the guard, retrying once after an aborted transaction.

    A failed statement leaves a non-autocommit connection in the aborted
    state, where the unlock itself is rejected.  Rolling back is the only way
    to make the connection usable again; session advisory locks survive the
    rollback, so the retry then releases the guard.  The rollback is only
    attempted when this guard was actually acquired -- never on a caller's
    transaction the guard did not touch.  If the connection is broken
    instead, the backend exit releases the lock.
    """

    try:
        return bool(
            _scalar(conn.execute("SELECT pg_advisory_unlock(%s::int, %s::int)", key).fetchone())
        )
    except psycopg.Error:
        if not acquired or conn.info.transaction_status != pq.TransactionStatus.INERROR:
            return False
        try:
            conn.rollback()
            return bool(
                _scalar(conn.execute("SELECT pg_advisory_unlock(%s::int, %s::int)", key).fetchone())
            )
        except psycopg.Error:
            return False


@contextmanager
def compile_run_guard(conn: psycopg.Connection, project_id: UUID | str) -> Iterator[None]:
    """Hold the project's session-scoped run guard for one compile run.

    Raises :class:`CompileRunInProgressError` without creating a run row or
    issuing an LLM call when another run already holds it.  The guard is per
    *session*, not per run: advisory locks are reentrant, so a second run on
    the same connection is not excluded -- callers must not share a
    connection between runs.
    """

    key = _guard_key(project_id)
    acquired = False
    try:
        acquired = _try_lock(conn, key)
        if not acquired:
            raise CompileRunInProgressError(
                f"another compile run is already in progress for project {_lock_key(project_id)}; "
                "wait for it to finish and retry"
            )
        yield
    finally:
        # Unlock even when acquisition failed: pg_advisory_unlock is a
        # harmless no-op then, and this closes the interrupt window between
        # the server granting the lock and Python recording it.
        _unlock(conn, key, acquired=acquired)


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """Rows terminalized by one :func:`recover_stale_runs` pass."""

    runs_failed: tuple[UUID, ...] = ()
    jobs_crashed: tuple[UUID, ...] = ()

    @property
    def recovered(self) -> int:
        return len(self.runs_failed) + len(self.jobs_crashed)


def recover_stale_runs(conn: psycopg.Connection, project_id: UUID | str) -> RecoveryReport:
    """Mark stale ``running`` compile rows terminal; never delete history.

    Callers MUST hold the run guard: that is what makes a ``running`` row with
    an old heartbeat provably dead rather than merely slow.  A ``compile_runs``
    row is stale when it is older than :data:`STALE_RUN_MINUTES` *and* has no
    live job (a long run whose heartbeat is fresh is protected).  Runs with no
    job row at all -- killed between the run insert and job creation -- are
    stale purely by age.  Stale compile jobs are marked ``crashed``.
    """

    with with_writer_lock(project_id, conn):
        stale_runs = [
            row["id"]
            for row in conn.execute(
                """
                SELECT r.id
                FROM compile_runs r
                WHERE r.project_id = %s
                  AND r.status = 'running'
                  AND r.started_at < now() - make_interval(mins => %s)
                  AND NOT EXISTS (
                      SELECT 1 FROM jobs j
                      WHERE j.project_id = r.project_id
                        AND j.kind = 'compile'
                        AND j.state = 'running'
                        AND j.payload->>'run_id' = r.id::text
                        AND coalesce(j.heartbeat_at, j.created_at)
                            >= now() - make_interval(mins => %s)
                  )
                ORDER BY r.started_at, r.id
                """,
                (project_id, STALE_RUN_MINUTES, STALE_RUN_MINUTES),
            ).fetchall()
        ]
        stale_jobs = [
            row["id"]
            for row in conn.execute(
                """
                SELECT id
                FROM jobs
                WHERE project_id = %s
                  AND kind = 'compile'
                  AND state = 'running'
                  AND coalesce(heartbeat_at, created_at)
                      < now() - make_interval(mins => %s)
                ORDER BY created_at, id
                """,
                (project_id, STALE_RUN_MINUTES),
            ).fetchall()
        ]
        for run_id in stale_runs:
            conn.execute(
                """
                UPDATE compile_runs
                SET status = 'failed', finished_at = now(),
                    stats = stats || jsonb_build_object('reason', %s::text)
                WHERE id = %s AND project_id = %s AND status = 'running'
                """,
                (_STALE_REASON, run_id, project_id),
            )
            # Close the audit trail: the dead run emitted RUN_STARTED but no
            # finish event, so an event replay would otherwise never see it end.
            emit_event(
                conn,
                project_id,
                RUN_FINISHED,
                {
                    "run_id": str(run_id),
                    "status": "failed",
                    "stats": {"reason": _STALE_REASON},
                    "recovered": True,
                },
            )
        for job_id in stale_jobs:
            set_job_state(conn, job_id, project_id, "crashed", {"reason": _STALE_REASON})
    return RecoveryReport(runs_failed=tuple(stale_runs), jobs_crashed=tuple(stale_jobs))


@dataclass(slots=True)
class RunHeartbeat:
    """Refresh ``jobs.heartbeat_at`` at most once per ``interval`` seconds.

    The write takes the canonical writer lock (it is a mutation of a
    project-scoped row) but is otherwise tiny; it runs between LLM calls,
    which is the point: a dead run stops beating while a slow one keeps its
    heartbeat fresh.  The interval clock is monotonic (correct for elapsed
    time); staleness is judged by the database's wall clock.
    """

    conn: psycopg.Connection
    project_id: UUID | str
    job_id: UUID | str
    interval: float = HEARTBEAT_INTERVAL_SECONDS
    clock: Callable[[], float] = time.monotonic
    _last: float = field(init=False)

    def __post_init__(self) -> None:
        self._last = self.clock()

    def beat(self, *, force: bool = False) -> bool:
        """Write a heartbeat if due; return whether the job row was updated."""

        now = self.clock()
        if not force and now - self._last < self.interval:
            return False
        with with_writer_lock(self.project_id, self.conn):
            cursor = self.conn.execute(
                "UPDATE jobs SET heartbeat_at = now() "
                "WHERE id = %s AND project_id = %s AND state = 'running'",
                (str(self.job_id), str(self.project_id)),
            )
        self._last = now
        return cursor.rowcount == 1


__all__ = [
    "HEARTBEAT_INTERVAL_SECONDS",
    "RUN_GUARD_KEY_PREFIX",
    "STALE_RUN_MINUTES",
    "RecoveryReport",
    "RunHeartbeat",
    "compile_run_guard",
    "recover_stale_runs",
]
