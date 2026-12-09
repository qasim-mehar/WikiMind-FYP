"""P3 drill harness: oracle coverage, determinism, M6, and fail-loudly proof."""

from __future__ import annotations

import json

import psycopg
import pytest
from psycopg.rows import dict_row
from typer.testing import CliRunner

import wikimind.integrity.removal as removal_module
from wikimind.cli import app
from wikimind.integrity.drill import (
    DRILLS,
    EXPECTED_EXCLUDED,
    EXPECTED_LEAK,
    EXPECTED_SHARED,
    EXPECTED_SURVIVE,
    FRESH_DRILL,
    run_drill,
    run_drills,
    seed_drill,
)


def _run_one(dsn: str, spec, nonce: str):  # type: ignore[no-untyped-def]
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        return run_drill(conn, spec, seed=0, nonce=nonce)


def test_oracle_meets_the_v0_minimum_coverage() -> None:
    specs = (*DRILLS, FRESH_DRILL)
    claims = [claim for spec in specs for claim in spec.claims]
    assert len(DRILLS) >= 5
    assert len(claims) >= 20
    assert {spec.connectivity for spec in DRILLS} >= {"low", "medium", "high"}
    assert {claim.expected for claim in claims} == {
        EXPECTED_SURVIVE,
        EXPECTED_SHARED,
        EXPECTED_EXCLUDED,
        EXPECTED_LEAK,
    }
    assert sum(spec.entangled for spec in specs) >= 20


def test_oracle_expectations_are_hand_authored_literals() -> None:
    """The oracle is data; a derivation from system state would change these."""

    assert [claim.expected for claim in DRILLS[0].claims] == [
        EXPECTED_SHARED,
        EXPECTED_SURVIVE,
        EXPECTED_EXCLUDED,
        EXPECTED_SURVIVE,
        EXPECTED_EXCLUDED,
    ]
    assert [claim.expected for claim in DRILLS[3].claims] == [
        EXPECTED_EXCLUDED,
        EXPECTED_SURVIVE,
        EXPECTED_LEAK,
        EXPECTED_EXCLUDED,
        EXPECTED_SURVIVE,
        EXPECTED_EXCLUDED,
    ]


def test_shared_support_claim_survives(test_dsn: str) -> None:
    outcomes = {claim.key: claim for claim in _run_one(test_dsn, DRILLS[0], "accept-shared").claims}
    assert outcomes["r-shared"].ok is True
    assert outcomes["r-shared"].actual == "shared"
    assert outcomes["k-twin"].ok is True


def test_sole_support_claim_is_excluded(test_dsn: str) -> None:
    outcomes = {claim.key: claim for claim in _run_one(test_dsn, DRILLS[0], "accept-sole").claims}
    assert outcomes["r-sole"].ok is True
    assert outcomes["r-sole"].actual == "excluded"


def test_paraphrase_leak_is_caught(test_dsn: str) -> None:
    outcomes = {
        claim.key: claim for claim in _run_one(test_dsn, DRILLS[3], "accept-paraphrase").claims
    }
    assert outcomes["k-paraphrase"].ok is True
    assert outcomes["k-paraphrase"].actual == "leak-detected"


def test_drill_suite_scores_zero_m6(test_dsn: str) -> None:
    suite = run_drills(test_dsn, seed=7, nonce="pytest-zero")
    assert suite.m6_total == 0, [drill.to_dict() for drill in suite.all_drills if drill.m6]
    assert suite.fresh is not None
    assert suite.fresh.m6 == 0
    assert suite.leaks_total == 0
    assert suite.wrongly_deleted_total == 0
    # No LLM calls: removal and the oracle are deterministic.
    assert suite.llm_calls == 0
    assert suite.shadow_cost_usd == 0.0


def test_drill_reports_no_paraphrase_false_positives(test_dsn: str) -> None:
    suite = run_drills(test_dsn, seed=9, nonce="no-false-positives")
    assert all(drill.paraphrase_false_positives == 0 for drill in suite.all_drills)


def test_seed_drill_refuses_to_reuse_a_nonce(test_dsn: str) -> None:
    with psycopg.connect(test_dsn, row_factory=dict_row, autocommit=True) as conn:
        seed_drill(conn, DRILLS[0], nonce="duplicate-nonce")
        with pytest.raises(ValueError, match="already seeded"):
            seed_drill(conn, DRILLS[0], nonce="duplicate-nonce")


def test_drill_is_deterministic_given_the_seed(test_dsn: str) -> None:
    first = run_drills(test_dsn, seed=11, nonce="det-a", include_fresh=False)
    second = run_drills(test_dsn, seed=11, nonce="det-b", include_fresh=False)
    assert [
        (drill.m6, [(claim.key, claim.actual) for claim in drill.claims]) for drill in first.drills
    ] == [
        (drill.m6, [(claim.key, claim.actual) for claim in drill.claims]) for drill in second.drills
    ]


def test_drill_fails_loudly_when_rederivation_is_disabled(test_dsn: str, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A drill that cannot fail is not an oracle; disable the repair and see M6 > 0."""

    monkeypatch.setattr(removal_module, "materialize_version", lambda *a, **k: "unchanged")
    monkeypatch.setattr(removal_module, "_prune_edge_provenance", lambda *a, **k: None)
    suite = run_drills(test_dsn, seed=3, nonce="broken-rederivation", include_fresh=False)
    assert suite.m6_total > 0


def test_drill_cli_json(test_dsn: str) -> None:
    result = CliRunner().invoke(
        app, ["integrity", "drill", "--dsn", test_dsn, "--json", "--seed", "5"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["check"] == "drill"
    assert payload["ok"] is True
    assert payload["counts"]["m6_total"] == 0
    assert payload["counts"]["llm_calls"] == 0
