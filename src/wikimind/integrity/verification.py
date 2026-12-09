"""P10: human/process verification records as append-only audit events.

The schema has no ``verified`` column and P10 adds none: a verification is a
row in the frozen ``events`` table, and every derived view (``verified_at``,
freshness, trust tier) is computed from the latest event.  Nothing here is a
confidence score, and no agent may verify a page implicitly: the actor is an
explicit ``human:<id>`` or ``process:<id>`` string, validated on every write.

Two properties keep a verification honest:

- it is **bound to the node version it checked** (``node_version_id`` in the
  payload); once the node has a newer current version, the verification no
  longer applies and must be repeated;
- its timestamp may not be in the future (small clock-skew tolerance only), so
  a backdated or future-dated event cannot pin freshness at 100 forever.

The actor label is an audit identity, not an authentication boundary: anyone
who can write to the database can forge an event.  Reads therefore also
require a well-formed actor before counting an event as a verification.

Events are project-scoped through the node that owns them: the node's
``project_id`` is resolved once, and every read filters on it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg

from wikimind.db.locks import with_writer_lock

from .events import NODE_UNVERIFIED, NODE_VERIFIED, emit_event

VERIFICATION_KINDS = frozenset({NODE_VERIFIED, NODE_UNVERIFIED})
ACTOR_PATTERN = re.compile(r"^(?:human|process):[A-Za-z0-9][A-Za-z0-9._@+-]*$")
CLOCK_SKEW_TOLERANCE = timedelta(minutes=5)


def canonical_id(value: UUID | str, *, what: str = "id") -> str:
    """Canonical lowercase text for a UUID; anything else is a loud error."""

    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{what} must be a UUID, got {value!r}") from exc


def normalize_at(
    at: datetime,
    *,
    now: datetime | None = None,
    tolerance: timedelta = CLOCK_SKEW_TOLERANCE,
) -> datetime:
    """Return ``at`` as an aware UTC datetime and refuse the far future.

    Naive input is taken as UTC.  A timestamp more than ``tolerance`` past
    ``now`` is rejected: a future-dated verification would otherwise sit at
    age zero (and therefore at full freshness) until that date arrives.
    """

    if not isinstance(at, datetime):
        raise TypeError(f"verification timestamp must be a datetime, got {type(at).__name__}")
    when = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    current = now or datetime.now(UTC)
    current = current.replace(tzinfo=UTC) if current.tzinfo is None else current.astimezone(UTC)
    if when > current + tolerance:
        raise ValueError(
            f"verification timestamp {when.isoformat()} is in the future "
            f"(now {current.isoformat()}, tolerance {tolerance})"
        )
    return when


def validate_actor(actor: str) -> str:
    """Return the actor unchanged when it is explicit and well formed, else raise.

    There is deliberately no default actor: an agent cannot verify a page by
    omitting the flag, and ``agent:...`` identities are refused even though
    they are explicit.  The identity alphabet is deliberately narrow so
    whitespace, zero-width characters and homoglyphs cannot hide in it.
    """

    if not isinstance(actor, str) or not actor:
        raise ValueError("verification requires an explicit actor: human:<id> or process:<id>")
    if ACTOR_PATTERN.fullmatch(actor) is not None:
        return actor
    if actor.startswith("agent:"):
        raise ValueError(
            f"actor {actor!r} is not allowed; agents may not verify pages on their own "
            "(use human:<id> or process:<id>)"
        )
    raise ValueError(
        f"actor {actor!r} is not allowed; use human:<id> or process:<id> "
        "(letters, digits and . _ @ + - after the prefix)"
    )


def _node_identity(conn: psycopg.Connection, node_id: UUID | str) -> tuple[UUID, str]:
    """Resolve a node's project and slug by its UUID primary key."""

    canonical = canonical_id(node_id, what="node_id")
    row = conn.execute(
        "SELECT project_id, slug FROM nodes WHERE id = %s",
        (canonical,),
    ).fetchone()
    if row is None:
        raise ValueError(f"node {canonical} not found")
    return UUID(str(row["project_id"])), str(row["slug"])


def _current_version(conn: psycopg.Connection, node_id: UUID | str) -> str | None:
    """The node's current version id, read fresh (used under the writer lock)."""

    row = conn.execute(
        "SELECT current_version_id FROM nodes WHERE id = %s",
        (canonical_id(node_id, what="node_id"),),
    ).fetchone()
    if row is None:
        raise ValueError(f"node {node_id} not found")
    version = row["current_version_id"]
    return None if version is None else str(version)


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    """The latest applicable verification event for one node."""

    event_id: int
    node_id: str
    node_version_id: str | None
    kind: str
    actor: str
    at: datetime
    note: str | None

    @property
    def verified(self) -> bool:
        """A verification only counts with a well-formed human/process actor."""

        return self.kind == NODE_VERIFIED and ACTOR_PATTERN.fullmatch(self.actor) is not None

    def to_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "node_id": self.node_id,
            "node_version_id": self.node_version_id,
            "kind": self.kind,
            "verified": self.verified,
            "actor": self.actor,
            "at": self.at.isoformat(),
            "note": self.note,
        }


