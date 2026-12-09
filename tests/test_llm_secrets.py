from __future__ import annotations

import logging
import os

import pytest

from wikimind.llm.errors import GeminiError
from wikimind.llm.secrets import (
    GEMINI_API_KEY_ENV,
    OPENROUTER_API_KEY_ENV,
    get_key,
    load_dotenv,
    redact,
    redact_secrets,
    require_key,
)


def test_redact_exact_secret() -> None:
    assert redact("prefix sentinel-secret suffix", ["sentinel-secret"]) == (
        "prefix [REDACTED] suffix"
    )


def test_redact_google_key_shape() -> None:
    key = "AIza" + "A" * 30
    assert key not in redact(f"key={key}")


def test_redact_openrouter_key_shape() -> None:
    key = "sk-or-v1-" + "b" * 32
    assert key not in redact(f"key={key}")


def test_redact_bearer_token() -> None:
    assert redact("Authorization: Bearer abc.def-123") == ("Authorization: Bearer [REDACTED]")
    assert redact("Bearer abc+/def==") == "Bearer [REDACTED]"


def test_redact_bearer_inside_json_stays_valid() -> None:
    # The Bearer pattern must not swallow JSON string/structural characters.
    text = '{"meta": {"header": "Bearer abc123", "n": 1}}'
    redacted = redact(text)
    assert "abc123" not in redacted
    import json as _json

    assert _json.loads(redacted) == {"meta": {"header": "Bearer [REDACTED]", "n": 1}}


def test_redact_secrets_accepts_extra_values() -> None:
    assert redact_secrets("explicit-sentinel", ["explicit-sentinel"]) == ("[REDACTED]")


def test_redact_secrets_uses_environment(monkeypatch) -> None:
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "gemini-sentinel-123")
    monkeypatch.setenv(OPENROUTER_API_KEY_ENV, "openrouter-sentinel-456")
    text = "gemini-sentinel-123 and openrouter-sentinel-456"
    redacted = redact_secrets(text)
    assert "gemini-sentinel-123" not in redacted
    assert "openrouter-sentinel-456" not in redacted


def test_get_key_and_require_key(monkeypatch) -> None:
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "  key-value  ")
    assert get_key(GEMINI_API_KEY_ENV) == "key-value"
    assert require_key(GEMINI_API_KEY_ENV) == "key-value"

    monkeypatch.delenv(OPENROUTER_API_KEY_ENV, raising=False)
    assert get_key(OPENROUTER_API_KEY_ENV) is None
    with pytest.raises(Exception, match="OPENROUTER_API_KEY"):
        require_key(OPENROUTER_API_KEY_ENV)


def test_load_dotenv_does_not_override(monkeypatch, tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n"
        "GEMINI_API_KEY=dotenv-gemini\n"
        "OPENROUTER_API_KEY='dotenv-openrouter'\n"
        "IGNORED LINE\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "already-set")
    monkeypatch.delenv(OPENROUTER_API_KEY_ENV, raising=False)

    assert load_dotenv(env_file) is True
    assert os.environ[GEMINI_API_KEY_ENV] == "already-set"
    assert os.environ[OPENROUTER_API_KEY_ENV] == "dotenv-openrouter"


def test_load_dotenv_missing_file(tmp_path) -> None:
    assert load_dotenv(tmp_path / "missing.env") is False


def test_load_dotenv_handles_bom_empty_env_and_inline_comments(monkeypatch, tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\ufeffGEMINI_API_KEY=dotenv-gemini # comment\nOPENROUTER_API_KEY=dotenv-openrouter\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "")
    monkeypatch.delenv(OPENROUTER_API_KEY_ENV, raising=False)

    assert load_dotenv(env_file) is True
    assert os.environ[GEMINI_API_KEY_ENV] == "dotenv-gemini"
    assert os.environ[OPENROUTER_API_KEY_ENV] == "dotenv-openrouter"


def test_load_dotenv_honours_wikimind_env_file(monkeypatch, tmp_path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("GEMINI_API_KEY=custom\n", encoding="utf-8")
    monkeypatch.setenv("WIKIMIND_ENV_FILE", str(env_file))
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "")

    assert load_dotenv() is True
    assert os.environ[GEMINI_API_KEY_ENV] == "custom"


def test_public_loaders_share_one_parser(monkeypatch, tmp_path) -> None:
    from wikimind.config import load_dotenv as config_load_dotenv

    first = tmp_path / "first.env"
    first.write_text('export GEMINI_API_KEY="quoted # kept"\n', encoding="utf-8")
    second = tmp_path / "second.env"
    second.write_text("OPENROUTER_API_KEY=bare # dropped\n", encoding="utf-8")
    monkeypatch.setenv(GEMINI_API_KEY_ENV, "")
    monkeypatch.setenv(OPENROUTER_API_KEY_ENV, "")

    # Each wrapper actually parses its own file (no earlier call pre-fills both).
    assert load_dotenv(first) is True
    assert os.environ[GEMINI_API_KEY_ENV] == "quoted # kept"

    assert config_load_dotenv(second) == second
    assert os.environ[OPENROUTER_API_KEY_ENV] == "bare"


def test_redact_masks_dsn_password_through_the_shared_implementation() -> None:
    result = redact("postgresql://alice:hunter2@localhost:5432/wiki")
    assert "hunter2" not in result
    assert "alice:[REDACTED]@localhost" in result


def test_redact_secret_keeps_short_suffix() -> None:
    from wikimind.llm.secrets import redact_secret

    assert redact_secret("abcdefgh", keep=4) == "***efgh"
    assert redact_secret(None) == ""


def test_redact_keeps_jsonl_cost_line_parseable() -> None:
    import json

    line = json.dumps({"call_site": "l1.password=SENTINEL", "meta": {"password": "SENTINEL2"}})
    redacted = redact_secrets(line)
    assert "SENTINEL" not in redacted
    assert json.loads(redacted) == {
        "call_site": "l1.password=[REDACTED]",
        "meta": {"password": "[REDACTED]"},
    }


def test_keys_never_appear_in_logs_or_raised_errors(monkeypatch, caplog) -> None:
    key = "AIza" + "L" * 30
    monkeypatch.setenv(GEMINI_API_KEY_ENV, key)
    caplog.set_level(logging.DEBUG)

    with caplog.at_level(logging.DEBUG), pytest.raises(GeminiError) as excinfo:
        raise GeminiError(f"provider rejected key {key}")

    assert key not in caplog.text
    assert key not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)
