"""P10: deterministic freshness scoring and derived trust tiers.

Freshness is *computed*, never stored.  The schema has no ``stale_after`` or
``verified`` column and this module adds none: a score is a pure function of
timestamps, provenance counts and verification events, and the only persisted
effects are an optional ``nodes.status`` transition (``--apply``) and its
audit event.

The model (all constants are module-level and documented):

- **Age decay.**  A page's recency decays exponentially with a half-life that
  depends on its volatility class: ``hot`` 30 days, ``warm`` 180 days,
  ``cold`` 730 days.  ``decay(age) = 100 * 0.5 ** (age / half_life)``.
- **Governing age.**  ``age = max(version_age, newest_source_age)``: a page is
  only as fresh as its oldest governing timestamp, so a new source can raise
  the score toward the version-age cap but never above it.  ``node_versions``
  has no timestamp column, so the sweep derives ``version_age`` from the
  current version's ``created_by_job`` timestamp when present and falls back
  to ``nodes.created_at`` otherwise (documented proxy; see the sweep
  docstring).
- **Corroboration.**  ``+5`` per independent source beyond the first, capped
  at ``+10``.  Independence is distinct source content
  (``documents.sha256``): the same paper re-ingested under another
  parser/prompt/model is another row but the same source.
- **Contradictions.**  ``-20`` per distinct ``contradicts`` edge touching the
  page (incident edge, or an edge whose provenance claim appears in the
  page's ledger), capped at ``-40``.
- **Verification floor.**  A human/process verification refreshes the recency
  term: ``recency = max(recency, decay(verified_age))``.  Corroboration and
  contradiction adjustments still apply afterwards, so a verification never
  erases a recorded conflict, and nothing is stored on the node.
- **Clamp and rounding.**  The result is clamped to ``[0, 100]`` and rounded
  to four decimals, so the value is reproducible across runs.

Classification: ``fresh`` at or above ``Thresholds.fresh_min`` (default 70),
``due`` at or above ``due_min`` (default 40), ``stale`` below.  Archived and
retracted pages are never classified ``fresh``: they are excluded from
answers, not merely out of date.

Trust tiers are derived from evidence, never stored:

======================  =====================================================
Condition (in order)     Tier
======================  =====================================================
archived or retracted   low   (never high, whatever the evidence)
>= 2 contradictions     low
status is not active    medium when it has a source, else low (capped)
exactly 1 contradiction medium (contested can never be high)
verified + >=2 sources  high
>= 1 source             medium
no source (memory)      low
======================  =====================================================

The schema carries no source-credibility field, so the corroboration count is
the only credibility signal available; that gap is documented rather than
invented.  Nothing in this module writes a confidence float anywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

import psycopg

from wikimind.db.locks import with_writer_lock

from .events import NODE_FRESHNESS_STALE, emit_event
from .model import IntegrityReport
from .verification import VerificationRecord, canonical_id, latest_verifications

Volatility = Literal["hot", "warm", "cold"]
Classification = Literal["fresh", "due", "stale"]
TrustTier = Literal["high", "medium", "low"]

VOLATILITY_HALF_LIFE_DAYS: dict[str, float] = {"hot": 30.0, "warm": 180.0, "cold": 730.0}
DEFAULT_VOLATILITY_BY_TYPE: dict[str, Volatility] = {
    "citation": "cold",
    "entity": "warm",
    "concept": "warm",
    "synthetic": "warm",
    "memory": "hot",
}
CORROBORATION_PER_SOURCE = 5.0
CORROBORATION_CAP = 10.0
CONTRADICTION_PENALTY = 20.0
CONTRADICTION_PENALTY_CAP = 40.0
NODE_STATUSES = frozenset({"active", "stale", "superseded", "archived", "retracted"})


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Classification cut-offs; ``fresh_min >= due_min`` is required."""

    fresh_min: float = 70.0
    due_min: float = 40.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.due_min <= self.fresh_min <= 100.0:
            raise ValueError(
                "thresholds must satisfy 0 <= due_min <= fresh_min <= 100 "
                f"(got due={self.due_min}, fresh={self.fresh_min})"
            )


DEFAULT_THRESHOLDS = Thresholds()