def _decode(row: dict) -> VerificationRecord:
    data = row["data"] if isinstance(row["data"], dict) else {}
    created = row["created_at"]
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    raw_at = data.get("at")
    try:
        at = datetime.fromisoformat(str(raw_at)) if raw_at else created
    except ValueError:
        # A hand-written/malformed event still has the append timestamp.
        at = created
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    if at > created + CLOCK_SKEW_TOLERANCE:
        # Only a raw write can get here; a future date must not pin freshness
        # at 100 until it arrives.
        at = created
    version = data.get("node_version_id")
    return VerificationRecord(
        event_id=int(row["id"]),
        node_id=str(row["node_id"]),
        node_version_id=None if version is None else str(version),
        kind=str(row["kind"]),
        actor=str(data.get("actor", "")),
        at=at,
        note=None if data.get("note") is None else str(data["note"]),
    )


def _record(
    conn: psycopg.Connection,
    node_id: UUID | str,
    actor: str,
    at: datetime,
    kind: str,
    note: str | None,
) -> int:
    actor = validate_actor(actor)
    when = normalize_at(at)
    project_id, slug = _node_identity(conn, node_id)
    with with_writer_lock(project_id, conn):
        # Re-read the version under the lock: a concurrent render between the
        # first read and the lock would otherwise bind the event to a version
        # that is already superseded.
        version_id = _current_version(conn, node_id)
        payload = {
            "node_id": canonical_id(node_id, what="node_id"),
            "node_slug": slug,
            "node_version_id": version_id,
            "actor": actor,
            "at": when.isoformat(),
            "note": note,
        }
        return emit_event(conn, project_id, kind, payload)


def record_verification(
    conn: psycopg.Connection,
    node_id: UUID | str,
    actor: str,
    at: datetime,
    note: str | None = None,
) -> int:
    """Append a ``node.verified`` event for ``node_id``; returns the event id.

    ``actor`` must be explicit (``human:<id>`` or ``process:<id>``); the write
    takes the per-project writer lock and never mutates an existing row.  The
    event is bound to the node's current version.
    """

    return _record(conn, node_id, actor, at, NODE_VERIFIED, note)


def record_unverification(
    conn: psycopg.Connection,
    node_id: UUID | str,
    actor: str,
    at: datetime,
    note: str | None = None,
) -> int:
    """Append a ``node.unverified`` event (a human retracting a verification)."""

    return _record(conn, node_id, actor, at, NODE_UNVERIFIED, note)


# A verification applies only while the version it checked is still current.
_APPLICABLE = """
    e.project_id = %s
    AND e.kind = ANY(%s)
    AND n.id::text = e.data->>'node_id'
    AND n.project_id = e.project_id
    AND e.data->>'node_version_id' IS NOT DISTINCT FROM n.current_version_id::text
"""


def latest_verification(
    conn: psycopg.Connection, node_id: UUID | str, *, project_id: UUID | str | None = None
) -> VerificationRecord | None:
    """The latest applicable verification event for one node, or ``None``.

    "Latest" is append order (event id), matching the append-only log, not the
    caller-supplied timestamp; ``project_id`` is resolved from the node when
    not supplied so the read is always project-scoped.
    """

    canonical = canonical_id(node_id, what="node_id")
    project = (
        canonical_id(project_id, what="project_id")
        if project_id is not None
        else str(_node_identity(conn, canonical)[0])
    )
    row = conn.execute(
        f"""
        SELECT e.id, e.kind, e.data, e.created_at, n.id::text AS node_id
        FROM events e
        JOIN nodes n ON n.id::text = e.data->>'node_id' AND n.project_id = e.project_id
        WHERE {_APPLICABLE} AND n.id = %s
        ORDER BY e.id DESC
        LIMIT 1
        """,
        (project, sorted(VERIFICATION_KINDS), canonical),
    ).fetchone()
    return None if row is None else _decode(row)


def latest_verifications(
    conn: psycopg.Connection, project_id: UUID | str
) -> dict[str, VerificationRecord]:
    """Latest applicable verification per node for a whole project (one query)."""

    rows = conn.execute(
        f"""
        SELECT DISTINCT ON (n.id) e.id, e.kind, e.data, e.created_at, n.id::text AS node_id
        FROM events e
        JOIN nodes n ON n.id::text = e.data->>'node_id' AND n.project_id = e.project_id
        WHERE {_APPLICABLE}
        ORDER BY n.id, e.id DESC
        """,
        (canonical_id(project_id, what="project_id"), sorted(VERIFICATION_KINDS)),
    ).fetchall()
    return {str(row["node_id"]): _decode(row) for row in rows}


def verified_at(
    conn: psycopg.Connection, node_id: UUID | str, *, project_id: UUID | str | None = None
) -> datetime | None:
    """Timestamp of the latest verification, or ``None`` if unverified.

    A later ``node.unverified`` event clears it, and a newer node version makes
    an older verification inapplicable; nothing is stored per node.
    """

    record = latest_verification(conn, node_id, project_id=project_id)
    if record is None or not record.verified:
        return None
    return record.at
