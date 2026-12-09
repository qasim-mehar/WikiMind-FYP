from __future__ import annotations

import hashlib
import os
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

from wikimind.config import Settings, load_dotenv, redact, redact_secret
from wikimind.db.connection import with_dbname
from wikimind.db.ids import CHANNEL_ID_SEPARATOR, channel_id


def test_redact_masks_dsn_password() -> None:
    result = redact("postgresql://alice:hunter2@localhost:5432/wiki")
    assert result == "postgresql://alice:***@localhost:5432/wiki"
    assert "hunter2" not in result


def test_redact_masks_env_secret_values_in_log_lines(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKeyValue123")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-fake-value")
    log_line = (
        "llm call failed: GEMINI_API_KEY=AIzaSyFakeKeyValue123 "
        "OPENROUTER_API_KEY=sk-or-v1-fake-value"
    )
    result = redact(log_line)
    assert "AIzaSyFakeKeyValue123" not in result
    assert "sk-or-v1-fake-value" not in result
    assert result.count("***") == 2


def test_redact_masks_dsn_password_from_env(monkeypatch) -> None:
    monkeypatch.delenv("PGPASSWORD", raising=False)
    dsn = "postgresql://wikimind:wikimind-dev-2026@localhost:5432/postgres"
    monkeypatch.setenv("WIKIMIND_DB", dsn)
    result = redact(f"cannot connect: {dsn}")
    assert "wikimind-dev-2026" not in result
    assert "postgresql://wikimind:***@localhost:5432/postgres" in result


def test_redact_masks_env_secrets_inside_json(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "hunter2")
    result = redact('{"api_key": "hunter2", "note": "value hunter2 again"}')
    assert "hunter2" not in result
    assert result == '{"api_key": "***", "note": "value *** again"}'


def test_redact_without_env_secrets_does_not_crash(monkeypatch) -> None:
    for key in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "WIKIMIND_DB"):
        monkeypatch.delenv(key, raising=False)
    assert redact("nothing to hide") == "nothing to hide"
    assert redact("postgresql://alice:hunter2@localhost/db") == (
        "postgresql://alice:***@localhost/db"
    )
    assert redact(None) == ""


def test_redact_masks_bearer_tokens() -> None:
    assert "tok" not in redact("Authorization: Bearer tok123")
    assert redact("Bearer abc:def") == "Bearer ***"


def test_settings_repr_is_redacted() -> None:
    settings = Settings(
        db_dsn="postgresql://alice:hunter2@localhost/wiki",
        gemini_api_key="AIza-secret-value",
        openrouter_api_key="sk-or-secret",
    )
    rendered = repr(settings)
    assert "hunter2" not in rendered
    assert "AIza-secret-value" not in rendered
    assert "sk-or-secret" not in rendered
    assert "***" in rendered


def test_redact_secret_keeps_short_suffix() -> None:
    assert redact_secret("abcdefgh", keep=4) == "***efgh"
    assert redact_secret("abc", keep=4) == "***"
    assert redact_secret("abcdefgh", keep=0) == "***"
    assert redact_secret("abcdefgh", keep=-1) == "***"