def parse_thresholds(text: str) -> Thresholds:
    """Parse ``"fresh,due"`` (e.g. ``"70,40"``) into :class:`Thresholds`."""

    parts = [part.strip() for part in str(text).split(",")]
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"thresholds must be 'fresh,due', got {text!r}")
    try:
        fresh_min, due_min = (float(part) for part in parts)
    except ValueError as exc:
        raise ValueError(f"thresholds must be numeric, got {text!r}") from exc
    return Thresholds(fresh_min=fresh_min, due_min=due_min)


@dataclass(frozen=True, slots=True)
class FreshnessInputs:
    """Everything the pure score needs; ages are in days and may be fractional."""

    version_age_days: float
    newest_source_age_days: float | None
    source_count: int
    contradiction_count: int
    verified_age_days: float | None
    volatility: Volatility = "warm"

    def __post_init__(self) -> None:
        for name, value in (
            ("version_age_days", self.version_age_days),
            ("newest_source_age_days", self.newest_source_age_days),
            ("verified_age_days", self.verified_age_days),
        ):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            if value is not None and value < 0:
                raise ValueError(f"{name} must be >= 0")
        if self.source_count < 0 or self.contradiction_count < 0:
            raise ValueError("source_count and contradiction_count must be >= 0")
        volatility_half_life(self.volatility)


def volatility_half_life(volatility: str) -> float:
    """Half-life in days for a volatility class (``hot``/``warm``/``cold``)."""

    try:
        return VOLATILITY_HALF_LIFE_DAYS[volatility]
    except KeyError:
        raise ValueError(
            f"unknown volatility {volatility!r}; expected one of "
            f"{sorted(VOLATILITY_HALF_LIFE_DAYS)}"
        ) from None


def decay(age_days: float, half_life_days: float) -> float:
    """Exponential half-life decay from 100: ``100 * 0.5 ** (age / half_life)``."""

    if not math.isfinite(age_days) or not math.isfinite(half_life_days):
        raise ValueError("age and half-life must be finite")
    if age_days < 0 or half_life_days <= 0:
        raise ValueError("age must be >= 0 and the half-life must be > 0")
    return 100.0 * 0.5 ** (age_days / half_life_days)


def freshness_score(inputs: FreshnessInputs) -> float:
    """Deterministic freshness in ``[0, 100]`` for one page (see module table)."""

    half_life = volatility_half_life(inputs.volatility)
    age = inputs.version_age_days
    if inputs.newest_source_age_days is not None:
        age = max(age, inputs.newest_source_age_days)
    recency = decay(age, half_life)
    if inputs.verified_age_days is not None:
        # Verification refreshes the recency term only: corroboration and
        # recorded contradictions still adjust the result below.
        recency = max(recency, decay(inputs.verified_age_days, half_life))
    recency += min(CORROBORATION_CAP, CORROBORATION_PER_SOURCE * max(0, inputs.source_count - 1))
    recency -= min(CONTRADICTION_PENALTY_CAP, CONTRADICTION_PENALTY * inputs.contradiction_count)
    return round(min(100.0, max(0.0, recency)), 4)


def classify(
    score: float,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    *,
    status: str | None = None,
) -> Classification:
    """Map a score to ``fresh|due|stale``; archived/retracted are never fresh."""

    if not 0.0 <= score <= 100.0:
        raise ValueError(f"score must be in [0, 100], got {score}")
    if score >= thresholds.fresh_min:
        result: Classification = "fresh"
    elif score >= thresholds.due_min:
        result = "due"
    else:
        result = "stale"
    if status in ("archived", "retracted") and result == "fresh":
        return "due"
    return result


@dataclass(frozen=True, slots=True)
class TrustSignals:
    """The evidence a trust tier is derived from (nothing here is stored)."""

    status: str
    source_count: int
    contradiction_count: int
    verified: bool

    def __post_init__(self) -> None:
        if self.status not in NODE_STATUSES:
            raise ValueError(f"unknown node status {self.status!r}")
        if self.source_count < 0 or self.contradiction_count < 0:
            raise ValueError("source_count and contradiction_count must be >= 0")


