"""OKF node export: frontmatter + body, conformant, deterministic, score-free."""

from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest
from test_serve_api import (
    ENTITY_SLUG,
    seed_document,
    seed_graph,
    seed_node,
    seed_node_source,
    seed_project,
)

from wikimind.serve.okf import OKF_SPEC_VERSION, export_node_okf

_KEY = re.compile(r"^[a-z_][a-z0-9_]*$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_ACTOR = re.compile(r"^[^/\s]+/[^/\s]+$")


def _parse_document(text: str) -> tuple[dict[str, object], str]:
    """Independent consumer parser: frontmatter lines are ``key: <JSON>``."""

    assert text.startswith("---\n"), "concept file must open with a frontmatter fence"
    end = text.find("\n---\n", 4)
    assert end != -1, "concept file must close its frontmatter fence"
    frontmatter: dict[str, object] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(": ")
        assert separator, f"frontmatter line is not 'key: value': {line!r}"
        assert _KEY.match(key), f"frontmatter key is not lower_snake_case: {key!r}"
        assert key not in frontmatter, f"duplicate frontmatter key: {key!r}"
        frontmatter[key] = json.loads(value)
    return frontmatter, text[end + 5 :].lstrip("\n")


def _assert_no_floats(value: object, path: str = "") -> None:
    assert not isinstance(value, float), f"float at {path or '<root>'}"
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_no_floats(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{index}]")


def test_export_parses_and_conforms(db_conn):
    graph = seed_graph(db_conn, name=f"okf-{uuid4().hex[:8]}")

    text = export_node_okf(db_conn, graph.project_id, ENTITY_SLUG)
    frontmatter, body = _parse_document(text)

    assert OKF_SPEC_VERSION == "0.2"
    assert frontmatter["type"] == "entity"
    assert frontmatter["title"] == "Transformer Architecture"
    assert isinstance(frontmatter["description"], str)
    assert len(frontmatter["description"]) <= 160
    assert frontmatter["status"] == "active"
    generated = frontmatter["generated"]
    assert set(generated) == {"by", "at"}
    assert _ACTOR.match(generated["by"])
    assert _TIMESTAMP.match(generated["at"])
    sources = frontmatter["sources"]
    assert [entry["id"] for entry in sources] == ["attention", "bert"]
    assert all(entry["resource"] for entry in sources)
    _assert_no_floats(frontmatter)

    # No verification or confidence signal may appear in the frontmatter.
    serialized = json.dumps(frontmatter).lower()
    assert "verified" not in serialized
    assert "confidence" not in serialized

    # Body: title heading, rendered current version, ledger claims, edges.
    assert body.startswith("# Transformer Architecture\n")
    assert f"{ENTITY_SLUG} [entity]\n\n- rendered page" in body
    assert "- [c-" in body
    assert "The Transformer uses self-attention." in body
    assert "part_of out concept/attention (sources: attention)" in body


def test_export_is_deterministic(db_conn):
    graph = seed_graph(db_conn, name=f"okf-det-{uuid4().hex[:8]}")

    first = export_node_okf(db_conn, graph.project_id, ENTITY_SLUG)
    second = export_node_okf(db_conn, graph.project_id, ENTITY_SLUG)

    assert first == second


def test_export_of_unversioned_node(db_conn):
    project_id, _ = seed_project(db_conn, f"okf-empty-{uuid4().hex[:8]}")
    seed_node(db_conn, project_id, "entity/bare", node_type="entity")

    text = export_node_okf(db_conn, project_id, "entity/bare")
    frontmatter, body = _parse_document(text)

    assert frontmatter["type"] == "entity"
    assert frontmatter["sources"] == []
    assert "(no rendered version)" in body
    assert "- (none)" in body


def test_export_source_ids_stay_unique_on_slug_collision(db_conn):
    project_id, _ = seed_project(db_conn, f"okf-collide-{uuid4().hex[:8]}")
    document_a = seed_document(db_conn, project_id, "/alpha/paper.pdf")
    document_b = seed_document(db_conn, project_id, "/beta/paper.pdf")
    node = seed_node(db_conn, project_id, "entity/collide", node_type="entity")
    seed_node_source(db_conn, project_id, node, document_a)
    seed_node_source(db_conn, project_id, node, document_b)

    frontmatter, _ = _parse_document(export_node_okf(db_conn, project_id, "entity/collide"))

    entries = frontmatter["sources"]
    assert [entry["id"] for entry in entries] == ["paper", "paper-2"]
    assert [entry["resource"] for entry in entries] == ["/alpha/paper.pdf", "/beta/paper.pdf"]


def test_yaml_scalar_rejects_floats():
    from wikimind.serve.okf import _yaml_scalar

    with pytest.raises(TypeError):
        _yaml_scalar(0.5)
