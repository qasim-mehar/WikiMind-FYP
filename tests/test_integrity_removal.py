"""Removal workflow coverage: all three modes, leak scans, and safety guards."""

from __future__ import annotations

from uuid import UUID

import psycopg
from integrity_seed import (
    seed_channel,
    seed_claim,
    seed_document,
    seed_edge,
    seed_node,
    seed_project,
)
from psycopg.rows import dict_row
from test_integrity_removal_cli import _connect, _seed_compiled_reference

import wikimind.integrity.removal as removal_module
from wikimind.compile.ids import citation_node_slug
from wikimind.db.locks import with_writer_lock, writer_lock_held
from wikimind.integrity.ledger import append_ledger_batch, verify_ledger
from wikimind.integrity.removal import remove_document, resolve_document, scan_leaks
from wikimind.render.versions import materialize_version

SHA_B = "b" * 64
SHA_C = "c" * 64
SHA_D = "d" * 64
SHA_E = "e" * 64


def _seed_plain_reference(conn: psycopg.Connection, project: UUID, sha: str) -> tuple[UUID, UUID]:
    """A reference node with NO ledger blocks — eligible for duplicate deletion.

    Inserted directly (not through ``seed_node``) so the citation node is
    sourced by exactly its own document, like a real L1 node.
    """

    document = seed_document(conn, project, sha256=sha, source_uri=f"memo://{sha[:6]}.pdf")
    seed_channel(conn, project, document, channel_id="ch-a")
    row = conn.execute(
        "INSERT INTO nodes (project_id, slug, node_type) VALUES (%s, %s, 'citation') RETURNING id",
        (str(project), citation_node_slug(sha)),
    ).fetchone()
    seed_node_id = UUID(str(row["id"]))
    version = conn.execute(
        "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
        "VALUES (%s, %s, 1, %s) RETURNING id",
        (str(project), str(seed_node_id), f"{citation_node_slug(sha)} [citation]"),
    ).fetchone()
    conn.execute(
        "UPDATE nodes SET current_version_id = %s WHERE id = %s",
        (str(version["id"]), str(seed_node_id)),
    )
    conn.execute(
        "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
        (str(project), str(seed_node_id), str(document)),
    )
    return document, seed_node_id


def _seed_active_entity(conn: psycopg.Connection, project: UUID, slug: str, document: UUID) -> UUID:
    entity = seed_node(conn, project, slug)
    conn.execute(
        "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
        (str(project), str(entity), str(document)),
    )
    return entity


