"""The single ``.env`` loader shared by the config and model layers.

Precedence contract (see ``docs/contracts/llm-client.md`` §5):

* ``WIKIMIND_ENV_FILE`` selects the file; the default is ``.env`` in the
  current working directory.
* Non-empty process environment variables win over file entries.  Empty
  values count as unset.
* ``export KEY=VALUE`` is accepted, values may be single- or double-quoted,
  and unquoted `` # comment`` tails are stripped.
* Encoding is UTF-8 with an optional BOM.

Values are never logged.  ``wikimind.config.load_dotenv`` and
``wikimind.llm.secrets.load_dotenv`` are thin wrappers preserving their
historical return types (``Path | None`` and ``bool``).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_ENV_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")

DEFAULT_ENV_FILE = ".env"


def resolve_env_path(path: str | Path | None = None) -> Path:
    """Return the explicit path, ``WIKIMIND_ENV_FILE``, or ``.env``."""

    if path is not None:
        return Path(path)
    configured = os.environ.get("WIKIMIND_ENV_FILE")
    if configured:
        return Path(configured)
    return Path.cwd() / DEFAULT_ENV_FILE


def parse_env_value(raw: str) -> str:
    """Return one ``.env`` value with quotes and an unquoted comment tail removed."""

    value = raw.strip()
    if value[:1] in {"'", '"'}:
        quote = value[0]
        if len(value) >= 2 and value[-1] == quote:
            return value[1:-1]
        end = value.find(quote, 1)
        if end != -1:
            return value[1:end]
    if value.startswith("#"):
        return ""
    if " #" in value:
        value = value.split(" #", 1)[0]
    return value.rstrip()


def load_env_file(path: str | Path | None = None, *, override: bool = False) -> Path | None:
    """Load ``.env`` entries into ``os.environ`` and return the path used.

    Returns ``None`` when the file does not exist or cannot be read.  Existing
    non-empty variables win unless ``override`` is true.
    """

    env_path = resolve_env_path(path)
    if not env_path.is_file():
        return None
    try:
        text = env_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE.match(line)
        if match is None:
            continue
        name, raw_value = match.groups()
        if override or not os.environ.get(name):
            os.environ[name] = parse_env_value(raw_value)
    return env_path