def trust_tier(signals: TrustSignals) -> TrustTier:
    """Derive ``high|medium|low`` by the ordered table in the module docstring."""

    if signals.status in ("archived", "retracted"):
        return "low"
    if signals.contradiction_count >= 2:
        return "low"
    if signals.status != "active":
        return "medium" if signals.source_count >= 1 else "low"
    if signals.contradiction_count == 1:
        return "medium"
    if signals.verified and signals.source_count >= 2:
        return "high"
    if signals.source_count >= 1:
        return "medium"
    return "low"


def volatility_for(node_type: str, override: Volatility | None = None) -> Volatility:
    """Volatility class: an explicit override, else the node-type default."""

    if override is not None:
        volatility_half_life(override)
        return override
    return DEFAULT_VOLATILITY_BY_TYPE.get(node_type, "warm")


def _age_days(now: datetime, then: datetime | None) -> float | None:
    """Age in days, clamped at 0 (future timestamps count as brand new)."""

    if then is None:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return max(0.0, (now - then).total_seconds() / 86400.0)


MAX_EXAMPLES = 20


def _extend_limited(target: list[str], lines: list[str]) -> None:
    """Append at most ``MAX_EXAMPLES`` lines, then a truncation marker."""

    target.extend(lines[:MAX_EXAMPLES])
    if len(lines) > MAX_EXAMPLES:
        target.append(f"... {len(lines) - MAX_EXAMPLES} more (truncated)")


@dataclass(frozen=True, slots=True)
class NodeEvidence:
    """One page's stored evidence, as read from the database."""

    node_id: UUID
    slug: str
    node_type: str
    status: str
    current_version_id: str | None
    version_at: datetime
    newest_source_at: datetime | None
    source_count: int
    contradiction_count: int
    verification: VerificationRecord | None

    @property
    def verified(self) -> bool:
        return self.verification is not None and self.verification.verified

    @property
    def verified_at(self) -> datetime | None:
        return self.verification.at if self.verified else None

    def inputs(self, *, now: datetime, volatility: Volatility) -> FreshnessInputs:
        return FreshnessInputs(
            version_age_days=_age_days(now, self.version_at) or 0.0,
            newest_source_age_days=_age_days(now, self.newest_source_at),
            source_count=self.source_count,
            contradiction_count=self.contradiction_count,
            verified_age_days=_age_days(now, self.verified_at),
            volatility=volatility,
        )

    def trust_signals(self) -> TrustSignals:
        return TrustSignals(
            status=self.status,
            source_count=self.source_count,
            contradiction_count=self.contradiction_count,
            verified=self.verified,
        )


# The governing version timestamp is a documented proxy: node_versions has no
# timestamp column, so a version written by an audited job uses that job's
# created_at and every other version falls back to the node's created_at.
# `materialize_version` (the normal compile/render path) sets no job id and
# nodes.created_at is never updated, so for ordinary pages this proxy is the
# page's creation age, not its latest-write age - conservative, documented in
# docs/design/freshness-trust.md.
_EVIDENCE_SQL = """
    SELECT n.id AS node_id,
           n.slug AS slug,
           n.node_type AS node_type,
           n.status AS status,
           n.current_version_id::text AS current_version_id,
           coalesce(
               (SELECT max(j.created_at)
                  FROM node_versions nv
                  JOIN jobs j ON j.id = nv.created_by_job AND j.project_id = n.project_id
                 WHERE nv.id = n.current_version_id
                   AND nv.project_id = n.project_id),
               n.created_at
           ) AS version_at,
           -- First ingestion per independent content: re-ingesting the same
           -- sha256 cannot act as brand-new evidence.
           (SELECT max(t.ingested_at)
              FROM (SELECT DISTINCT ON (d.sha256) d.sha256, d.ingested_at
                      FROM node_sources s
                      JOIN documents d
                        ON d.id = s.document_id AND d.project_id = s.project_id
                     WHERE s.node_id = n.id AND s.project_id = n.project_id
                     ORDER BY d.sha256, d.ingested_at ASC) t) AS newest_source_at,
           -- Corroboration is independent *content*: the same source re-ingested
           -- under another parser/prompt/model is another documents row but the
           -- same sha256, so it must not inflate the count.
           (SELECT count(DISTINCT d.sha256)
              FROM node_sources s
              JOIN documents d ON d.id = s.document_id AND d.project_id = s.project_id
             WHERE s.node_id = n.id AND s.project_id = n.project_id) AS source_count,
           (SELECT count(DISTINCT e.id)
              FROM edges e
             WHERE e.project_id = n.project_id
               AND e.edge_type = 'contradicts'
               AND (e.src_node = n.id
                    OR e.dst_node = n.id
                    OR EXISTS (
                        SELECT 1
                          FROM edge_sources es
                          JOIN ledger_blocks b
                            ON b.claim_id = es.claim_id
                           AND b.project_id = es.project_id
                           AND b.project_id = n.project_id
                         WHERE es.edge_id = e.id
                           AND es.project_id = e.project_id
                           AND b.node_id = n.id))) AS contradiction_count
      FROM nodes n
     WHERE n.project_id = %s
"""