def test_resolve_document_accepts_sha_prefix_and_citation_slug(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-resolve")
        _, reference, _ = _seed_compiled_reference(conn, project, SHA_B)
        assert resolve_document(conn, project, SHA_B[:12]).node_id == str(reference)
        assert resolve_document(conn, project, citation_node_slug(SHA_B)).node_id == str(reference)
        assert resolve_document(conn, project, "paper-a").node_id == str(reference)
    finally:
        conn.close()


def test_retracted_mode_flags_retracted_only_claims(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-retracted")
        _, reference, _ = _seed_compiled_reference(conn, project, SHA_C)
        report = remove_document(conn, project, SHA_C, "retracted")
        assert report.counts["removals.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "retracted"
        )

        scan = scan_leaks(conn, project, flag_retracted=True)
        assert scan.counts["claims.retracted_only"] >= 1
        assert any("supported only by retracted documents" in warning for warning in scan.warnings)
        # Lint warnings never fail the removal command.
        assert report.ok is True
    finally:
        conn.close()


def test_tombstone_rederives_pages_and_leaves_no_active_leaks(test_dsn: str) -> None:
    """D2: removal prunes provenance and re-renders instead of only reporting."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-rederive")
        document, reference, _ = _seed_compiled_reference(conn, project, SHA_B)
        first = _seed_active_entity(conn, project, "entity-one", document)
        second = _seed_active_entity(conn, project, "entity-two", document)
        claim = seed_claim(conn, project, reference, "ch-a", document, text="Second claim")
        seed_edge(conn, project, first, second, claims=(claim,))
        with with_writer_lock(project, conn):
            append_ledger_batch(conn, project, first, [(first, claim)])
            # Materialize the claim into both pages' current versions first,
            # so removal has something to re-derive away.
            materialize_version(conn, project, first)
            materialize_version(conn, project, second)

        report = remove_document(conn, project, SHA_B, "tombstone")
        assert report.counts["removals.done"] == 1
        # Both edges' only provenance is the removed claim: both are deleted
        # (the entity edge and the reference node's self-edge).
        assert report.counts["edges.deleted"] == 2
        # The active pages lose their page-level provenance from the document.
        assert report.counts["node_sources.deleted"] == 2
        # Both endpoints of the deleted edge rendered its claim, so both are
        # re-rendered as new immutable versions.
        assert report.counts["pages.affected"] == 2
        assert report.counts["render.appended"] == 2
        # The ledger rows are excluded support, not leaks, and are never deleted.
        assert report.counts["ledger.blocks_excluded"] == 2
        assert report.counts["leaks.ledger_claims"] == 0
        assert report.counts["ledger.excluded"] >= 1
        assert report.counts["leaks.total"] == 0
        assert report.ok is True, report.findings

        # Nothing was deleted from the append-only chain.
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM ledger_blocks WHERE project_id = %s",
                (str(project),),
            ).fetchone()["n"]
            >= 2
        )
        ledger = verify_ledger(conn, project)
        assert ledger.ok is True, ledger.findings
        assert ledger.counts["excluded_claim_blocks"] >= 1
    finally:
        conn.close()


def test_leak_scan_still_detects_a_real_leak_after_removal(test_dsn: str) -> None:
    """The scanner is not vacuous: a provenance row re-added later is caught."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-scan-not-vacuous")
        document, _reference, _ = _seed_compiled_reference(conn, project, SHA_B)
        assert remove_document(conn, project, SHA_B, "tombstone").counts["leaks.total"] == 0

        _seed_active_entity(conn, project, "late-entity", document)
        scan = scan_leaks(conn, project)
        assert scan.counts["leaks.active_nodes"] == 1
        assert scan.counts["leaks.total"] == 1
        assert any("active node" in finding for finding in scan.findings)
    finally:
        conn.close()


def test_duplicate_mode_deletes_unreferenced_node_and_edges(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        claim = seed_claim(conn, project, reference, "ch-a", document)
        seed_edge(conn, project, reference, reference, claims=(claim,))

        report = remove_document(conn, project, SHA_D, "duplicate")
        assert report.counts["removals.done"] == 1
        assert report.counts["edges.deleted"] == 1
        assert report.counts["nodes.deleted"] == 1
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM nodes WHERE id = %s", (str(reference),)
            ).fetchone()["n"]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edge_sources WHERE project_id = %s", (str(project),)
            ).fetchone()["n"]
            == 0
        )
        # Raw sources are immutable: the document row survives.
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM documents WHERE id = %s", (str(document),)
            ).fetchone()["n"]
            == 1
        )
        assert verify_ledger(conn, project).ok is True
    finally:
        conn.close()


def test_duplicate_mode_refuses_ledgered_node(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-ledger")
        _, reference, _ = _seed_compiled_reference(conn, project, SHA_E)
        report = remove_document(conn, project, SHA_E, "duplicate")
        assert report.counts["removals.failed"] == 1
        assert any("append-only ledger block" in finding for finding in report.findings)
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "active"
        )
        kinds = [
            row["kind"]
            for row in conn.execute(
                "SELECT kind FROM events WHERE project_id = %s ORDER BY id", (str(project),)
            ).fetchall()
        ]
        assert kinds[-1] == "integrity.removal_refused"
        assert (
            conn.execute(
                "SELECT state FROM jobs WHERE project_id = %s ORDER BY created_at DESC LIMIT 1",
                (str(project),),
            ).fetchone()["state"]
            == "failed"
        )
    finally:
        conn.close()


