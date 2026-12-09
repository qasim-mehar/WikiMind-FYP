"""P10: freshness scoring, human verification events, and derived trust tiers."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from integrity_seed import (
    connect_db,
    seed_channel,
    seed_claim,
    seed_document,
    seed_edge,
    seed_node,
    seed_project,
)
from psycopg.types.json import Jsonb
from typer.testing import CliRunner

from wikimind.cli import app
from wikimind.integrity.events import NODE_FRESHNESS_STALE, NODE_UNVERIFIED, NODE_VERIFIED
from wikimind.integrity.freshness import (
    DEFAULT_THRESHOLDS,
    FreshnessInputs,
    Thresholds,
    TrustSignals,
    classify,
    freshness_score,
    node_evidence,
    parse_thresholds,
    sweep,
    trust_tier,
    trust_view,
    volatility_for,
)
from wikimind.integrity.verification import (
    latest_verification,
    latest_verifications,
    normalize_at,
    record_unverification,
    record_verification,
    validate_actor,
    verified_at,
)

runner = CliRunner()


# --- pure freshness model ---------------------------------------------------


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        # brand new page, one source, no contradictions
        (FreshnessInputs(0, None, 1, 0, None, "warm"), 100.0),
        # one warm half-life (180 days)
        (FreshnessInputs(180, None, 1, 0, None, "warm"), 50.0),
        # two warm half-lives; a brand-new source cannot rescue an old page
        (FreshnessInputs(360, 0, 1, 0, None, "warm"), 25.0),
        # hot decays ten times faster than cold at the same age
        (FreshnessInputs(30, None, 1, 0, None, "hot"), 50.0),
        (FreshnessInputs(30, None, 1, 0, None, "cold"), 100.0 * 0.5 ** (30 / 730)),
        # corroboration: +5 per extra source, capped at +10
        (FreshnessInputs(180, None, 3, 0, None, "warm"), 60.0),
        (FreshnessInputs(180, None, 9, 0, None, "warm"), 60.0),
        # contradiction: -20 each, capped at -40, and the score never goes below 0
        (FreshnessInputs(180, None, 1, 1, None, "warm"), 30.0),
        (FreshnessInputs(180, None, 1, 2, None, "warm"), 10.0),
        (FreshnessInputs(720, None, 1, 3, None, "warm"), 0.0),
        # the governing age is the worst of version and newest source
        (FreshnessInputs(180, 180, 1, 0, None, "warm"), 50.0),
        (FreshnessInputs(0, 180, 1, 0, None, "warm"), 50.0),
        # a new source can raise the score toward the version-age cap, never past it
        (FreshnessInputs(10, None, 1, 0, None, "warm"), 100.0 * 0.5 ** (10 / 180)),
        (FreshnessInputs(10, 100, 1, 0, None, "warm"), 100.0 * 0.5 ** (100 / 180)),
        # verification refreshes recency but does not erase a recorded conflict
        (FreshnessInputs(180, None, 1, 2, 0, "warm"), 60.0),
        # verification is a floor for the recency term
        (FreshnessInputs(720, None, 1, 0, 0, "warm"), 100.0),
        (FreshnessInputs(720, None, 1, 0, 180, "warm"), 50.0),
        (FreshnessInputs(180, None, 1, 0, 720, "warm"), 50.0),
    ],
)
def test_freshness_score_hand_computed(inputs: FreshnessInputs, expected: float) -> None:
    assert freshness_score(inputs) == pytest.approx(expected)


def test_volatility_class_changes_the_half_life() -> None:
    age = 60.0
    hot = freshness_score(FreshnessInputs(age, None, 1, 0, None, "hot"))
    warm = freshness_score(FreshnessInputs(age, None, 1, 0, None, "warm"))
    cold = freshness_score(FreshnessInputs(age, None, 1, 0, None, "cold"))
    assert hot < warm < cold
    assert volatility_for("citation") == "cold"
    assert volatility_for("memory") == "hot"
    assert volatility_for("entity", "hot") == "hot"
    with pytest.raises(ValueError, match="unknown volatility"):
        volatility_for("entity", "lukewarm")  # type: ignore[arg-type]


def test_freshness_inputs_are_validated() -> None:
    with pytest.raises(ValueError, match="version_age_days"):
        FreshnessInputs(-1, None, 1, 0, None)
    with pytest.raises(ValueError, match="source_count"):
        FreshnessInputs(0, None, -1, 0, None)
    with pytest.raises(ValueError, match="unknown volatility"):
        FreshnessInputs(0, None, 1, 0, None, "tepid")  # type: ignore[arg-type]
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="must be finite"):
            FreshnessInputs(bad, None, 1, 0, None)
        with pytest.raises(ValueError, match="must be finite"):
            FreshnessInputs(0, bad, 1, 0, None)


@pytest.mark.parametrize(
    ("score", "expected"),
    [(100.0, "fresh"), (70.0, "fresh"), (69.999, "due"), (40.0, "due"), (39.999, "stale")],
)
def test_classify_threshold_boundaries(score: float, expected: str) -> None:
    assert classify(score, DEFAULT_THRESHOLDS) == expected


def test_classify_never_calls_a_tombstone_fresh() -> None:
    assert classify(100.0, DEFAULT_THRESHOLDS, status="active") == "fresh"
    assert classify(100.0, DEFAULT_THRESHOLDS, status="archived") == "due"
    assert classify(100.0, DEFAULT_THRESHOLDS, status="retracted") == "due"
    assert classify(10.0, DEFAULT_THRESHOLDS, status="archived") == "stale"


def test_thresholds_parse_and_validate() -> None:
    assert parse_thresholds("70,40") == Thresholds(70.0, 40.0)
    assert parse_thresholds("50, 20") == Thresholds(50.0, 20.0)
    for bad in ("70", "70,40,10", "fresh,40", "40,70", "-1,0", "101,40"):
        with pytest.raises(ValueError):
            parse_thresholds(bad)


# --- derived trust tier -----------------------------------------------------


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        # the documented branches, in order
        (TrustSignals("archived", 9, 0, True), "low"),
        (TrustSignals("retracted", 9, 0, True), "low"),
        (TrustSignals("active", 9, 2, True), "low"),
        (TrustSignals("stale", 2, 0, True), "medium"),
        (TrustSignals("stale", 0, 0, False), "low"),
        (TrustSignals("superseded", 3, 0, True), "medium"),
        (TrustSignals("active", 4, 1, True), "medium"),
        (TrustSignals("active", 2, 0, True), "high"),
        (TrustSignals("active", 1, 0, True), "medium"),
        (TrustSignals("active", 2, 0, False), "medium"),
        (TrustSignals("active", 1, 0, False), "medium"),
        (TrustSignals("active", 0, 0, False), "low"),
    ],
)
def test_trust_tier_table(signals: TrustSignals, expected: str) -> None:
    assert trust_tier(signals) == expected


# --- verification events ----------------------------------------------------


@pytest.mark.parametrize(
    "actor",
    [
        "",
        "   ",
        "agent:bot",
        "human:",
        "process:",
        "qasim",
        "robot:1",
        "Human:x",
        " process:x",
        "human: agent",
        "human:\u200b",
        "human:q a",
    ],
)
def test_actor_must_be_explicit(actor: str) -> None:
    with pytest.raises(ValueError):
        validate_actor(actor)


@pytest.mark.parametrize("actor", ["human:qasim", "process:lint", "human:qasim@example.org"])
def test_actor_accepts_explicit_human_or_process(actor: str) -> None:
    assert validate_actor(actor) == actor


def test_verification_timestamp_is_normalized_and_not_future() -> None:
    assert normalize_at(datetime(2020, 1, 1)) == datetime(2020, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="future"):
        normalize_at(datetime.now(UTC) + timedelta(days=1))


# --- database fixtures ------------------------------------------------------


def _age_node(conn, node_id: UUID, days: int) -> None:
    """Backdate a seeded page and its supporting documents by ``days``."""

    conn.execute(
        "UPDATE nodes SET created_at = now() - make_interval(days => %s) WHERE id = %s",
        (days, str(node_id)),
    )
    conn.execute(
        "UPDATE documents SET ingested_at = now() - make_interval(days => %s) "
        "WHERE id IN (SELECT document_id FROM node_sources WHERE node_id = %s)",
        (days, str(node_id)),
    )


def _add_source(conn, project_id: UUID, node_id: UUID) -> UUID:
    document = seed_document(conn, project_id)
    conn.execute(
        "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
        (str(project_id), str(node_id), str(document)),
    )
    return document


def _event_kinds(conn, project_id: UUID) -> list[str]:
    return [
        row["kind"]
        for row in conn.execute(
            "SELECT kind FROM events WHERE project_id = %s ORDER BY id", (str(project_id),)
        ).fetchall()
    ]


def test_sweep_reports_then_applies_stale_exactly_once(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"freshness-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "old-page")
        _age_node(conn, node, 400)

        report = sweep(conn, project)
        assert not report.ok
        assert report.counts["class.stale"] == 1
        status = conn.execute("SELECT status FROM nodes WHERE id = %s", (str(node),)).fetchone()[
            "status"
        ]
        assert status == "active"
        assert _event_kinds(conn, project) == []

        applied = sweep(conn, project, apply=True)
        assert applied.counts["applied"] == 1
        assert applied.ok  # the stale findings were acted on
        status = conn.execute("SELECT status FROM nodes WHERE id = %s", (str(node),)).fetchone()[
            "status"
        ]
        assert status == "stale"
        assert _event_kinds(conn, project) == [NODE_FRESHNESS_STALE]
        payload = conn.execute(
            "SELECT data FROM events WHERE project_id = %s", (str(project),)
        ).fetchone()["data"]
        assert payload["node_id"] == str(node)
        assert payload["previous_status"] == "active"
        assert not {"score", "trust", "confidence"} & set(payload)

        again = sweep(conn, project, apply=True)
        assert again.counts.get("applied", 0) == 0
        assert again.counts["already_stale"] == 1
        assert again.ok
        assert _event_kinds(conn, project) == [NODE_FRESHNESS_STALE]
    finally:
        conn.close()


def test_archived_and_retracted_are_never_marked_or_trusted(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"freshness-tombstone-{uuid4().hex[:8]}")
        archived = seed_node(conn, project, "archived-page")
        retracted = seed_node(conn, project, "retracted-page")
        conn.execute("UPDATE nodes SET status = 'archived' WHERE id = %s", (str(archived),))
        conn.execute("UPDATE nodes SET status = 'retracted' WHERE id = %s", (str(retracted),))
        _age_node(conn, archived, 800)
        _age_node(conn, retracted, 800)

        report = sweep(conn, project, apply=True)
        assert report.counts["skipped.archived"] == 1
        assert report.counts["skipped.retracted"] == 1
        statuses = {
            row["slug"]: row["status"]
            for row in conn.execute(
                "SELECT slug, status FROM nodes WHERE project_id = %s", (str(project),)
            ).fetchall()
        }
        assert statuses == {"archived-page": "archived", "retracted-page": "retracted"}
        assert _event_kinds(conn, project) == []
        assert trust_view(conn, project, archived).tier == "low"
        assert trust_view(conn, project, retracted).tier == "low"
    finally:
        conn.close()


def test_verification_is_append_only_and_project_scoped(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"verify-{uuid4().hex[:8]}")
        other_project = seed_project(conn, f"verify-other-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "verified-page")
        other = seed_node(conn, other_project, "verified-page")
        at = datetime.now(UTC) - timedelta(days=1)

        assert verified_at(conn, node) is None
        event_id = record_verification(conn, node, "human:qasim", at, "checked")
        assert verified_at(conn, node) == at
        assert verified_at(conn, other) is None

        record_unverification(conn, node, "human:qasim", at + timedelta(hours=1))
        assert verified_at(conn, node) is None
        record = latest_verification(conn, node)
        assert record is not None
        assert record.kind == NODE_UNVERIFIED
        assert record.verified is False

        payload = conn.execute("SELECT data FROM events WHERE id = %s", (event_id,)).fetchone()[
            "data"
        ]
        assert payload["actor"] == "human:qasim"
        assert payload["note"] == "checked"
        assert "confidence" not in payload
        assert set(latest_verifications(conn, project)) == {str(node)}
    finally:
        conn.close()


def test_trust_is_derived_and_writes_nothing(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"trust-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "trusted-page")
        _add_source(conn, project, node)
        record_verification(conn, node, "process:test", datetime.now(UTC))

        before_events = len(_event_kinds(conn, project))
        before = conn.execute(
            "SELECT status, current_version_id FROM nodes WHERE id = %s", (str(node),)
        ).fetchone()

        view = trust_view(conn, project, node)
        assert view is not None
        assert view.tier == "high"
        assert view.to_dict()["source_count"] == 2
        assert "confidence" not in view.to_dict()

        sweep(conn, project)  # report-only must not write
        assert len(_event_kinds(conn, project)) == before_events
        after = conn.execute(
            "SELECT status, current_version_id FROM nodes WHERE id = %s", (str(node),)
        ).fetchone()
        assert after == before
    finally:
        conn.close()


def test_contradictions_cap_trust(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"contradiction-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "contested-page")
        _add_source(conn, project, node)
        record_verification(conn, node, "human:qasim", datetime.now(UTC))
        assert trust_view(conn, project, node).tier == "high"

        other = seed_node(conn, project, "other-page")
        seed_edge(conn, project, node, other, edge_type="contradicts")
        assert trust_view(conn, project, node).tier == "medium"

        third = seed_node(conn, project, "third-page")
        seed_edge(conn, project, node, third, edge_type="contradicts")
        assert trust_view(conn, project, node).tier == "low"
    finally:
        conn.close()


def test_verification_binds_to_the_current_version(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"version-bound-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "version-bound-page")
        at = datetime.now(UTC)
        record_verification(conn, node, "human:qasim", at)
        assert verified_at(conn, node) == at

        next_version = conn.execute(
            "SELECT coalesce(max(version), 0) + 1 AS n FROM node_versions WHERE node_id = %s",
            (str(node),),
        ).fetchone()["n"]
        version = conn.execute(
            "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (str(project), str(node), next_version, "changed [entity]"),
        ).fetchone()
        conn.execute(
            "UPDATE nodes SET current_version_id = %s WHERE id = %s",
            (str(version["id"]), str(node)),
        )

        assert latest_verification(conn, node) is None
        assert verified_at(conn, node) is None
        assert trust_view(conn, project, node).tier == "medium"
    finally:
        conn.close()


def test_verification_accepts_any_uuid_case(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"uuid-case-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "uuid-case-page")
        at = datetime.now(UTC)
        record_verification(conn, str(node).upper(), "human:qasim", at)
        assert verified_at(conn, node) == at
    finally:
        conn.close()


def test_latest_verifications_survives_malformed_events(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"malformed-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "malformed-page")
        # Raw inserts simulate a writer bypassing the library; reads must not crash.
        conn.execute(
            "INSERT INTO events (project_id, kind, data) VALUES (%s, %s, %s)",
            (str(project), NODE_VERIFIED, Jsonb({})),
        )
        conn.execute(
            "INSERT INTO events (project_id, kind, data) VALUES (%s, %s, %s)",
            (str(project), NODE_UNVERIFIED, Jsonb({"node_id": str(node)})),
        )
        assert latest_verifications(conn, project) == {}
        assert verified_at(conn, node) is None

        # A matching event with an unparsable timestamp falls back to created_at.
        version = conn.execute(
            "SELECT current_version_id FROM nodes WHERE id = %s", (str(node),)
        ).fetchone()["current_version_id"]
        event = conn.execute(
            "INSERT INTO events (project_id, kind, data) VALUES (%s, %s, %s) "
            "RETURNING id, created_at",
            (
                str(project),
                NODE_VERIFIED,
                Jsonb(
                    {
                        "node_id": str(node),
                        "node_version_id": str(version),
                        "actor": "human:q",
                        "at": "not-a-date",
                    }
                ),
            ),
        ).fetchone()
        record = latest_verifications(conn, project)[str(node)]
        assert record.at == event["created_at"]
        assert record.verified is True
    finally:
        conn.close()


def test_corroboration_counts_independent_content(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"corroboration-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "corroborated-page")
        first = conn.execute(
            "SELECT document_id FROM node_sources WHERE node_id = %s", (str(node),)
        ).fetchone()["document_id"]
        sha = conn.execute("SELECT sha256 FROM documents WHERE id = %s", (str(first),)).fetchone()[
            "sha256"
        ]
        # Same content re-ingested under another prompt: a second documents row,
        # but not a second independent source.
        duplicate = conn.execute(
            "INSERT INTO documents (project_id, sha256, source_uri, parser, prompt_version, "
            "model, schema_version) VALUES (%s, %s, 'memo://duplicate', 'text', "
            "'parse-v2', 'fake', 'v1') RETURNING id",
            (str(project), sha),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
            (str(project), str(node), str(duplicate)),
        )
        first_ingested = conn.execute(
            "SELECT ingested_at FROM documents WHERE id = %s", (str(first),)
        ).fetchone()["ingested_at"]
        evidence = node_evidence(conn, project, node)
        assert evidence.source_count == 1
        # The duplicate's newer ingested_at must not act as new evidence.
        assert evidence.newest_source_at == first_ingested

        _add_source(conn, project, node)
        assert node_evidence(conn, project, node).source_count == 2
    finally:
        conn.close()


def test_contradiction_count_follows_the_ledger(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"ledger-contradiction-{uuid4().hex[:8]}")
        citation = seed_node(conn, project, "citation-a", node_type="citation")
        other = seed_node(conn, project, "citation-b", node_type="citation")
        page = seed_node(conn, project, "page")
        document = seed_document(conn, project)
        channel = seed_channel(conn, project, document)
        claim = seed_claim(conn, project, citation, channel, document)
        conn.execute(
            "INSERT INTO ledger_blocks (project_id, node_id, claim_id, position, block_type) "
            "VALUES (%s, %s, %s, 0, 'claim')",
            (str(project), str(page), str(claim)),
        )
        seed_edge(conn, project, citation, other, edge_type="contradicts", claims=(claim,))

        # The L2 page owns the contradiction through its ledger block; the L1
        # citation owns it through the incident edge.
        assert node_evidence(conn, project, page).contradiction_count == 1
        assert node_evidence(conn, project, citation).contradiction_count == 1
        assert node_evidence(conn, project, other).contradiction_count == 1
    finally:
        conn.close()


def test_sweep_is_project_scoped(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"scoped-a-{uuid4().hex[:8]}")
        other = seed_project(conn, f"scoped-b-{uuid4().hex[:8]}")
        aged = seed_node(conn, project, "aged-page")
        _age_node(conn, aged, 400)
        seed_node(conn, other, "fresh-page")

        report = sweep(conn, project)
        assert report.counts["nodes.total"] == 1
        assert [row["slug"] for row in report.rows] == ["aged-page"]
    finally:
        conn.close()


def test_volatility_override_changes_classification(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"volatility-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "sixty-days")
        _age_node(conn, node, 60)

        warm = sweep(conn, project)  # warm: 100 * 0.5 ** (60/180) = 79.37
        assert warm.counts["class.fresh"] == 1
        hot = sweep(conn, project, volatility="hot")  # hot: 100 * 0.5 ** 2 = 25
        assert hot.counts["class.stale"] == 1
    finally:
        conn.close()


def test_memory_node_is_low_trust(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"memory-trust-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "memory-page", node_type="memory")
        view = trust_view(conn, project, node)
        assert view.tier == "low"
        assert view.to_dict()["source_count"] == 0
        assert trust_view(conn, project, uuid4()) is None

        # The memory graph has its own decay/compaction; freshness must not
        # flip a memory node's status.
        _age_node(conn, node, 400)
        report = sweep(conn, project, apply=True)
        assert report.counts["skipped.memory"] == 1
        status = conn.execute("SELECT status FROM nodes WHERE id = %s", (str(node),)).fetchone()[
            "status"
        ]
        assert status == "active"
    finally:
        conn.close()


def test_due_pages_are_warnings_not_findings(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"due-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "due-page")
        _age_node(conn, node, 200)  # warm: 100 * 0.5 ** (200/180) = 46.30
        report = sweep(conn, project)
        assert report.ok
        assert report.counts["class.due"] == 1
        assert any(line.startswith("due:") for line in report.warnings)
    finally:
        conn.close()


def test_apply_rolls_back_when_the_event_write_fails(test_dsn: str, monkeypatch) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"rollback-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "rollback-page")
        _age_node(conn, node, 400)

        def boom(*args, **kwargs):
            raise RuntimeError("forced event failure")

        monkeypatch.setattr("wikimind.integrity.freshness.emit_event", boom)
        with pytest.raises(RuntimeError, match="forced"):
            sweep(conn, project, apply=True)

        # The status update and the event share one locked transaction.
        status = conn.execute("SELECT status FROM nodes WHERE id = %s", (str(node),)).fetchone()[
            "status"
        ]
        assert status == "active"
        assert _event_kinds(conn, project) == []
    finally:
        conn.close()


def test_apply_reads_under_the_writer_lock(test_dsn: str, monkeypatch) -> None:
    from wikimind.db.locks import writer_lock_held
    from wikimind.integrity import freshness as freshness_module

    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, f"lock-read-{uuid4().hex[:8]}")
        node = seed_node(conn, project, "lock-read-page")
        _age_node(conn, node, 400)

        real = freshness_module._load_evidence
        locks: list[bool] = []

        def spy(conn_, project_id, node_id=None):
            locks.append(writer_lock_held(conn_, project_id))
            return real(conn_, project_id, node_id)

        monkeypatch.setattr(freshness_module, "_load_evidence", spy)
        sweep(conn, project, apply=True)
        assert locks == [True]

        locks.clear()
        sweep(conn, project)  # report-only needs no lock
        assert locks == [False]
    finally:
        conn.close()


# --- CLI integration (Ruling 23) -------------------------------------------


def _seed_cli_page(conn, name: str, *, days: int) -> tuple[UUID, UUID]:
    project = seed_project(conn, name)
    node = seed_node(conn, project, f"{name}-page")
    _age_node(conn, node, days)
    return project, node


def test_freshness_cli_reports_applies_and_is_idempotent(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        name = f"fresh-cli-{uuid4().hex[:8]}"
        project, _ = _seed_cli_page(conn, name, days=400)
    finally:
        conn.close()

    first = runner.invoke(app, ["integrity", "freshness", name, "--dsn", test_dsn, "--json"])
    assert first.exit_code == 1, first.output
    payload = json.loads(first.output)
    assert payload["check"] == "freshness"
    assert payload["counts"]["class.stale"] == 1

    applied = runner.invoke(
        app, ["integrity", "freshness", name, "--dsn", test_dsn, "--json", "--apply"]
    )
    assert applied.exit_code == 0, applied.output
    assert json.loads(applied.output)["counts"]["applied"] == 1

    second = runner.invoke(
        app, ["integrity", "freshness", name, "--dsn", test_dsn, "--json", "--apply"]
    )
    assert second.exit_code == 0, second.output
    payload = json.loads(second.output)
    assert payload["counts"].get("applied", 0) == 0
    assert payload["counts"]["already_stale"] == 1

    check = connect_db(test_dsn)
    try:
        assert _event_kinds(check, project).count(NODE_FRESHNESS_STALE) == 1
    finally:
        check.close()


def test_freshness_cli_rejects_bad_thresholds() -> None:
    result = runner.invoke(app, ["integrity", "freshness", "whatever", "--thresholds", "nope"])
    assert result.exit_code == 2
    assert "thresholds" in result.output


def test_verify_cli_requires_an_explicit_actor(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        name = f"verify-cli-{uuid4().hex[:8]}"
        project = seed_project(conn, name)
        seed_node(conn, project, "verify-cli-page")
    finally:
        conn.close()

    missing = runner.invoke(
        app, ["integrity", "verify", "verify-cli-page", "--project", name, "--dsn", test_dsn]
    )
    assert missing.exit_code != 0

    rejected = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "verify-cli-page",
            "--by",
            "agent:bot",
            "--project",
            name,
            "--dsn",
            test_dsn,
        ],
    )
    assert rejected.exit_code == 2
    assert "human:<id> or process:<id>" in rejected.output

    accepted = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "verify-cli-page",
            "--by",
            "human:qasim",
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--json",
        ],
    )
    assert accepted.exit_code == 0, accepted.output
    payload = json.loads(accepted.output)
    assert payload["verified"] is True
    assert payload["actor"] == "human:qasim"

    trusted = runner.invoke(
        app,
        ["integrity", "trust", "verify-cli-page", "--project", name, "--dsn", test_dsn, "--json"],
    )
    assert trusted.exit_code == 0, trusted.output
    assert json.loads(trusted.output)["verified"] is True

    unverified = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "verify-cli-page",
            "--by",
            "human:qasim",
            "--unverify",
            "--project",
            name,
            "--dsn",
            test_dsn,
            "--json",
        ],
    )
    assert unverified.exit_code == 0, unverified.output
    assert json.loads(unverified.output)["verified"] is False
    after = runner.invoke(
        app,
        ["integrity", "trust", "verify-cli-page", "--project", name, "--dsn", test_dsn, "--json"],
    )
    assert json.loads(after.output)["verified"] is False


def test_slug_lookup_without_project_refuses_ambiguity(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        first = seed_project(conn, f"ambiguous-a-{uuid4().hex[:8]}")
        second = seed_project(conn, f"ambiguous-b-{uuid4().hex[:8]}")
        seed_node(conn, first, "shared-slug")
        seed_node(conn, second, "shared-slug")
    finally:
        conn.close()

    result = runner.invoke(app, ["integrity", "trust", "shared-slug", "--dsn", test_dsn, "--json"])
    assert result.exit_code == 2
    assert "ambiguous" in result.output


def test_verify_cli_rejects_bad_inputs(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        name = f"verify-bad-{uuid4().hex[:8]}"
        project = seed_project(conn, name)
        seed_node(conn, project, "verify-bad-page")
    finally:
        conn.close()

    bad_at = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "verify-bad-page",
            "--by",
            "human:q",
            "--at",
            "not-a-date",
            "--project",
            name,
            "--dsn",
            test_dsn,
        ],
    )
    assert bad_at.exit_code == 2

    future = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "verify-bad-page",
            "--by",
            "human:q",
            "--at",
            "2999-01-01",
            "--project",
            name,
            "--dsn",
            test_dsn,
        ],
    )
    assert future.exit_code == 2
    assert "future" in future.output

    unknown = runner.invoke(
        app,
        [
            "integrity",
            "verify",
            "missing-page",
            "--by",
            "human:q",
            "--project",
            name,
            "--dsn",
            test_dsn,
        ],
    )
    assert unknown.exit_code == 2


def test_cli_bad_dsn_exits_two() -> None:
    result = runner.invoke(
        app, ["integrity", "freshness", "p", "--dsn", "postgresql://wikimind@127.0.0.1:1/nope"]
    )
    assert result.exit_code == 2, result.output
    assert "error:" in result.output
