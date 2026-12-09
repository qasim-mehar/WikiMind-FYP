"""CLI integration for ``wikimind read ...`` (Ruling 23).

Drives the real root Typer app against a template-spawned database with no
LLM calls: the read surface is pure SQL.
"""

from __future__ import annotations

import json
import re
from uuid import uuid4

import psycopg
import pytest
from test_serve_api import ENTITY_SLUG, seed_graph
from typer.testing import CliRunner

from wikimind.cli import app as root_app

runner = CliRunner(env={"COLUMNS": "200"})
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(output: str) -> str:
    return _ANSI.sub("", output)


@pytest.fixture
def seeded(test_dsn):
    with psycopg.connect(test_dsn, autocommit=True) as conn:
        return seed_graph(conn, name=f"serve-cli-{uuid4().hex[:8]}")


def _invoke(test_dsn, graph, *args: str):
    return runner.invoke(
        root_app,
        ["read", "--project", graph.project_name, "--dsn", test_dsn, *args],
    )


def test_read_is_mounted_and_lists_commands():
    result = runner.invoke(root_app, ["read", "--help"])

    assert result.exit_code == 0, result.output
    output = _plain(result.output)
    for command in ("overview", "card", "page", "claim", "list", "export-okf"):
        assert command in output


def test_read_requires_project(test_dsn):
    result = runner.invoke(root_app, ["read", "--dsn", test_dsn, "overview"])

    assert result.exit_code == 2
    assert "--project" in _plain(result.output)


def test_overview_json(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "overview", "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["project_name"] == seeded.project_name
    assert payload["document_count"] == 2
    assert payload["claim_count"] == 3
    assert payload["edge_count"] == 1
    assert payload["node_counts_by_type"]["entity"] == 1
    assert payload["last_activity"]


def test_card_json_and_human(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "card", ENTITY_SLUG, "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert set(payload) == {
        "project_id",
        "slug",
        "node_type",
        "status",
        "title",
        "description",
        "claim_count",
        "top_claims",
        "source_documents",
        "trust",
        "current_version",
        "updated_at",
    }
    assert payload["slug"] == ENTITY_SLUG
    assert payload["claim_count"] == 3
    assert [claim["claim_id"] for claim in payload["top_claims"]] == [
        str(claim_id) for claim_id in seeded.ledger_order
    ]
    assert payload["trust"] == "medium"

    human = _invoke(test_dsn, seeded, "card", ENTITY_SLUG)
    assert human.exit_code == 0
    assert "title: Transformer Architecture" in _plain(human.output)


def test_card_not_found_exits_1(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "card", "entity/missing")

    assert result.exit_code == 1
    assert "not found" in _plain(result.output)


def test_unknown_project_exits_1(test_dsn):
    result = runner.invoke(
        root_app, ["read", "--project", f"nope-{uuid4().hex[:8]}", "--dsn", test_dsn, "overview"]
    )

    assert result.exit_code == 1


def test_page_pagination_json(seeded, test_dsn):
    result = _invoke(
        test_dsn, seeded, "page", ENTITY_SLUG, "--limit", "2", "--offset", "2", "--json"
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["claims"]["total"] == 3
    assert payload["claims"]["offset"] == 2
    assert payload["claims"]["has_more"] is False
    assert [claim["claim_id"] for claim in payload["claims"]["items"]] == [
        str(seeded.ledger_order[2])
    ]
    assert payload["edges"]["total"] == 1
    assert payload["rendered_text"].startswith(ENTITY_SLUG)


def test_page_can_omit_sections(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "page", ENTITY_SLUG, "--no-claims", "--no-edges", "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["claims"] is None
    assert payload["edges"] is None


def test_claim_json_and_invalid_id(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "claim", str(seeded.claims[0]), "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["claim_id"] == str(seeded.claims[0])
    assert payload["document_slug"] == "attention"
    assert payload["channel_kind"] == "section"

    invalid = _invoke(test_dsn, seeded, "claim", "not-a-uuid")
    assert invalid.exit_code == 2


def test_list_filters_and_usage_errors(seeded, test_dsn):
    result = _invoke(test_dsn, seeded, "list", "--type", "entity", "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["total"] == 1
    assert payload["items"][0]["slug"] == ENTITY_SLUG

    bad_type = _invoke(test_dsn, seeded, "list", "--type", "bogus")
    assert bad_type.exit_code == 2
    bad_status = _invoke(test_dsn, seeded, "list", "--status", "bogus")
    assert bad_status.exit_code == 2


def test_export_okf_writes_file(seeded, test_dsn, tmp_path):
    out = tmp_path / "nested" / "entity.md"
    result = _invoke(test_dsn, seeded, "export-okf", ENTITY_SLUG, "--out", str(out), "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["slug"] == ENTITY_SLUG
    assert payload["out"] == str(out)
    text = out.read_text(encoding="utf-8")
    assert payload["bytes"] == len(text.encode("utf-8"))
    assert text.startswith("---\n")
    assert "\n---\n" in text

    missing = _invoke(test_dsn, seeded, "export-okf", "entity/missing", "--out", str(out))
    assert missing.exit_code == 1