def _load_evidence(
    conn: psycopg.Connection, project_id: UUID | str, node_id: UUID | str | None = None
) -> list[NodeEvidence]:
    pid = canonical_id(project_id, what="project_id")
    sql = _EVIDENCE_SQL
    params: list[object] = [pid]
    if node_id is not None:
        sql += " AND n.id = %s"
        params.append(canonical_id(node_id, what="node_id"))
    sql += " ORDER BY n.slug"
    rows = conn.execute(sql, tuple(params)).fetchall()
    verifications = latest_verifications(conn, pid)
    return [
        NodeEvidence(
            node_id=UUID(str(row["node_id"])),
            slug=str(row["slug"]),
            node_type=str(row["node_type"]),
            status=str(row["status"]),
            current_version_id=row["current_version_id"],
            version_at=row["version_at"],
            newest_source_at=row["newest_source_at"],
            source_count=int(row["source_count"]),
            contradiction_count=int(row["contradiction_count"]),
            verification=verifications.get(str(row["node_id"])),
        )
        for row in rows
    ]


def node_evidence(
    conn: psycopg.Connection, project_id: UUID | str, node_id: UUID | str
) -> NodeEvidence | None:
    """Evidence for one page, or ``None`` when it is not in the project."""

    rows = _load_evidence(conn, project_id, node_id)
    return rows[0] if rows else None


def sweep(
    conn: psycopg.Connection,
    project_id: UUID | str,
    *,
    now: datetime | None = None,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    volatility: Volatility | None = None,
    apply: bool = False,
) -> IntegrityReport:
    """Score every page of a project, optionally marking stale pages stale.

    Report-only by default.  With ``apply=True`` the evidence is read, scored
    and transitioned inside one per-project writer-lock transaction: every
    ``active`` page classified ``stale`` becomes ``nodes.status = 'stale'``
    with a ``node.freshness_stale`` event.  The update is guarded by
    ``status = 'active'``, so a second run is a no-op and a concurrent status
    change is never overwritten.  Archived/retracted pages are never touched:
    their status is a tombstone, not a staleness hint.
    """

    now = now or datetime.now(UTC)
    pid = canonical_id(project_id, what="project_id")
    if apply:
        # Read and decide under the same lock the writes use: a page updated
        # between a lock-free read and the transition could otherwise be
        # marked stale on pre-update evidence.
        with with_writer_lock(pid, conn):
            return _sweep(
                conn, pid, now=now, thresholds=thresholds, volatility=volatility, apply=True
            )
    return _sweep(conn, pid, now=now, thresholds=thresholds, volatility=volatility, apply=False)


