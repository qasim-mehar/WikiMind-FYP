"""P3 restore coverage: tombstones are reversible (D5), retractions need a flag."""

from __future__ import annotations

import psycopg
from integrity_seed import seed_project
from psycopg.rows import dict_row
from test_integrity_removal_cli import _connect, _seed_compiled_reference

import wikimind.integrity.removal as removal_module
from wikimind.integrity.ledger import verify_ledger
from wikimind.integrity.removal import remove_document, restore_document, scan_leaks

SHA = "4" * 64


def test_tombstone_restore_round_trip_replays_the_manifest(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-round-trip")
        document, reference, claim = _seed_compiled_reference(conn, project, SHA)
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edges WHERE project_id = %s", (str(project),)
            ).fetchone()["n"]
            == 1
        )

        removal = remove_document(conn, project, SHA, "tombstone")
        assert removal.counts["removals.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "archived"
        )
        # The removal re-derivation deleted the only edge and excluded its claim.
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edges WHERE project_id = %s", (str(project),)
            ).fetchone()["n"]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edge_sources WHERE claim_id = %s", (str(claim),)
            ).fetchone()["n"]
            == 0
        )

        restore = restore_document(conn, project, SHA)
        assert restore.counts["restores.done"] == 1, restore.findings
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "active"
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edges WHERE project_id = %s", (str(project),)
            ).fetchone()["n"]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM edge_sources WHERE claim_id = %s", (str(claim),)
            ).fetchone()["n"]
            == 1
        )
        # Initial version + removal status + restore status.
        versions = conn.execute(
            "SELECT count(*) AS n FROM node_versions WHERE node_id = %s", (str(reference),)
        ).fetchone()["n"]
        assert versions == 3
        assert verify_ledger(conn, project).ok is True
        assert scan_leaks(conn, project).counts["leaks.total"] == 0
        assert document is not None
    finally:
        conn.close()


def test_restore_refuses_retracted_without_flag_and_accepts_it(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-retracted")
        _, reference, _ = _seed_compiled_reference(conn, project, SHA)
        assert remove_document(conn, project, SHA, "retracted").counts["removals.done"] == 1

        refused = restore_document(conn, project, SHA)
        assert refused.counts["restores.failed"] == 1
        assert any("include-retracted" in finding for finding in refused.findings)
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "retracted"
        )

        allowed = restore_document(conn, project, SHA, include_retracted=True)
        assert allowed.counts["restores.done"] == 1, allowed.findings
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(reference),)).fetchone()[
                "status"
            ]
            == "active"
        )
    finally:
        conn.close()


def test_restore_refuses_active_and_hard_deleted(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-guards")
        _seed_compiled_reference(conn, project, SHA)
        active = restore_document(conn, project, SHA)
        assert active.counts["restores.failed"] == 1
        assert any("nothing to restore" in finding for finding in active.findings)

        assert remove_document(conn, project, SHA, "tombstone").counts["removals.done"] == 1
        assert remove_document(conn, project, SHA, "duplicate").counts["removals.failed"] == 1
    finally:
        conn.close()


def test_restore_refuses_a_duplicate_deleted_node(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-hard-deleted")
        # A plain reference (no ledger) is eligible for duplicate deletion.
        sha = "5" * 64
        from test_integrity_removal import _seed_plain_reference

        _seed_plain_reference(conn, project, sha)
        assert remove_document(conn, project, sha, "duplicate").counts["removals.done"] == 1

        report = restore_document(conn, project, sha)
        assert report.counts["restores.failed"] == 1
        assert any("no compiled document matches" in finding for finding in report.findings)
    finally:
        conn.close()


def test_restore_takes_the_writer_lock(test_dsn: str, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    conn = psycopg.connect(test_dsn, row_factory=dict_row, autocommit=True)
    try:
        project = seed_project(conn, "restore-lock")
        _seed_compiled_reference(conn, project, SHA)
        assert remove_document(conn, project, SHA, "tombstone").counts["removals.done"] == 1
        real = removal_module.with_writer_lock
        calls: list[str] = []

        def spy(project_id, connection=None):  # type: ignore[no-untyped-def]
            calls.append(str(project_id))
            return real(project_id, connection)

        monkeypatch.setattr(removal_module, "with_writer_lock", spy)
        assert restore_document(conn, project, SHA).counts["restores.done"] == 1
        assert calls == [str(project)]
    finally:
        conn.close()


def test_restore_reactivates_a_page_left_stale_by_a_later_removal(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-cross-manifest")
        document_a, _ = _seed_plain_reference_for_test(conn, project, "6" * 64)
        document_b, _ = _seed_plain_reference_for_test(conn, project, "7" * 64)
        page = conn.execute(
            "INSERT INTO nodes (project_id, slug, node_type) "
            "VALUES (%s, 'cross-manifest-page', 'entity') RETURNING id",
            (str(project),),
        ).fetchone()["id"]
        version = conn.execute(
            "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
            "VALUES (%s, %s, 1, 'page [entity]') RETURNING id",
            (str(project), str(page)),
        ).fetchone()
        conn.execute(
            "UPDATE nodes SET current_version_id = %s WHERE id = %s",
            (str(version["id"]), str(page)),
        )
        for document in (document_a, document_b):
            conn.execute(
                "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
                (str(project), str(page), str(document)),
            )

        assert remove_document(conn, project, "6" * 64, "tombstone").counts["removals.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(page),)).fetchone()[
                "status"
            ]
            == "active"
        )
        assert remove_document(conn, project, "7" * 64, "tombstone").counts["removals.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(page),)).fetchone()[
                "status"
            ]
            == "stale"
        )

        # Restoring A brings back a source for the page; it must not stay stale
        # just because B's manifest was the one that marked it.
        assert restore_document(conn, project, "6" * 64).counts["restores.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(page),)).fetchone()[
                "status"
            ]
            == "active"
        )
    finally:
        conn.close()


def _seed_plain_reference_for_test(conn, project, sha):  # type: ignore[no-untyped-def]
    from test_integrity_removal import _seed_plain_reference

    return _seed_plain_reference(conn, project, sha)


def test_restore_reactivates_pages_marked_stale(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    try:
        project = seed_project(conn, "restore-stale-page")
        document, _reference, _ = _seed_compiled_reference(conn, project, SHA)
        page = conn.execute(
            "INSERT INTO nodes (project_id, slug, node_type) VALUES (%s, 'only-removed-source', "
            "'entity') RETURNING id",
            (str(project),),
        ).fetchone()["id"]
        version = conn.execute(
            "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
            "VALUES (%s, %s, 1, 'page [entity]') RETURNING id",
            (str(project), str(page)),
        ).fetchone()
        conn.execute(
            "UPDATE nodes SET current_version_id = %s WHERE id = %s",
            (str(version["id"]), str(page)),
        )
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
            (str(project), str(page), str(document)),
        )

        assert remove_document(conn, project, SHA, "tombstone").counts["removals.done"] == 1
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(page),)).fetchone()[
                "status"
            ]
            == "stale"
        )

        restore = restore_document(conn, project, SHA)
        assert restore.counts["restores.done"] == 1, restore.findings
        assert (
            conn.execute("SELECT status FROM nodes WHERE id = %s", (str(page),)).fetchone()[
                "status"
            ]
            == "active"
        )
    finally:
        conn.close()
