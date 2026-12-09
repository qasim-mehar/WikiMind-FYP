from __future__ import annotations

import shutil
from pathlib import Path

import psycopg
import pytest
from typer.testing import CliRunner

from wikimind.cli import app

runner = CliRunner()
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"

# Unreachable on purpose: refusal must happen before any connection attempt.
CORPUS_URL_DSN = "postgresql://user:secret@127.0.0.1:1/wikimind_live_l3?connect_timeout=1"
CORPUS_KV_DSN = "host=127.0.0.1 port=1 dbname=wikimind_live_l3 connect_timeout=1"


@pytest.fixture
def clean_secret_env(monkeypatch):
    """Keep ambient secrets from mangling expected names in redacted output."""

    for name in ("WIKIMIND_DB", "PGPASSWORD", "WIKIMIND_ENV_FILE", "WIKIMIND_COST_DB_MIRROR"):
        monkeypatch.delenv(name, raising=False)


def test_root_cli_mounts_db() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "db" in result.output


def test_db_migrate_and_check(empty_db_dsn: str) -> None:
    migrated = runner.invoke(app, ["db", "migrate", "--dsn", empty_db_dsn])
    assert migrated.exit_code == 0
    assert "applied 000_enable_vector.sql" in migrated.output
    assert "applied 001_schema_v1.sql" in migrated.output

    checked = runner.invoke(app, ["db", "check", "--dsn", empty_db_dsn])
    assert checked.exit_code == 0
    assert "ok: database invariants hold" in checked.output

    with psycopg.connect(empty_db_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.embeddings')").fetchone() == ("embeddings",)


def test_missing_dsn_reports_once(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("WIKIMIND_DB", raising=False)
    for args in (["db", "migrate"], ["db", "reset", "--confirm"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 2
        assert result.output.count("no database DSN configured") == 1


def test_reset_requires_confirmation(empty_db_dsn: str) -> None:
    result = runner.invoke(app, ["db", "reset", "--dsn", empty_db_dsn])
    assert result.exit_code == 2
    assert "without --confirm" in result.output


def test_reset_rebuilds_schema(empty_db_dsn: str) -> None:
    assert runner.invoke(app, ["db", "migrate", "--dsn", empty_db_dsn]).exit_code == 0
    result = runner.invoke(app, ["db", "reset", "--confirm", "--dsn", empty_db_dsn])
    assert result.exit_code == 0
    assert "database reset complete" in result.output
    assert runner.invoke(app, ["db", "check", "--dsn", empty_db_dsn]).exit_code == 0


@pytest.mark.parametrize("dsn", [CORPUS_URL_DSN, CORPUS_KV_DSN])
def test_reset_refuses_protected_corpus_by_parsed_name(dsn: str, clean_secret_env) -> None:
    result = runner.invoke(app, ["db", "reset", "--confirm", "--dsn", dsn])
    assert result.exit_code == 2, result.output
    assert "refusing to reset protected database 'wikimind_live_l3'" in result.output
    assert "database reset complete" not in result.output


@pytest.mark.parametrize(
    ("dsn", "name"),
    [
        ("postgresql://user@127.0.0.1:1/postgres", "postgres"),
        ("postgresql://user@127.0.0.1:1/wikimind_template", "wikimind_template"),
        ("postgresql://user@127.0.0.1:1/template1", "template1"),
    ],
)
def test_reset_refuses_infrastructure_databases(dsn: str, name: str, clean_secret_env) -> None:
    result = runner.invoke(app, ["db", "reset", "--confirm", "--dsn", dsn])
    assert result.exit_code == 2, result.output
    assert f"refusing to reset protected database {name!r}" in result.output


def test_reset_refuses_dsn_without_database_name(clean_secret_env) -> None:
    result = runner.invoke(
        app, ["db", "reset", "--confirm", "--dsn", "postgresql://user@127.0.0.1:1"]
    )
    assert result.exit_code == 2, result.output
    assert "does not name a database" in result.output


def test_reset_does_not_refuse_a_safe_name_mentioned_elsewhere(clean_secret_env) -> None:
    dsn = (
        "postgresql://user@127.0.0.1:1/wikimind_l0"
        "?application_name=wikimind_live_l3&connect_timeout=1"
    )
    result = runner.invoke(app, ["db", "reset", "--confirm", "--dsn", dsn])
    assert "refusing to reset protected database" not in result.output


def test_check_connection_failure_exits_two() -> None:
    result = runner.invoke(
        app,
        [
            "db",
            "check",
            "--dsn",
            "postgresql://nobody@127.0.0.1:1/nope?connect_timeout=1",
        ],
    )
    assert result.exit_code == 2
    assert "db.connect" in result.output


def test_migrate_hash_mismatch_exits_two(empty_db_dsn: str, tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for source in sorted(MIGRATIONS.glob("*.sql")):
        shutil.copy2(source, migrations / source.name)

    first = runner.invoke(
        app,
        [
            "db",
            "migrate",
            "--dsn",
            empty_db_dsn,
            "--migrations-dir",
            str(migrations),
        ],
    )
    assert first.exit_code == 0

    changed = migrations / "001_schema_v1.sql"
    changed.write_text(changed.read_text(encoding="utf-8") + "\n-- changed\n", encoding="utf-8")
    second = runner.invoke(
        app,
        [
            "db",
            "migrate",
            "--dsn",
            empty_db_dsn,
            "--migrations-dir",
            str(migrations),
        ],
    )
    assert second.exit_code == 2
    assert "hash mismatch" in second.output
