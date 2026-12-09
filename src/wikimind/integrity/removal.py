"""D5/D7 removal workflow: tombstone, retract, and safe duplicate removal.

Removal is deletion treated as re-derivation, not a chat command:

* ``tombstone`` (default): the document's citation node moves to ``archived``.
  Its history (versions, claims, ledger, provenance) is kept; the QA lane
  excludes archived nodes from answers.
* ``retracted``: the citation node moves to ``retracted``.  Lint surfaces every
  claim whose *entire* support set is retracted documents.
* ``duplicate``: the reference node and its incident edges are deleted, but
  only when no other active page cites the document, no ledger block is
  anchored at the node or its claims, and no edge elsewhere would lose all of
  its ``edge_sources`` provenance to the claim cascade.

Re-derivation (D2) on the tombstone/retract paths: after the status change the
workflow computes which claims lost their whole support set, prunes the
provenance rows of those claims (deleting edges left unsourced, recording
everything in the removal event), marks pages stale when their last source
went, re-renders every affected page through
``render.versions.materialize_version`` (a new immutable version), and runs the
D7 leak scan *inside* the writer-lock transaction.  Ledger blocks are never
deleted: they are append-only, and verification treats the removed claims as
excluded support while the hash chain stays intact.

Every path takes the canonical per-project writer lock, writes a durable job,
and appends audit events.  There are no LLM calls and no cost-ledger writes.
No migration is needed.  ``restore_document`` reverses a tombstone/retraction
by replaying the removal event's manifest (D5: a tombstone is reversible).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from uuid import UUID

import psycopg

from wikimind.compile.ids import citation_node_slug
from wikimind.db.locks import with_writer_lock
from wikimind.render.versions import materialize_version, render_node

from .answers import document_identifiers
from .events import (
    DOCUMENT_RESTORED,
    LINT_COMPLETED,
    NODE_UPDATED,
    REMOVAL_COMPLETED,
    REMOVAL_REFUSED,
    emit_event,
)
from .jobs import JOB_KIND_REMOVAL, JOB_KIND_RESTORE, create_job, set_job_state
from .ledger import append_ledger_batch, excluded_claims
from .model import IntegrityReport

MODE_TOMBSTONE = "tombstone"
MODE_RETRACTED = "retracted"
MODE_DUPLICATE = "duplicate"
REMOVAL_MODES = (MODE_TOMBSTONE, MODE_RETRACTED, MODE_DUPLICATE)
STATUS_FOR_MODE: dict[str, str] = {MODE_TOMBSTONE: "archived", MODE_RETRACTED: "retracted"}
REMOVED_STATUSES = ("archived", "retracted")
MAX_EXAMPLES = 20


@dataclass(frozen=True, slots=True)
class DocumentRef:
    """One document and its citation node, resolved under a project scope."""

    project_id: str
    document_id: str
    sha256: str
    source_uri: str
    node_id: str
    node_slug: str
    status: str


def resolve_document(conn: psycopg.Connection, project_id: UUID | str, target: str) -> DocumentRef:
    """Resolve a target (sha256/prefix, source_uri, filename stem, citation slug)."""

    pid = str(project_id)
    needle = str(target).strip().lower()
    if not needle:
        raise ValueError("empty document target")
    rows = conn.execute(
        "SELECT d.id AS document_id, d.sha256, d.source_uri, "
        "n.id AS node_id, n.slug AS node_slug, n.status AS node_status "
        "FROM documents d "
        "JOIN node_sources s ON s.document_id = d.id AND s.project_id = d.project_id "
        "JOIN nodes n ON n.id = s.node_id AND n.project_id = s.project_id "
        "AND n.node_type = 'citation' "
        "WHERE d.project_id = %s ORDER BY n.slug",
        (pid,),
    ).fetchall()
    matches: dict[str, DocumentRef] = {}
    for row in rows:
        # A citation slug encodes exactly one document's sha256.  A citation
        # node can source other documents (merges, seed artifacts); letting its
        # slug identify all of them makes targets ambiguous.
        node_slug = (
            row["node_slug"] if row["node_slug"] == citation_node_slug(str(row["sha256"])) else None
        )
        identifiers = document_identifiers(
            sha256=row["sha256"], source_uri=row["source_uri"], node_slug=node_slug
        )
        candidates = set(identifiers)
        candidates.update(value.removeprefix("source:") for value in identifiers)
        if needle not in candidates:
            continue
        matches[str(row["document_id"])] = DocumentRef(
            project_id=pid,
            document_id=str(row["document_id"]),
            sha256=str(row["sha256"]),
            source_uri=str(row["source_uri"]),
            node_id=str(row["node_id"]),
            node_slug=str(row["node_slug"]),
            status=str(row["node_status"]),
        )
    if not matches:
        raise ValueError(f"no compiled document matches {target!r} in project {pid}")
    if len(matches) > 1:
        raise ValueError(f"document target {target!r} is ambiguous in project {pid}")
    return next(iter(matches.values()))


def _citation_node_ids(conn: psycopg.Connection, pid: str, document_id: str) -> list[str]:
    """Every citation node that sources one document.

    The L1 contract is one reference node per document.  A second citation
    node (a merge artifact or a duplicate parse) makes a single-node removal
    ambiguous: the other node would keep serving the document, and the support
    overlay would keep calling it active.
    """

    rows = conn.execute(
        "SELECT DISTINCT n.id::text AS id FROM node_sources s "
        "JOIN nodes n ON n.id = s.node_id AND n.project_id = s.project_id "
        "WHERE s.project_id = %s AND s.document_id = %s AND n.node_type = 'citation' "
        "ORDER BY id",
        (pid, document_id),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _claim_ids(conn: psycopg.Connection, ref: DocumentRef) -> list[str]:
    """Every claim a node deletion would cascade away.

    Claims are deleted by ``citation_node_id`` (the FK cascade), not only by
    ``document_id``.  A merged citation node can anchor claims whose provenance
    document differs from the resolved one; those claims' ledger blocks are
    equally cascade-deleted, so the duplicate guard must see them too.
    """

    rows = conn.execute(
        "SELECT id::text AS id FROM claims WHERE project_id = %s "
        "AND (document_id = %s OR citation_node_id = %s) ORDER BY id",
        (ref.project_id, ref.document_id, ref.node_id),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _duplicate_blockers(
    conn: psycopg.Connection, ref: DocumentRef, claim_ids: list[str]
) -> list[str]:
    """Reasons a hard delete is unsafe (another page cites it, or ledger risk)."""

    blockers: list[str] = []
    ledgered = conn.execute(
        "SELECT count(*) AS n FROM ledger_blocks WHERE project_id = %s "
        "AND (node_id = %s OR claim_id = ANY(%s::uuid[]))",
        (ref.project_id, ref.node_id, claim_ids),
    ).fetchone()["n"]
    if ledgered:
        blockers.append(f"{ledgered} append-only ledger block(s) anchor at the node or its claims")

    citing = conn.execute(
        "SELECT DISTINCT n.slug AS slug FROM node_sources s "
        "JOIN nodes n ON n.id = s.node_id AND n.project_id = s.project_id "
        "WHERE s.project_id = %s AND s.document_id = %s "
        "AND n.id <> %s AND n.status = 'active' ORDER BY n.slug",
        (ref.project_id, ref.document_id, ref.node_id),
    ).fetchall()
    for row in citing:
        blockers.append(f"active node {row['slug']} sources the document")

    ledger_citers = conn.execute(
        "SELECT DISTINCT n.slug AS slug FROM ledger_blocks b "
        "JOIN nodes n ON n.id = b.node_id AND n.project_id = b.project_id "
        "WHERE b.project_id = %s AND b.claim_id = ANY(%s::uuid[]) "
        "AND b.node_id <> %s AND n.status = 'active' ORDER BY n.slug",
        (ref.project_id, claim_ids, ref.node_id),
    ).fetchall()
    for row in ledger_citers:
        blockers.append(f"active node {row['slug']} carries a ledger block for its claims")

    edge_citers = conn.execute(
        "SELECT n.slug AS slug FROM edges e "
        "JOIN nodes n ON n.id = (CASE WHEN e.src_node = %s::uuid "
        "THEN e.dst_node ELSE e.src_node END) AND n.project_id = e.project_id "
        "WHERE e.project_id = %s AND (e.src_node = %s::uuid OR e.dst_node = %s::uuid) "
        "AND n.id <> %s::uuid AND n.status = 'active' ORDER BY n.slug",
        (ref.node_id, ref.project_id, ref.node_id, ref.node_id, ref.node_id),
    ).fetchall()
    for row in edge_citers:
        blockers.append(f"active node {row['slug']} is connected by an edge")

    # The node delete cascades EVERY claim anchored at it, including claims
    # owned by another document (a merged citation node).  Deleting another
    # paper's claim is never safe: refuse and let a human split the merge.
    foreign_claims = conn.execute(
        "SELECT c.id::text AS id, d.source_uri AS source_uri "
        "FROM claims c JOIN documents d ON d.id = c.document_id AND d.project_id = c.project_id "
        "WHERE c.project_id = %s AND c.citation_node_id = %s AND c.document_id <> %s "
        "ORDER BY c.id",
        (ref.project_id, ref.node_id, ref.document_id),
    ).fetchall()
    for row in foreign_claims:
        blockers.append(
            f"claim {row['id']} from another document ({row['source_uri']}) is anchored at the node"
        )

    # The node delete cascades its claims, and edge_sources.claim_id cascades
    # with them.  An edge elsewhere that this cascade would leave with ZERO
    # provenance rows must block the delete (invariant 1).
    if claim_ids:
        unsourced = conn.execute(
            "SELECT e.id::text AS edge_id FROM edges e "
            "JOIN edge_sources es ON es.edge_id = e.id AND es.project_id = e.project_id "
            "WHERE e.project_id = %s "
            "AND e.src_node <> %s::uuid AND e.dst_node <> %s::uuid "
            "AND es.claim_id = ANY(%s::uuid[]) "
            "AND NOT EXISTS (SELECT 1 FROM edge_sources keep "
            "WHERE keep.edge_id = e.id AND keep.project_id = e.project_id "
            "AND keep.claim_id <> ALL(%s::uuid[])) "
            "ORDER BY e.id",
            (ref.project_id, ref.node_id, ref.node_id, claim_ids, claim_ids),
        ).fetchall()
        for row in unsourced:
            blockers.append(
                f"edge {row['edge_id']} would lose all edge_sources provenance "
                "when the node's claims cascade"
            )
    return blockers


def _append_status_version(
    conn: psycopg.Connection,
    project_id: UUID | str,
    node_id: str,
    status: str,
    *,
    job_id: UUID | str | None = None,
) -> str:
    """Record a status change as a new immutable node version (Ruling 14).

    Always appends (a status change is a write even when the rendered text is
    unchanged) and links the version to the removal/restore job when one is
    supplied, so the job that caused the write is auditable.
    """

    pid, node = str(project_id), str(node_id)
    text = render_node(conn, pid, node)
    row = conn.execute(
        "SELECT coalesce(max(version), 0) + 1 AS next_version "
        "FROM node_versions WHERE node_id = %s AND project_id = %s",
        (node, pid),
    ).fetchone()
    version = conn.execute(
        "INSERT INTO node_versions (project_id, node_id, version, rendered_text, created_by_job) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (
            pid,
            node,
            int(row["next_version"]),
            text,
            None if job_id is None else str(job_id),
        ),
    ).fetchone()
    conn.execute(
        "UPDATE nodes SET status = %s, current_version_id = %s "
        "WHERE id = %s::uuid AND project_id = %s",
        (status, str(version["id"]), node, pid),
    )
    return str(version["id"])


def _merge(report: IntegrityReport, other: IntegrityReport) -> None:
    for key, value in other.counts.items():
        report.set_count(key, value)
    report.findings.extend(other.findings)
    report.warnings.extend(other.warnings)
    report.rows.extend(other.rows)


def _limited_findings(report: IntegrityReport, key: str, label: str, values: list[str]) -> None:
    report.set_count(key, len(values))
    for value in values[:MAX_EXAMPLES]:
        report.finding(f"{label}: {value}")
    if len(values) > MAX_EXAMPLES:
        report.finding(f"{label}: {len(values) - MAX_EXAMPLES} more (truncated)")


# --- re-derivation machinery -------------------------------------------------

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "which",
        "with",
    }
)
PARAPHRASE_CONTAINMENT = 0.8
PARAPHRASE_MIN_TOKENS = 4


def _content_tokens(text: str) -> set[str]:
    """Lowercase alphanumeric tokens minus stopwords and one-letter noise."""

    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if token not in STOPWORDS and len(token) > 1
    }


@dataclass(frozen=True, slots=True)
class ParaphraseLeak:
    """One page whose rendered prose still carries a removed claim.

    ``kind`` is ``verbatim`` when the removed text is present word for word
    (possibly legitimately, through a surviving twin claim) and
    ``paraphrase`` when it is an unattributed rewording.
    """

    node_id: str
    node_slug: str
    claim_id: str
    score: float
    matched_text: str
    kind: str = "paraphrase"


def find_paraphrase_leaks(
    conn: psycopg.Connection,
    project_id: UUID | str,
    removed_claims: list[tuple[str, str]],
) -> list[ParaphraseLeak]:
    """Heuristic paraphrase leak scan over active rendered pages.

    Documented heuristic: a page leaks when it renders at least
    ``PARAPHRASE_CONTAINMENT`` (80%) of the content tokens of a removed claim
    (stopwords dropped) and the removed claim has at least
    ``PARAPHRASE_MIN_TOKENS`` (4) content tokens.  A verbatim match scores 1.0
    and is reported too: ``scan_leaks`` inspects provenance rows, not rendered
    prose, so it does not necessarily catch verbatim text.  Active *and*
    stale pages are scanned (QA only excludes archived/retracted nodes, so a
    stale page is still answerable).  This catches unattributed rewording; it
    deliberately does not try to judge attribution, so a paraphrase is
    reported for a human, never auto-deleted.
    """

    pid = str(project_id)
    prepared: list[tuple[str, str, set[str]]] = []
    for claim_id, text in removed_claims:
        tokens = _content_tokens(text)
        if len(tokens) >= PARAPHRASE_MIN_TOKENS:
            prepared.append((str(claim_id), text, tokens))
    if not prepared:
        return []
    rows = conn.execute(
        "SELECT n.id::text AS node_id, n.slug AS slug, v.rendered_text AS text "
        "FROM nodes n JOIN node_versions v ON v.id = n.current_version_id "
        "WHERE n.project_id = %s AND n.status IN ('active', 'stale') ORDER BY n.slug",
        (pid,),
    ).fetchall()
    leaks: list[ParaphraseLeak] = []
    for row in rows:
        rendered = str(row["text"])
        page_tokens = _content_tokens(rendered)
        for claim_id, text, tokens in prepared:
            verbatim = bool(text) and text in rendered
            score = 1.0 if verbatim else len(tokens & page_tokens) / len(tokens)
            if verbatim or score >= PARAPHRASE_CONTAINMENT:
                leaks.append(
                    ParaphraseLeak(
                        node_id=str(row["node_id"]),
                        node_slug=str(row["slug"]),
                        claim_id=claim_id,
                        score=round(score, 3),
                        matched_text=text,
                        kind="verbatim" if verbatim else "paraphrase",
                    )
                )
    return leaks


@dataclass
class RederivationManifest:
    """Everything a removal changed, in a shape restore can replay."""

    excluded_claim_ids: list[str] = field(default_factory=list)
    excluded_block_ids: list[str] = field(default_factory=list)
    edges_deleted: list[dict[str, object]] = field(default_factory=list)
    edge_sources_deleted: list[dict[str, object]] = field(default_factory=list)
    node_sources_deleted: list[dict[str, object]] = field(default_factory=list)
    nodes_marked_stale: list[str] = field(default_factory=list)
    nodes_rederived: list[dict[str, object]] = field(default_factory=list)

    def to_payload(self) -> dict[str, object]:
        return {
            "excluded_claim_ids": self.excluded_claim_ids,
            "excluded_block_ids": self.excluded_block_ids,
            "edges_deleted": self.edges_deleted,
            "edge_sources_deleted": self.edge_sources_deleted,
            "node_sources_deleted": self.node_sources_deleted,
            "nodes_marked_stale": self.nodes_marked_stale,
            "nodes_rederived": self.nodes_rederived,
        }


def _ledger_blocks_for_claims(
    conn: psycopg.Connection, pid: str, claim_ids: list[str]
) -> list[str]:
    if not claim_ids:
        return []
    rows = conn.execute(
        "SELECT id::text AS id FROM ledger_blocks "
        "WHERE project_id = %s AND claim_id = ANY(%s::uuid[]) ORDER BY position",
        (pid, claim_ids),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _prune_edge_provenance(
    conn: psycopg.Connection,
    pid: str,
    excluded_ids: list[str],
    all_excluded_ids: list[str],
    manifest: RederivationManifest,
) -> None:
    """Drop provenance rows of excluded claims; delete edges left unsourced.

    ``edge_sources.claim_id`` cascades with claims and an edge without any
    *live* provenance violates invariant 1.  "Live" means not excluded by any
    removal, not just this one: after a sequence of removals, an edge can be
    left with only excluded claims from earlier removals.  Such an edge is
    deleted (recorded in the manifest for restore).  Edges that keep at least
    one live source only lose this document's excluded rows.
    """

    if not excluded_ids:
        return
    rows = conn.execute(
        "SELECT edge_id::text AS edge_id, claim_id::text AS claim_id "
        "FROM edge_sources WHERE project_id = %s AND claim_id = ANY(%s::uuid[]) "
        "ORDER BY edge_id, claim_id",
        (pid, excluded_ids),
    ).fetchall()
    by_edge: dict[str, list[str]] = {}
    for row in rows:
        by_edge.setdefault(str(row["edge_id"]), []).append(str(row["claim_id"]))
    for edge_id in sorted(by_edge):
        remaining = conn.execute(
            "SELECT count(*) AS n FROM edge_sources "
            "WHERE edge_id = %s::uuid AND project_id = %s "
            "AND claim_id <> ALL(%s::uuid[])",
            (edge_id, pid, all_excluded_ids),
        ).fetchone()["n"]
        if int(remaining) > 0:
            for claim_id in by_edge[edge_id]:
                conn.execute(
                    "DELETE FROM edge_sources WHERE edge_id = %s::uuid "
                    "AND claim_id = %s::uuid AND project_id = %s",
                    (edge_id, claim_id, pid),
                )
                manifest.edge_sources_deleted.append({"edge_id": edge_id, "claim_id": claim_id})
            continue
        edge = conn.execute(
            "SELECT id::text AS id, src_node::text AS src_node, "
            "dst_node::text AS dst_node, edge_type, created_by_job::text AS created_by_job "
            "FROM edges WHERE id = %s::uuid AND project_id = %s",
            (edge_id, pid),
        ).fetchone()
        # The edge delete cascades its provenance rows; record them so restore
        # can replay them after re-inserting the edge.
        for row in conn.execute(
            "SELECT claim_id::text AS claim_id FROM edge_sources "
            "WHERE edge_id = %s::uuid AND project_id = %s ORDER BY claim_id",
            (edge_id, pid),
        ).fetchall():
            manifest.edge_sources_deleted.append(
                {"edge_id": edge_id, "claim_id": str(row["claim_id"])}
            )
        conn.execute("DELETE FROM edges WHERE id = %s::uuid AND project_id = %s", (edge_id, pid))
        if edge is not None:
            manifest.edges_deleted.append(
                {
                    "id": str(edge["id"]),
                    "src_node": str(edge["src_node"]),
                    "dst_node": str(edge["dst_node"]),
                    "edge_type": str(edge["edge_type"]),
                    "created_by_job": edge["created_by_job"],
                }
            )


def _prune_node_sources(
    conn: psycopg.Connection,
    pid: str,
    ref: DocumentRef,
    manifest: RederivationManifest,
    *,
    job_id: UUID | str | None = None,
) -> None:
    """Remove the removed document's page-level provenance from active pages.

    A page whose last source would disappear keeps that row and is marked
    ``stale`` (trust lifecycle) through a new immutable version (Ruling 14),
    never deleted: it may still carry supported content and a human decides.
    Keeping the row preserves invariant 2 (every non-memory node has a source)
    while ``stale`` excludes it from the leak scan.
    """

    rows = conn.execute(
        "SELECT s.node_id::text AS node_id, s.document_id::text AS document_id, "
        "n.node_type AS node_type "
        "FROM node_sources s JOIN nodes n ON n.id = s.node_id AND n.project_id = s.project_id "
        "WHERE s.project_id = %s AND s.document_id = %s "
        "AND n.status = 'active' AND n.id <> %s::uuid "
        "ORDER BY s.node_id",
        (pid, ref.document_id, ref.node_id),
    ).fetchall()
    for row in rows:
        node_id = str(row["node_id"])
        remaining = int(
            conn.execute(
                "SELECT count(*) AS n FROM node_sources "
                "WHERE project_id = %s AND node_id = %s::uuid",
                (pid, node_id),
            ).fetchone()["n"]
        )
        if remaining - 1 == 0 and str(row["node_type"]) != "memory":
            # Keep the last provenance row: deleting it would leave the node
            # sourceless (invariant 2) and make `integrity check` fail.  The
            # page is flagged stale instead, which excludes it from the leak
            # scan and from answers until a human restores or re-sources it.
            _append_status_version(conn, pid, node_id, "stale", job_id=job_id)
            manifest.nodes_marked_stale.append(node_id)
            continue
        conn.execute(
            "DELETE FROM node_sources WHERE project_id = %s AND node_id = %s::uuid "
            "AND document_id = %s::uuid",
            (pid, node_id, ref.document_id),
        )
        manifest.node_sources_deleted.append(
            {"node_id": node_id, "document_id": str(row["document_id"])}
        )


def _affected_nodes(
    conn: psycopg.Connection,
    pid: str,
    excluded_claim_ids: list[str],
    removed_claim_texts: list[str],
    ref: DocumentRef,
) -> list[str]:
    """Pages whose support or rendered prose the removal touched."""

    nodes: set[str] = set()
    if excluded_claim_ids:
        rows = conn.execute(
            "SELECT DISTINCT node_id::text AS node_id FROM ledger_blocks "
            "WHERE project_id = %s AND claim_id = ANY(%s::uuid[])",
            (pid, excluded_claim_ids),
        ).fetchall()
        nodes.update(str(row["node_id"]) for row in rows)
    rows = conn.execute(
        "SELECT n.id::text AS node_id, v.rendered_text AS text "
        "FROM nodes n JOIN node_versions v ON v.id = n.current_version_id "
        "WHERE n.project_id = %s AND n.id <> %s::uuid ORDER BY n.id",
        (pid, ref.node_id),
    ).fetchall()
    for row in rows:
        rendered = str(row["text"])
        if any(text and text in rendered for text in removed_claim_texts):
            nodes.add(str(row["node_id"]))
    # The reference node itself already got its status version above.
    nodes.discard(ref.node_id)
    return sorted(nodes)


def _rederive_pages(
    conn: psycopg.Connection,
    project_id: UUID | str,
    node_ids: list[str],
    manifest: RederivationManifest,
    report: IntegrityReport,
) -> None:
    """Append new immutable versions for affected pages (caller holds lock)."""

    pid = str(project_id)
    for node_id in node_ids:
        action = materialize_version(conn, UUID(pid), UUID(node_id))
        manifest.nodes_rederived.append({"node_id": node_id, "action": action})
        report.count(f"render.{action}", 1)
        if action != "unchanged":
            report.count("versions.appended", 1)
            emit_event(
                conn,
                project_id,
                NODE_UPDATED,
                {"node_id": node_id, "action": action, "reason": "removal"},
            )


def _contradictions_touched(
    conn: psycopg.Connection, pid: str, claim_ids: list[str]
) -> list[dict[str, str]]:
    """Recorded contradiction edges involving the removed claims (never resolved)."""

    if not claim_ids:
        return []
    rows = conn.execute(
        "SELECT DISTINCT e.id::text AS edge_id, src.slug AS src_slug, dst.slug AS dst_slug "
        "FROM edges e "
        "JOIN nodes src ON src.id = e.src_node AND src.project_id = e.project_id "
        "JOIN nodes dst ON dst.id = e.dst_node AND dst.project_id = e.project_id "
        "JOIN edge_sources es ON es.edge_id = e.id AND es.project_id = e.project_id "
        "WHERE e.project_id = %s AND e.edge_type = 'contradicts' "
        "AND es.claim_id = ANY(%s::uuid[]) ORDER BY edge_id",
        (pid, claim_ids),
    ).fetchall()
    return [
        {
            "edge_id": str(row["edge_id"]),
            "src_node": str(row["src_slug"]),
            "dst_node": str(row["dst_slug"]),
        }
        for row in rows
    ]


def scan_leaks(
    conn: psycopg.Connection, project_id: UUID | str, *, flag_retracted: bool = False
) -> IntegrityReport:
    """Post-removal leak scan: active content still citing removed documents.

    ``leaks.total`` counts only *active* nodes/edges/ledger rows that still
    reference a removed document.  Claims whose whole support set is removed
    are an expected consequence of tombstoning and are counted (and, for
    retracted-only claims, warned about) without failing the command.
    """

    report = IntegrityReport("leaks")
    pid = str(project_id)
    rows = conn.execute(
        "SELECT DISTINCT d.id::text AS document_id, n.status AS status "
        "FROM documents d "
        "JOIN node_sources s ON s.document_id = d.id AND s.project_id = d.project_id "
        "JOIN nodes n ON n.id = s.node_id AND n.project_id = s.project_id "
        "AND n.node_type = 'citation' "
        "WHERE d.project_id = %s AND n.status IN ('archived', 'retracted')",
        (pid,),
    ).fetchall()
    removed = {str(row["document_id"]): str(row["status"]) for row in rows}
    report.set_count("documents.removed", len(removed))
    for key in ("leaks.active_nodes", "leaks.active_edges", "leaks.ledger_claims"):
        report.set_count(key, 0)
    report.set_count("ledger.excluded", 0)
    report.set_count("claims.removed_only", 0)
    report.set_count("claims.retracted_only", 0)
    if not removed:
        report.set_count("leaks.total", 0)
        return report

    document_ids = list(removed)
    # A claim whose whole support set is removed is no longer support.  Its
    # ledger rows stay (append-only) but are excluded, not leaks.
    excluded = excluded_claims(conn, pid)
    excluded_ids = sorted(excluded)
    node_rows = conn.execute(
        "SELECT n.slug AS slug, s.document_id::text AS document_id "
        "FROM node_sources s JOIN nodes n "
        "ON n.id = s.node_id AND n.project_id = s.project_id "
        "WHERE s.project_id = %s AND n.status = 'active' AND s.document_id = ANY(%s::uuid[]) "
        "ORDER BY n.slug",
        (pid, document_ids),
    ).fetchall()
    _limited_findings(
        report,
        "leaks.active_nodes",
        "active node still sources a removed document",
        [f"{row['slug']} <- {row['document_id']}" for row in node_rows],
    )

    edge_rows = conn.execute(
        "SELECT DISTINCT e.id::text AS edge_id, c.id::text AS claim_id "
        "FROM edges e "
        "JOIN nodes src ON src.id = e.src_node AND src.project_id = e.project_id "
        "JOIN nodes dst ON dst.id = e.dst_node AND dst.project_id = e.project_id "
        "JOIN edge_sources es ON es.edge_id = e.id AND es.project_id = e.project_id "
        "JOIN claims c ON c.id = es.claim_id AND c.project_id = e.project_id "
        "WHERE e.project_id = %s AND c.document_id = ANY(%s::uuid[]) "
        "AND src.status = 'active' AND dst.status = 'active' "
        "AND NOT EXISTS (SELECT 1 FROM edge_sources live "
        "WHERE live.edge_id = e.id AND live.project_id = e.project_id "
        "AND live.claim_id <> ALL(%s::uuid[])) "
        "ORDER BY edge_id, claim_id",
        (pid, document_ids, excluded_ids),
    ).fetchall()
    _limited_findings(
        report,
        "leaks.active_edges",
        "active edge still cites a claim from a removed document",
        [f"{row['edge_id']} -> {row['claim_id']}" for row in edge_rows],
    )

    ledger_rows = conn.execute(
        "SELECT DISTINCT n.slug AS slug, b.claim_id::text AS claim_id "
        "FROM ledger_blocks b "
        "JOIN nodes n ON n.id = b.node_id AND n.project_id = b.project_id "
        "JOIN claims c ON c.id = b.claim_id AND c.project_id = b.project_id "
        "WHERE b.project_id = %s AND n.status = 'active' "
        "AND c.document_id = ANY(%s::uuid[]) ORDER BY slug, claim_id",
        (pid, document_ids),
    ).fetchall()
    # Split the raw rows: excluded claims are inert support (reported, not a
    # leak); anything else active is a real propagation leak.
    ledger_leaks = [row for row in ledger_rows if str(row["claim_id"]) not in excluded]
    report.set_count("ledger.excluded", len(ledger_rows) - len(ledger_leaks))
    _limited_findings(
        report,
        "leaks.ledger_claims",
        "active node still carries a ledger claim from a removed document",
        [f"{row['slug']} -> {row['claim_id']}" for row in ledger_leaks],
    )

    for claim_id, klass in sorted(excluded.items()):
        report.count("claims.removed_only", 1)
        if klass == "retracted":
            report.count("claims.retracted_only", 1)
            if flag_retracted:
                report.warning(f"claim {claim_id} is supported only by retracted documents")
    report.set_count(
        "leaks.total",
        report.counts["leaks.active_nodes"]
        + report.counts["leaks.active_edges"]
        + report.counts["leaks.ledger_claims"],
    )
    return report


def remove_document(
    conn: psycopg.Connection,
    project_id: UUID | str,
    target: str,
    mode: str,
) -> IntegrityReport:
    """Apply one removal end to end and scan for leaks afterwards."""

    report = IntegrityReport("removal")
    report.set_count("removals.attempted", 1)
    pid = str(project_id)
    if mode not in REMOVAL_MODES:
        report.finding(f"unknown removal mode {mode!r}; expected one of {', '.join(REMOVAL_MODES)}")
        report.set_count("removals.failed", 1)
        return report
    try:
        initial = resolve_document(conn, project_id, target)
    except ValueError as exc:
        report.finding(str(exc))
        report.set_count("removals.failed", 1)
        return report

    with with_writer_lock(project_id, conn):
        job_id = create_job(
            conn,
            project_id,
            JOB_KIND_REMOVAL,
            {
                "target": str(target),
                "mode": mode,
                "document_id": initial.document_id,
                "node_id": initial.node_id,
            },
        )

        def refuse(message: str) -> IntegrityReport:
            report.finding(message)
            report.set_count("removals.failed", 1)
            emit_event(
                conn,
                project_id,
                REMOVAL_REFUSED,
                {"document_id": initial.document_id, "mode": mode, "reason": message},
            )
            set_job_state(conn, job_id, project_id, "failed", {"reason": message})
            return report

        try:
            ref = resolve_document(conn, project_id, target)
        except ValueError as exc:
            return refuse(str(exc))
        if ref.status in REMOVED_STATUSES:
            return refuse(f"document {ref.sha256} is already {ref.status}")
        citation_nodes = _citation_node_ids(conn, pid, ref.document_id)
        if len(citation_nodes) > 1:
            return refuse(
                f"document {ref.sha256} has {len(citation_nodes)} citation nodes; "
                "removal is ambiguous (one reference node per document is the L1 contract)"
            )

        claim_ids = _claim_ids(conn, ref)
        block_ids: list[str] = []
        manifest = RederivationManifest()
        manifest_payload: dict[str, object] = {}
        leak_report = IntegrityReport("leaks")
        paraphrase_count = 0
        if mode == MODE_DUPLICATE:
            blockers = _duplicate_blockers(conn, ref, claim_ids)
            if blockers:
                for blocker in blockers:
                    report.finding(f"duplicate removal refused: {blocker}")
                return refuse(f"duplicate removal unsafe for {ref.sha256}")

            # Edges that may lose provenance when the node's claims cascade.
            at_risk = [
                str(row["edge_id"])
                for row in conn.execute(
                    "SELECT DISTINCT e.id::text AS edge_id FROM edges e "
                    "JOIN edge_sources es ON es.edge_id = e.id AND es.project_id = e.project_id "
                    "WHERE e.project_id = %s AND es.claim_id = ANY(%s::uuid[]) ORDER BY edge_id",
                    (pid, claim_ids),
                ).fetchall()
            ]
            deleted = conn.execute(
                "DELETE FROM edges WHERE project_id = %s "
                "AND (src_node = %s::uuid OR dst_node = %s::uuid)",
                (pid, ref.node_id, ref.node_id),
            )
            report.set_count("edges.deleted", deleted.rowcount)
            conn.execute(
                "DELETE FROM nodes WHERE id = %s::uuid AND project_id = %s",
                (ref.node_id, pid),
            )
            report.set_count("nodes.deleted", 1)
            # Post-condition scoped to the edges the cascade could touch: the
            # guard above should have refused, so a non-zero count is a bug.
            # Raising rolls the whole removal back.
            unsourced = conn.execute(
                "SELECT count(*) AS n FROM edges e WHERE e.project_id = %s "
                "AND e.id = ANY(%s::uuid[]) "
                "AND NOT EXISTS (SELECT 1 FROM edge_sources s "
                "WHERE s.edge_id = e.id AND s.project_id = e.project_id)",
                (pid, at_risk),
            ).fetchone()["n"]
            if int(unsourced):
                raise RuntimeError(
                    f"duplicate removal would leave {int(unsourced)} edge(s) without "
                    "edge_sources provenance; rolled back"
                )
            final_status = "deleted"
        else:
            status = STATUS_FOR_MODE[mode]
            version_id = _append_status_version(
                conn, project_id, ref.node_id, status, job_id=job_id
            )
            report.count("versions.appended", 1)
            report.set_count("versions.removal_status", 1)
            manifest_extra = {"status_version_id": version_id}

            # Re-derivation (D2): the reference node's removal makes some
            # claims unsupported; drop their provenance, re-render affected
            # pages, and keep the append-only ledger intact.
            excluded = excluded_claims(conn, pid)
            excluded_of_doc = sorted(claim for claim in claim_ids if claim in excluded)
            manifest.excluded_claim_ids = excluded_of_doc
            manifest.excluded_block_ids = _ledger_blocks_for_claims(conn, pid, excluded_of_doc)
            report.set_count("claims.excluded", len(excluded_of_doc))
            report.set_count("ledger.blocks_excluded", len(manifest.excluded_block_ids))

            _prune_edge_provenance(conn, pid, excluded_of_doc, sorted(excluded), manifest)
            report.set_count("edges.deleted", len(manifest.edges_deleted))
            report.set_count("edge_sources.deleted", len(manifest.edge_sources_deleted))
            _prune_node_sources(conn, pid, ref, manifest, job_id=job_id)
            report.set_count("node_sources.deleted", len(manifest.node_sources_deleted))
            report.set_count("nodes.marked_stale", len(manifest.nodes_marked_stale))

            # Append-only derived anchor: records the removal without breaking
            # the hash chain (nothing is deleted on this path).
            block_ids = [
                str(block) for block in append_ledger_batch(conn, project_id, ref.node_id, [])
            ]
            report.set_count("ledger.blocks_appended", len(block_ids))

            claim_texts = [
                (str(row["id"]), str(row["text"]))
                for row in conn.execute(
                    "SELECT id::text AS id, text FROM claims WHERE project_id = %s "
                    "AND id = ANY(%s::uuid[]) ORDER BY id",
                    (pid, claim_ids),
                ).fetchall()
            ]
            affected = _affected_nodes(
                conn, pid, excluded_of_doc, [text for _, text in claim_texts], ref
            )
            _rederive_pages(conn, project_id, affected, manifest, report)
            report.set_count("pages.affected", len(affected))

            # D7 leak scan runs inside the same writer-lock transaction, so
            # the report cannot be stale relative to the mutation.
            leak_report = scan_leaks(conn, project_id, flag_retracted=True)
            paraphrases = find_paraphrase_leaks(conn, project_id, claim_texts)
            paraphrase_only = [leak for leak in paraphrases if leak.kind == "paraphrase"]
            verbatim_only = [leak for leak in paraphrases if leak.kind == "verbatim"]
            paraphrase_count = len(paraphrase_only)
            report.set_count("paraphrases.detected", paraphrase_count)
            report.set_count("verbatim.matches", len(verbatim_only))
            # Verbatim hits are informational: a surviving twin legitimately
            # keeps the sentence.  Paraphrases are the actionable warnings.
            for leak in paraphrase_only:
                report.warning(
                    f"paraphrase leak: page {leak.node_slug} paraphrases removed claim "
                    f"{leak.claim_id} (containment {leak.score})"
                )
            contradictions = _contradictions_touched(conn, pid, claim_ids)
            report.set_count("contradictions.touched", len(contradictions))
            for row in contradictions:
                report.warning(
                    f"recorded contradiction {row['edge_id']} "
                    f"({row['src_node']} vs {row['dst_node']}) involves a removed claim; "
                    "recorded, not resolved"
                )

            emit_event(
                conn,
                project_id,
                LINT_COMPLETED,
                {
                    "document_id": ref.document_id,
                    "leaks": dict(leak_report.counts),
                    "paraphrases": paraphrase_count,
                },
            )
            final_status = status
            manifest_payload = manifest.to_payload()
            manifest_payload.update(manifest_extra)
            manifest_payload.update(
                {
                    "leaks": dict(leak_report.counts),
                    "paraphrase_leaks": [
                        {
                            "node_id": leak.node_id,
                            "node_slug": leak.node_slug,
                            "claim_id": leak.claim_id,
                            "score": leak.score,
                        }
                        for leak in paraphrases
                    ],
                    "contradictions_touched": contradictions,
                }
            )

        event_payload: dict[str, object] = {
            "document_id": ref.document_id,
            "sha256": ref.sha256,
            "node_id": ref.node_id,
            "mode": mode,
            "status": final_status,
            "ledger_block_ids": block_ids,
        }
        if mode != MODE_DUPLICATE:
            event_payload.update(manifest_payload)
        emit_event(conn, project_id, REMOVAL_COMPLETED, event_payload)
        set_job_state(
            conn,
            job_id,
            project_id,
            "done",
            {
                "status": final_status,
                "excluded_claims": len(manifest.excluded_claim_ids),
                "edges_deleted": len(manifest.edges_deleted),
                "pages_rederived": len(manifest.nodes_rederived),
                "paraphrases": paraphrase_count,
                "leaks": leak_report.counts.get("leaks.total", 0),
            },
        )

    report.set_count("removals.done", 1)
    # D7: the removal path itself flags retracted-only claims; the read-only
    # `leaks` command is for re-running the same scan later.  The scan above
    # ran under the lock; merging it here only shapes the report.
    _merge(report, leak_report)
    leaks = report.counts.get("leaks.total", 0)
    if leaks:
        report.warning(
            f"removal is committed (job done) but {leaks} active leak(s) remain; "
            "the non-zero exit code reports the leaks, not a failed removal"
        )
    return report


def restore_document(
    conn: psycopg.Connection,
    project_id: UUID | str,
    target: str,
    *,
    include_retracted: bool = False,
) -> IntegrityReport:
    """Restore an archived (or, with the flag, retracted) document.

    D5: a tombstone is reversible history, not a delete.  Restore flips the
    reference node back to ``active`` with a new immutable version and replays
    the provenance that the removal manifest recorded in its
    ``integrity.removal_completed`` event (deleted edges, edge_sources and
    node_sources).  A retracted document is refused unless
    ``include_retracted`` is set, and a hard-deleted node cannot be restored
    at all (resolution finds no citation node).
    """

    report = IntegrityReport("restore")
    report.set_count("restores.attempted", 1)
    pid = str(project_id)
    try:
        initial = resolve_document(conn, project_id, target)
    except ValueError as exc:
        report.finding(str(exc))
        report.set_count("restores.failed", 1)
        return report

    with with_writer_lock(project_id, conn):
        job_id = create_job(
            conn,
            project_id,
            JOB_KIND_RESTORE,
            {"target": str(target), "document_id": initial.document_id, "node_id": initial.node_id},
        )

        def refuse(message: str) -> IntegrityReport:
            report.finding(message)
            report.set_count("restores.failed", 1)
            set_job_state(conn, job_id, project_id, "failed", {"reason": message})
            return report

        try:
            ref = resolve_document(conn, project_id, target)
        except ValueError as exc:
            return refuse(str(exc))
        if ref.status not in REMOVED_STATUSES:
            return refuse(f"document {ref.sha256} is {ref.status}; nothing to restore")
        if ref.status == "retracted" and not include_retracted:
            return refuse(
                f"document {ref.sha256} is retracted; pass --include-retracted to restore it"
            )

        event = conn.execute(
            "SELECT data FROM events WHERE project_id = %s AND kind = %s "
            "AND data->>'document_id' = %s ORDER BY id DESC LIMIT 1",
            (pid, REMOVAL_COMPLETED, ref.document_id),
        ).fetchone()
        manifest = (event["data"] if event is not None else {}) or {}

        edges_requested = len(manifest.get("edges_deleted", []) or [])
        edges_restored = 0
        for edge in manifest.get("edges_deleted", []) or []:
            inserted = conn.execute(
                "INSERT INTO edges (id, project_id, src_node, dst_node, edge_type, created_by_job) "
                "SELECT %s, %s, %s, %s, %s, %s "
                "WHERE EXISTS (SELECT 1 FROM nodes WHERE id = %s::uuid AND project_id = %s) "
                "AND EXISTS (SELECT 1 FROM nodes WHERE id = %s::uuid AND project_id = %s) "
                "ON CONFLICT DO NOTHING",
                (
                    edge["id"],
                    pid,
                    edge["src_node"],
                    edge["dst_node"],
                    edge["edge_type"],
                    edge.get("created_by_job"),
                    edge["src_node"],
                    pid,
                    edge["dst_node"],
                    pid,
                ),
            ).rowcount
            edges_restored += int(inserted)
        sources_restored = 0
        for source in manifest.get("edge_sources_deleted", []) or []:
            inserted = conn.execute(
                "INSERT INTO edge_sources (project_id, edge_id, claim_id) "
                "SELECT %s, %s, %s WHERE EXISTS "
                "(SELECT 1 FROM edges WHERE id = %s::uuid AND project_id = %s) "
                "AND EXISTS (SELECT 1 FROM claims WHERE id = %s::uuid AND project_id = %s) "
                "ON CONFLICT DO NOTHING",
                (
                    pid,
                    source["edge_id"],
                    source["claim_id"],
                    source["edge_id"],
                    pid,
                    source["claim_id"],
                    pid,
                ),
            ).rowcount
            sources_restored += int(inserted)
        node_sources_restored = 0
        for source in manifest.get("node_sources_deleted", []) or []:
            inserted = conn.execute(
                "INSERT INTO node_sources (project_id, node_id, document_id) "
                "SELECT %s, %s, %s WHERE EXISTS "
                "(SELECT 1 FROM nodes WHERE id = %s::uuid AND project_id = %s) "
                "AND EXISTS (SELECT 1 FROM documents WHERE id = %s::uuid AND project_id = %s) "
                "ON CONFLICT DO NOTHING",
                (
                    pid,
                    source["node_id"],
                    source["document_id"],
                    source["node_id"],
                    pid,
                    source["document_id"],
                    pid,
                ),
            ).rowcount
            node_sources_restored += int(inserted)

        _append_status_version(conn, project_id, ref.node_id, "active", job_id=job_id)
        report.count("versions.appended", 1)

        # Reactivate pages the removal marked stale (from this manifest or an
        # earlier one) once they have a source again.
        reactivation = {
            str(node_id) for node_id in (manifest.get("nodes_marked_stale", []) or [])
        } | {str(source["node_id"]) for source in (manifest.get("node_sources_deleted", []) or [])}
        reactivated = 0
        for node_id in sorted(reactivation):
            row = conn.execute(
                "SELECT n.status AS status, "
                "EXISTS (SELECT 1 FROM node_sources s WHERE s.node_id = n.id) AS has_source "
                "FROM nodes n WHERE n.id = %s::uuid AND n.project_id = %s",
                (node_id, pid),
            ).fetchone()
            if row is not None and row["status"] == "stale" and row["has_source"]:
                _append_status_version(conn, pid, node_id, "active", job_id=job_id)
                reactivated += 1

        rederived = 0
        pages_skipped = 0
        affected = sorted(
            {
                str(row["node_id"])
                for row in (manifest.get("nodes_rederived", []) or [])
                if row.get("node_id")
            }
            | reactivation
        )
        for node_id in affected:
            exists = conn.execute(
                "SELECT 1 FROM nodes WHERE id = %s::uuid AND project_id = %s",
                (node_id, pid),
            ).fetchone()
            if exists is None:
                pages_skipped += 1
                continue
            action = materialize_version(conn, UUID(pid), UUID(node_id))
            rederived += int(action != "unchanged")
            report.count(f"render.{action}", 1)
            if action != "unchanged":
                report.count("versions.appended", 1)
                emit_event(
                    conn,
                    project_id,
                    NODE_UPDATED,
                    {"node_id": node_id, "action": action, "reason": "restore"},
                )

        leak_report = scan_leaks(conn, project_id)
        payload = {
            "document_id": ref.document_id,
            "sha256": ref.sha256,
            "node_id": ref.node_id,
            "previous_status": ref.status,
            "edges_requested": edges_requested,
            "edges_restored": edges_restored,
            "edge_sources_restored": sources_restored,
            "node_sources_restored": node_sources_restored,
            "nodes_reactivated": reactivated,
            "pages_rederived": rederived,
            "pages_skipped": pages_skipped,
            "leaks": dict(leak_report.counts),
            "manifest_found": bool(manifest),
        }
        emit_event(conn, project_id, DOCUMENT_RESTORED, payload)
        set_job_state(conn, job_id, project_id, "done", payload)

    report.set_count("restores.done", 1)
    _merge(report, leak_report)
    return report