def test_load_dotenv_does_not_override_by_default(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nexport WIKIMIND_DB='postgresql://example/db'\nGEMINI_API_KEY=from-file\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("WIKIMIND_DB", "postgresql://existing/db")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    assert load_dotenv(env_file) == env_file
    assert "existing" in os.environ["WIKIMIND_DB"]
    assert os.environ["GEMINI_API_KEY"] == "from-file"


def test_redact_masks_keyword_value_dsn_password() -> None:
    result = redact("host=localhost dbname=wiki user=alice password=hunter2")
    assert result == "host=localhost dbname=wiki user=alice password=***"
    assert "hunter2" not in result


def test_redact_masks_quoted_keyword_value_dsn_password() -> None:
    result = redact("host=localhost password='two words' dbname=wiki")
    assert "two words" not in result
    assert "password=" in result
    assert "***" in result


def test_redact_keeps_json_valid_for_password_assignments() -> None:
    import json

    note = redact('{"note":"password=hunter2","x":1}')
    field = redact('{"password": "hunter2", "x": 1}')
    assert "hunter2" not in note
    assert "hunter2" not in field
    assert json.loads(note) == {"note": "password=***", "x": 1}
    assert json.loads(field) == {"password": "***", "x": 1}


def test_redact_masks_empty_user_uri_password() -> None:
    result = redact("postgresql://:hunter2@localhost/db")
    assert "hunter2" not in result


def test_redact_masks_pgpassword_env(monkeypatch) -> None:
    monkeypatch.setenv("PGPASSWORD", "pg-sentinel-secret")
    result = redact("driver: PGPASSWORD=pg-sentinel-secret")
    assert "pg-sentinel-secret" not in result


def test_redact_treats_a_bare_string_extra_as_one_secret() -> None:
    assert redact("hello world", "secret") == "hello world"
    assert redact("hello secret world", "secret") == "hello *** world"


def test_redact_masks_keyword_value_dsn_password_from_env(monkeypatch) -> None:
    dsn = "host=localhost dbname=postgres user=wikimind password=wikimind-dev-2026"
    monkeypatch.setenv("WIKIMIND_DB", dsn)
    # conninfo_to_dict extracts the password even when it appears outside the DSN.
    result = redact("driver echoed wikimind-dev-2026")
    assert "wikimind-dev-2026" not in result
    assert result == "driver echoed ***"


def test_settings_repr_redacts_keyword_value_dsn() -> None:
    settings = Settings(db_dsn="host=localhost dbname=wiki password=hunter2")
    rendered = repr(settings)
    assert "hunter2" not in rendered
    assert "password=***" in rendered


def test_load_dotenv_honours_env_file_override(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("GEMINI_API_KEY=from-custom-file\n", encoding="utf-8")
    monkeypatch.setenv("WIKIMIND_ENV_FILE", str(env_file))
    monkeypatch.setenv("GEMINI_API_KEY", "")

    assert load_dotenv() == env_file
    assert os.environ["GEMINI_API_KEY"] == "from-custom-file"


def test_load_dotenv_strips_comment_tail(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("WIKIMIND_MAX_OUTPUT_TOKENS=8192 # cap\n", encoding="utf-8")
    monkeypatch.setenv("WIKIMIND_MAX_OUTPUT_TOKENS", "")

    assert load_dotenv(env_file) == env_file
    assert os.environ["WIKIMIND_MAX_OUTPUT_TOKENS"] == "8192"


def test_dsn_from_argv_reads_both_option_forms() -> None:
    from wikimind.config import dsn_from_argv

    assert dsn_from_argv(["wikimind", "db", "check", "--dsn", "first"]) == "first"
    assert dsn_from_argv(["wikimind", "db", "check", "--dsn=second"]) == "second"
    assert dsn_from_argv(["wikimind", "ask", "a question?"]) is None
    assert dsn_from_argv(["wikimind", "--dsn", "first", "db", "--dsn", "last"]) == "last"
    assert dsn_from_argv(["wikimind", "db", "--dsn"]) is None


def test_parse_env_value_edge_cases() -> None:
    from wikimind.envfile import parse_env_value

    assert parse_env_value("plain") == "plain"
    assert parse_env_value("'don't stop'") == "don't stop"
    assert parse_env_value('"a\\"b"') == 'a\\"b'
    assert parse_env_value("value # comment") == "value"
    assert parse_env_value('"value # kept"') == "value # kept"
    assert parse_env_value(" # comment") == ""


def test_load_dotenv_override_forces_file_values(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")

    assert load_dotenv(env_file, override=True) == env_file
    assert os.environ["GEMINI_API_KEY"] == "from-file"


def test_redact_masks_known_password_with_delimiter_characters(monkeypatch) -> None:
    monkeypatch.setenv("WIKIMIND_DB", "host=localhost password='abc,def' dbname=wiki")
    result = redact("password=abc,def")
    assert ",def" not in result


def test_redact_keeps_json_valid_for_escaped_quote_password() -> None:
    import json

    result = redact('{"password": "hu\\"nter2"}')
    assert "nter2" not in result
    assert json.loads(result) == {"password": "***"}


def test_channel_id_contract() -> None:
    expected = hashlib.sha256(f"paragraph{CHANNEL_ID_SEPARATOR}Hello world".encode()).hexdigest()
    assert channel_id("paragraph", "Hello world") == expected
    assert len(expected) == 64


def test_with_dbname_preserves_connection_parameters() -> None:
    dsn = with_dbname("postgresql://alice:pw@localhost:5432/first", "second")
    params = conninfo_to_dict(dsn)
    assert params["dbname"] == "second"
    assert params["user"] == "alice"
    assert params["host"] == "localhost"