def _sweep(
    conn: psycopg.Connection,
    pid: str,
    *,
    now: datetime,
    thresholds: Thresholds,
    volatility: Volatility | None,
    apply: bool,
) -> IntegrityReport:
    """Sweep body; the caller holds the project writer lock when ``apply``."""

    report = IntegrityReport("freshness")
    evidence = _load_evidence(conn, pid)
    pending: list[tuple[NodeEvidence, str, float, dict[str, object], str, str]] = []
    stale_warnings: list[str] = []
    due_warnings: list[str] = []
    for node in evidence:
        chosen = volatility_for(node.node_type, volatility)
        inputs = node.inputs(now=now, volatility=chosen)
        score = freshness_score(inputs)
        classification = classify(score, thresholds, status=node.status)
        tier = trust_tier(node.trust_signals())
        report.count("nodes.total")
        report.count(f"nodes.{node.node_type}")
        report.count(f"status.{node.status}")
        row: dict[str, object] = {
            "node_id": str(node.node_id),
            "slug": node.slug,
            "node_type": node.node_type,
            "status": node.status,
            "volatility": chosen,
            "score": score,
            "classification": classification,
            "trust": tier,
            "source_count": node.source_count,
            "contradiction_count": node.contradiction_count,
            "verified_at": None if node.verified_at is None else node.verified_at.isoformat(),
        }
        if apply:
            row["applied"] = False
            row["status_after"] = node.status
        report.rows.append(row)
        if node.status in ("archived", "retracted"):
            report.count(f"skipped.{node.status}")
            continue
        report.count(f"class.{classification}")
        report.count(f"trust.{tier}")
        detail = (
            f"{node.slug} score={score:.2f} trust={tier} "
            f"volatility={chosen} sources={node.source_count} "
            f"contradictions={node.contradiction_count}"
        )
        if classification == "stale":
            if node.status == "active" and node.node_type != "memory":
                pending.append((node, detail, score, row, classification, chosen))
            elif node.status == "active":
                report.count("skipped.memory")
                stale_warnings.append(f"stale (memory, not marked): {detail}")
            elif node.status == "stale":
                report.count("already_stale")
                stale_warnings.append(f"stale (already marked): {detail}")
            else:
                report.count(f"skipped.{node.status}")
                stale_warnings.append(f"stale ({node.status}, not marked): {detail}")
        elif classification == "due":
            due_warnings.append(f"due: {detail}")

    if not apply:
        _extend_limited(report.findings, [f"stale: {detail}" for _, detail, *_ in pending])
    _extend_limited(report.warnings, stale_warnings)
    _extend_limited(report.warnings, due_warnings)
    if not apply:
        return report

    applied = 0
    for node, detail, score, row, classification, chosen in pending:
        cursor = conn.execute(
            "UPDATE nodes SET status = 'stale' "
            "WHERE id = %s AND project_id = %s AND status = 'active'",
            (str(node.node_id), pid),
        )
        if cursor.rowcount != 1:
            report.finding(f"not applied (status changed concurrently): {node.slug}")
            continue
        emit_event(
            conn,
            pid,
            NODE_FRESHNESS_STALE,
            {
                "node_id": str(node.node_id),
                "node_slug": node.slug,
                "node_version_id": node.current_version_id,
                "previous_status": "active",
                "classification": classification,
                "volatility": chosen,
                "thresholds": {
                    "fresh_min": thresholds.fresh_min,
                    "due_min": thresholds.due_min,
                },
            },
        )
        row["applied"] = True
        row["status_after"] = "stale"
        applied += 1
        report.warning(f"marked stale: {detail}")
    report.set_count("applied", applied)
    return report


@dataclass(frozen=True, slots=True)
class TrustView:
    """The derived trust report for one page (never persisted)."""

    node: NodeEvidence
    tier: TrustTier

    def to_dict(self) -> dict[str, object]:
        node = self.node
        return {
            "node_id": str(node.node_id),
            "slug": node.slug,
            "node_type": node.node_type,
            "status": node.status,
            "trust": self.tier,
            "source_count": node.source_count,
            "contradiction_count": node.contradiction_count,
            "verified": node.verified,
            "verified_at": None if node.verified_at is None else node.verified_at.isoformat(),
        }

    def render(self) -> str:
        payload = self.to_dict()
        lines = [f"trust: {payload['trust']}"]
        for key in (
            "slug",
            "node_type",
            "status",
            "source_count",
            "contradiction_count",
            "verified",
            "verified_at",
        ):
            value = payload[key]
            lines.append(f"  {key}: {'-' if value is None else value}")
        return "\n".join(lines)


def trust_view(
    conn: psycopg.Connection, project_id: UUID | str, node_id: UUID | str
) -> TrustView | None:
    """Assemble and derive the trust view for one page of a project."""

    evidence = node_evidence(conn, project_id, node_id)
    if evidence is None:
        return None
    return TrustView(node=evidence, tier=trust_tier(evidence.trust_signals()))