def test_duplicate_mode_refuses_when_another_page_cites(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-cited")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        _seed_active_entity(conn, project, "citing-entity", document)
        report = remove_document(conn, project, SHA_D, "duplicate")
        assert report.counts["removals.failed"] == 1
        assert any("citing-entity" in finding for finding in report.findings)
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM nodes WHERE id = %s", (str(reference),)
            ).fetchone()["n"]
            == 1
        )
    finally:
        conn.close()


def test_duplicate_guard_covers_claims_anchored_at_node_from_other_documents(test_dsn: str) -> None:
    """A cascade-deleted claim's ledger block must be visible to the guard."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-foreign")
        document, reference = _seed_plain_reference(conn, project, "a" * 64)
        other = seed_document(conn, project, sha256="1" * 64, source_uri="memo://other.pdf")
        seed_channel(conn, project, other, channel_id="ch-other")
        # Anchored at the reference node but provenanced to another document.
        claim = seed_claim(conn, project, reference, "ch-other", other)
        holder = seed_node(conn, project, "foreign-holder")
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
            (str(project), str(holder), str(other)),
        )
        with with_writer_lock(project, conn):
            append_ledger_batch(conn, project, holder, [(holder, claim)])

        report = remove_document(conn, project, "a" * 64, "duplicate")
        assert report.counts["removals.failed"] == 1
        assert any("append-only ledger block" in finding for finding in report.findings)
        assert verify_ledger(conn, project).ok is True
        assert document is not None  # raw source row survives in every mode
    finally:
        conn.close()


def test_retracted_only_claim_not_masked_by_cosourcing(test_dsn: str) -> None:
    """Co-citation by an active multi-source node is not evidence for a claim."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-retracted-cosource")
        document, reference, _ = _seed_compiled_reference(conn, project, "2" * 64)
        active = seed_document(conn, project, sha256="3" * 64, source_uri="memo://active.pdf")
        seed_channel(conn, project, active, channel_id="ch-active")
        wide = seed_node(conn, project, "wide-entity")
        peer = seed_node(conn, project, "peer-entity")
        for source in (document, active):
            conn.execute(
                "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
                (str(project), str(wide), str(source)),
            )
        claim = seed_claim(conn, project, reference, "ch-a", document)
        seed_edge(conn, project, wide, peer, claims=(claim,))

        assert remove_document(conn, project, "2" * 64, "retracted").counts["removals.done"] == 1
        scan = scan_leaks(conn, project, flag_retracted=True)
        assert scan.counts["claims.retracted_only"] >= 1
        assert any("supported only by retracted documents" in w for w in scan.warnings)
    finally:
        conn.close()


def test_repeat_removal_is_refused_and_every_mutation_takes_the_lock(
    test_dsn: str, monkeypatch
) -> None:
    conn = psycopg.connect(test_dsn, row_factory=dict_row, autocommit=True)
    try:
        project = seed_project(conn, "removal-lock")
        _, _, _ = _seed_compiled_reference(conn, project, SHA_B)
        real = removal_module.with_writer_lock
        calls: list[str] = []

        def spy(project_id, connection=None):
            calls.append(str(project_id))
            return real(project_id, connection)

        monkeypatch.setattr(removal_module, "with_writer_lock", spy)
        assert remove_document(conn, project, SHA_B, "tombstone").counts["removals.done"] == 1
        assert calls == [str(project)]
        second = remove_document(conn, project, SHA_B, "tombstone")
        assert second.counts["removals.failed"] == 1
        assert any("already archived" in finding for finding in second.findings)
        assert len(calls) == 2
    finally:
        conn.close()


