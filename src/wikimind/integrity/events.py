"""V2a: append-only audit-event writer for the frozen ``events`` table.

Events are emitted from the compile pipeline (run start/finish and the
per-unit commit).  The writer is deliberately tiny: no updates, no deletes,
and no writer lock of its own when called from inside ``commit_unit`` (which
already holds the canonical per-project lock).  Use :func:`emit_event_locked`
for standalone writes.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from wikimind.db.locks import with_writer_lock

RUN_STARTED = "compile.run_started"
RUN_FINISHED = "compile.run_finished"
UNIT_COMMITTED = "compile.unit_committed"
REMOVAL_COMPLETED = "integrity.removal_completed"
REMOVAL_REFUSED = "integrity.removal_refused"
DOCUMENT_RESTORED = "integrity.document_restored"
NODE_UPDATED = "node.updated"
# P10: human/process verification records and the freshness sweep's status
# transition.  There is no ``verified`` column; the event log is the record.
NODE_VERIFIED = "node.verified"
NODE_UNVERIFIED = "node.unverified"
NODE_FRESHNESS_STALE = "node.freshness_stale"
LINT_COMPLETED = "integrity.lint_completed"
CONVERSATION_CREATED = "conversation.created"
CONVERSATION_MESSAGE_APPENDED = "conversation.message_appended"
CONVERSATION_SUMMARY_UPDATED = "conversation.summary_updated"
CONVERSATION_BRIEF_UPDATED = "conversation.brief_updated"
CONVERSATION_ARCHIVED = "conversation.archived"
CONVERSATION_PROPOSAL_CREATED = "conversation.proposal_created"
CONVERSATION_PROPOSAL_DECIDED = "conversation.proposal_decided"
# CRM-1 P7 (contract §a): emitted when a G1 summary proposal is applied and
# the conversation's summary watermark advances into a memory node.
MEMORY_COMPACTED = "memory.compacted"

KNOWN_KINDS = frozenset(
    {
        RUN_STARTED,
        RUN_FINISHED,
        UNIT_COMMITTED,
        REMOVAL_COMPLETED,
        REMOVAL_REFUSED,
        DOCUMENT_RESTORED,
        NODE_UPDATED,
        NODE_VERIFIED,
        NODE_UNVERIFIED,
        NODE_FRESHNESS_STALE,
        LINT_COMPLETED,
        CONVERSATION_CREATED,
        CONVERSATION_MESSAGE_APPENDED,
        CONVERSATION_SUMMARY_UPDATED,
        CONVERSATION_BRIEF_UPDATED,
        CONVERSATION_ARCHIVED,
        CONVERSATION_PROPOSAL_CREATED,
        CONVERSATION_PROPOSAL_DECIDED,
        MEMORY_COMPACTED,
    }
)


def emit_event(
    conn: psycopg.Connection,
    project_id: UUID | str,
    kind: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Insert one event on ``conn``; the caller owns the transaction/lock.

    ``kind`` is validated against the known compile events so a typo cannot
    silently write an unusable audit row.  Unknown kinds raise ``ValueError``.
    """

    if not isinstance(kind, str) or kind not in KNOWN_KINDS:
        raise ValueError(f"unknown event kind {kind!r}; expected one of {sorted(KNOWN_KINDS)}")
    payload = {} if data is None else data
    if kind in {NODE_VERIFIED, NODE_UNVERIFIED}:
        actor = payload.get("actor")
        if not isinstance(actor, str) or not actor:
            raise ValueError(f"event {kind!r} requires an explicit actor")
    row = conn.execute(
        "INSERT INTO events (project_id, kind, data) VALUES (%s, %s, %s) RETURNING id",
        (str(project_id), kind, Jsonb(payload)),
    ).fetchone()
    return int(row["id"])


def emit_event_locked(
    project_id: UUID | str,
    kind: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Standalone writer: take the per-project lock in its own transaction."""

    with with_writer_lock(project_id) as conn:
        return emit_event(conn, project_id, kind, data)
