"""Secret loading and redaction for the model layer.

Keys are read from the process environment only.  A gitignored ``.env`` file
may be loaded into the environment by the CLI, but values are never logged,
printed, or included in exception messages.

Both the loader and the redactor are thin wrappers over single shared
implementations (:mod:`wikimind.envfile` and :func:`wikimind.config.redact`);
this module keeps the historical public names and the ``[REDACTED]`` marker
used by model-layer diagnostics.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..config import redact as _redact
from ..config import redact_secret as _redact_secret
from ..envfile import load_env_file

GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"


def get_key(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def gemini_api_key() -> str | None:
    return get_key(GEMINI_API_KEY_ENV)


def openrouter_api_key() -> str | None:
    return get_key(OPENROUTER_API_KEY_ENV)


def require_key(name: str) -> str:
    value = get_key(name)
    if value is None:
        from .errors import MissingAPIKeyError

        raise MissingAPIKeyError(f"{name} is not set")
    return value


def load_dotenv(path: str | Path | None = None) -> bool:
    """Load ``KEY=VALUE`` pairs into os.environ without overriding.

    Returns True when a file was found and read.  Delegates to the single
    shared loader; ``WIKIMIND_ENV_FILE`` selects the file and non-empty
    environment values win.  Values are never logged.
    """

    return load_env_file(path) is not None


def redact(text: str, secrets: list[str] | None = None) -> str:
    """Replace known secret values and common key shapes in ``text``."""

    return _redact(text, secrets, mask="[REDACTED]")


def redact_secret(value: object, *, keep: int = 4) -> str:
    """Redact an opaque secret, retaining only a short suffix for debugging."""

    return _redact_secret(value, keep=keep)


def redact_secrets(text: str, extra: list[str] | None = None) -> str:
    """Redact known key values and API-key-shaped substrings."""

    return redact(text, extra)