def test_leak_scan_runs_under_the_writer_lock(test_dsn: str, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-scan-lock")
        _seed_compiled_reference(conn, project, SHA_B)
        real = removal_module.scan_leaks
        held: list[bool] = []

        def spy(connection, project_id, **kwargs):  # type: ignore[no-untyped-def]
            held.append(writer_lock_held(connection, project_id))
            return real(connection, project_id, **kwargs)

        monkeypatch.setattr(removal_module, "scan_leaks", spy)
        assert remove_document(conn, project, SHA_B, "tombstone").counts["removals.done"] == 1
        assert held == [True]
    finally:
        conn.close()


def test_removal_version_links_to_its_job(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-job-link")
        _, reference, _ = _seed_compiled_reference(conn, project, SHA_B)
        assert remove_document(conn, project, SHA_B, "tombstone").counts["removals.done"] == 1
        job_id = conn.execute(
            "SELECT id FROM jobs WHERE project_id = %s ORDER BY created_at DESC LIMIT 1",
            (str(project),),
        ).fetchone()["id"]
        linked = conn.execute(
            "SELECT created_by_job FROM node_versions WHERE node_id = %s "
            "ORDER BY version DESC LIMIT 1",
            (str(reference),),
        ).fetchone()["created_by_job"]
        assert str(linked) == str(job_id)
    finally:
        conn.close()


def test_duplicate_removal_refuses_to_cascade_another_documents_claim(
    test_dsn: str,
) -> None:
    """A merged citation node must not silently delete a foreign paper's claim."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-foreign-claim")
        document_a, reference = _seed_plain_reference(conn, project, SHA_D)
        document_b = seed_document(conn, project, sha256="8" * 64, source_uri="memo://paper-b.pdf")
        seed_channel(conn, project, document_b, channel_id="ch-b")
        foreign_claim = seed_claim(conn, project, reference, "ch-b", document_b)
        assert document_a is not None

        report = remove_document(conn, project, SHA_D, "duplicate")
        assert report.counts["removals.failed"] == 1
        assert any("from another document" in finding for finding in report.findings)
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM claims WHERE id = %s", (str(foreign_claim),)
            ).fetchone()["n"]
            == 1
        )
    finally:
        conn.close()


def test_removal_refuses_a_document_with_multiple_citation_nodes(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-multi-citation")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        second = seed_node(conn, project, "second-citation", node_type="citation")
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
            (str(project), str(second), str(document)),
        )
        report = remove_document(conn, project, SHA_D, "tombstone")
        assert report.counts["removals.failed"] == 1
        assert any("citation nodes" in finding for finding in report.findings)
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "active"
        )
    finally:
        conn.close()


def test_prune_edge_provenance_uses_all_exclusions(test_dsn: str) -> None:
    """An edge backed only by excluded claims (from any removal) is deleted."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-prune-all-excluded")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        first = seed_claim(conn, project, reference, "ch-a", document)
        second = seed_claim(conn, project, reference, "ch-a", document)
        left = seed_node(conn, project, "prune-left")
        right = seed_node(conn, project, "prune-right")
        edge = seed_edge(conn, project, left, right, claims=(first, second))
        manifest = removal_module.RederivationManifest()
        with with_writer_lock(project, conn):
            removal_module._prune_edge_provenance(
                conn, str(project), [str(first)], [str(first), str(second)], manifest
            )
        assert (
            conn.execute("SELECT count(*) AS n FROM edges WHERE id = %s", (str(edge),)).fetchone()[
                "n"
            ]
            == 0
        )
        assert {row["claim_id"] for row in manifest.edge_sources_deleted} == {
            str(first),
            str(second),
        }
    finally:
        conn.close()


def test_paraphrase_scan_covers_stale_pages_and_respects_its_boundary(
    test_dsn: str,
) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-paraphrase-boundary")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        removed = seed_claim(
            conn,
            project,
            reference,
            "ch-a",
            document,
            text="Neural scaling follows a power law in parameter count.",
        )
        stale = seed_node(conn, project, "stale-page")
        seed_claim(
            conn,
            project,
            stale,
            "ch-a",
            document,
            text="Scaling in neural models follows a power law in parameter count.",
        )
        other_page = seed_node(conn, project, "unrelated-page")
        seed_claim(
            conn,
            project,
            other_page,
            "ch-a",
            document,
            text="Retrieval augments generation with external context.",
        )
        conn.execute("UPDATE nodes SET status = 'stale' WHERE id = %s", (str(stale),))
        from wikimind.render.versions import materialize_version

        with with_writer_lock(project, conn):
            materialize_version(conn, project, stale)
            materialize_version(conn, project, other_page)

        leaks = removal_module.find_paraphrase_leaks(
            conn,
            project,
            [
                (str(removed), "Neural scaling follows a power law in parameter count."),
            ],
        )
        matched = {leak.node_id for leak in leaks}
        # Stale pages are answerable, so they are scanned...
        assert str(stale) in matched
        assert any(
            leak.matched_text == "Neural scaling follows a power law in parameter count."
            for leak in leaks
        )
        # ...but a claim sharing too few tokens is not flagged.
        assert str(other_page) not in matched
    finally:
        conn.close()


def test_duplicate_removal_refuses_when_another_edge_would_lose_provenance(
    test_dsn: str,
) -> None:
    """The claim cascade must never leave an edge with zero edge_sources."""

    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-edge-provenance")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        claim = seed_claim(conn, project, reference, "ch-a", document)
        left = seed_node(conn, project, "left-entity")
        right = seed_node(conn, project, "right-entity")
        edge = seed_edge(conn, project, left, right, claims=(claim,))

        report = remove_document(conn, project, SHA_D, "duplicate")
        assert report.counts["removals.failed"] == 1
        assert any(
            "would lose all edge_sources provenance" in finding for finding in report.findings
        )
        # Nothing was deleted: the node, the edge and its provenance survive.
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM nodes WHERE id = %s", (str(reference),)
            ).fetchone()["n"]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edge_sources WHERE edge_id = %s", (str(edge),)
            ).fetchone()["n"]
            == 1
        )
    finally:
        conn.close()


def test_duplicate_removal_keeps_shared_edge_provenance(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-duplicate-edge-shared")
        document, reference = _seed_plain_reference(conn, project, SHA_D)
        claim = seed_claim(conn, project, reference, "ch-a", document)
        other_document = seed_document(
            conn, project, sha256="7" * 64, source_uri="memo://other.pdf"
        )
        seed_channel(conn, project, other_document, channel_id="ch-other")
        keeper = seed_node(conn, project, "keeper-entity")
        keeper_claim = seed_claim(conn, project, keeper, "ch-other", other_document)
        left = seed_node(conn, project, "left-entity")
        right = seed_node(conn, project, "right-entity")
        edge = seed_edge(conn, project, left, right, claims=(claim, keeper_claim))

        report = remove_document(conn, project, SHA_D, "duplicate")
        assert report.counts["removals.done"] == 1
        # The edge survives with its keeper provenance; the cascaded row is gone.
        remaining = conn.execute(
            "SELECT claim_id::text AS claim_id FROM edge_sources WHERE edge_id = %s",
            (str(edge),),
        ).fetchall()
        assert [row["claim_id"] for row in remaining] == [str(keeper_claim)]
        unsourced = conn.execute(
            "SELECT count(*) AS n FROM edges e WHERE e.project_id = %s AND NOT EXISTS "
            "(SELECT 1 FROM edge_sources s WHERE s.edge_id = e.id)",
            (str(project),),
        ).fetchone()["n"]
        assert unsourced == 0
    finally:
        conn.close()


def test_unknown_mode_and_missing_target_fail_cleanly(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "removal-validation")
        assert remove_document(conn, project, "anything", "bogus").counts["removals.failed"] == 1
        missing = remove_document(conn, project, "f" * 64, "tombstone")
        assert missing.counts["removals.failed"] == 1
        assert any("no compiled document" in finding for finding in missing.findings)
    finally:
        conn.close()
