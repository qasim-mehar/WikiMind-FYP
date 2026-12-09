"""Configuration loaded from the process environment and a local ``.env`` file."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict

from . import envfile

# Structural patterns mask credentials even when the value is not known to the
# process (for example a hand-built Settings or a DSN echoed by a driver).
_DSN_PASSWORD = re.compile(r"(?i)(postgres(?:ql)?://[^:/@\s]*:)([^@\s]+)(@)")
# The bare value stops at JSON string/structural characters so redacting a
# serialized JSON line can never swallow the rest of it; the quoted form keeps
# its delimiters (and understands escaped quotes) so the line stays valid JSON.
_KV_PASSWORD_QUOTED = re.compile(r"(?i)(\bpassword[\"']?\s*[:=]\s*)([\"'])((?:\\.|(?!\2).)*?)\2")
_KV_PASSWORD_BARE = re.compile(r"(?i)(\bpassword[\"']?\s*=\s*)([^\"'\s,}]+)")
_BEARER = re.compile(r"(?i)(bearer\s+)([^\s\"',}]+)")
_GOOGLE_KEY = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
_OPENROUTER_KEY = re.compile(r"sk-or-v1-[0-9A-Za-z_\-]{16,}")
_API_KEY_ASSIGNMENT = re.compile(r"(?i)(api[_-]?key[\"']?\s*[:=]\s*[\"']?)[^\"'\s,}]+")

# Redaction is value-based: the actual secret values known to this process are
# replaced wherever they appear, so key-name patterns cannot miss variants.
SECRET_ENV_KEYS = ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "WIKIMIND_DB", "PGPASSWORD")

# Values shorter than this are not worth replacing textually: they would
# mangle every diagnostic (and token counts in JSONL ledger lines).  DSN
# passwords stay structurally masked regardless of length.
MIN_SECRET_LENGTH = 4

DEFAULT_ENV_FILE = envfile.DEFAULT_ENV_FILE

# The DB cost mirror is opt-in with ``=1`` (see ``integrity.costs.build_meter``),
# and Ruling 15 pins the compiled corpus to this database.  An operator can
# easily point WIKIMIND_DB at the corpus for a read-only probe and forget that
# the mirror would append to cost_events there, so the entry layer refuses the
# combination unless explicitly overridden.
COST_MIRROR_ENV_VAR = "WIKIMIND_COST_DB_MIRROR"
PROTECTED_CORPUS_DATABASES = frozenset({"wikimind_live_l3"})


def cost_mirror_requested(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the cost_events mirror is armed (the same ``=1`` gate as the sink)."""

    env = os.environ if environ is None else environ
    return env.get(COST_MIRROR_ENV_VAR, "").strip() == "1"


def database_name_from_dsn(dsn: str) -> str:
    """Return only the dbname from a DSN; never log or return credentials."""

    try:
        return str(conninfo_to_dict(dsn).get("dbname", ""))
    except (ValueError, TypeError, psycopg.Error):
        return ""


def dsn_password(dsn: str | None) -> str | None:
    """Return the password embedded in ``dsn`` (URI or keyword/value), if any.

    ``conninfo_to_dict`` understands both DSN forms, so this covers
    ``postgresql://user:secret@host/db`` and ``host=... password=secret ...``.
    The result is a secret: never log it.
    """

    if not dsn:
        return None
    try:
        params = conninfo_to_dict(dsn)
    except (ValueError, TypeError, psycopg.Error):
        return None
    password = params.get("password")
    return str(password) if password else None


def protected_cost_mirror_database(dsn: str) -> str | None:
    """Return the protected corpus name when ``dsn`` targets it, else None."""

    name = database_name_from_dsn(dsn)
    return name if name in PROTECTED_CORPUS_DATABASES else None


def dsn_from_argv(argv: Iterable[str]) -> str | None:
    """Return the last ``--dsn`` value in raw argv, if any.

    The root CLI callback runs before subcommand options are parsed, so
    scanning argv is the only way an entry-layer guard can see the effective
    target.  Both ``--dsn VALUE`` and ``--dsn=VALUE`` are accepted.
    """

    args = [str(arg) for arg in argv]
    found: str | None = None
    for position, arg in enumerate(args):
        if arg == "--dsn":
            if position + 1 < len(args):
                found = args[position + 1]
        elif arg.startswith("--dsn="):
            found = arg.split("=", 1)[1]
    return found or None


def cost_mirror_guard_message(
    dsn: str | None = None,
    *,
    force: bool = False,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Refusal text when the cost mirror would write into the protected corpus.

    ``dsn`` is the *effective* target of the command about to run: an explicit
    ``--dsn`` must win over ``WIKIMIND_DB``.  When it is omitted the configured
    settings (or ``environ``) are used.  The caller owns printing and the exit
    code; this helper only decides.
    """

    if force:
        return None
    if environ is None:
        # get_settings() loads .env first: a mirror flag or DSN defined there
        # must be visible before the guard decides (the subcommands load it).
        configured_dsn = get_settings().db_dsn
        env: Mapping[str, str] = os.environ
    else:
        configured_dsn = environ.get("WIKIMIND_DB") or None
        env = environ
    if not cost_mirror_requested(env):
        return None
    effective = dsn or configured_dsn
    if not effective:
        return None
    protected = protected_cost_mirror_database(effective)
    if protected is None:
        return None
    return (
        f"WIKIMIND_COST_DB_MIRROR=1 would mirror cost events into the protected "
        f"corpus database {protected!r}; re-run with --force if intentional"
    )


def load_dotenv(path: str | Path | None = None, *, override: bool = False) -> Path | None:
    """Load ``.env`` entries into the process environment.

    Compatibility wrapper over :func:`wikimind.envfile.load_env_file`, the one
    loader shared with :mod:`wikimind.llm.secrets`.  ``WIKIMIND_ENV_FILE``
    selects the file; non-empty environment variables win unless ``override``
    is true; quoted values and `` # comment`` tails are handled.  Never logs
    values.
    """

    return envfile.load_env_file(path, override=override)


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings.  Its repr is redacted so it is safe to log."""

    db_dsn: str | None = None
    gemini_api_key: str | None = None
    openrouter_api_key: str | None = None
    grobid_url: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            db_dsn=os.environ.get("WIKIMIND_DB") or None,
            gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY") or None,
            grobid_url=os.environ.get("WIKIMIND_GROBID_URL") or None,
        )

    def __repr__(self) -> str:
        return (
            "Settings("
            f"db_dsn={redact(self.db_dsn)!r}, "
            f"gemini_api_key={redact_secret(self.gemini_api_key)!r}, "
            f"openrouter_api_key={redact_secret(self.openrouter_api_key)!r}, "
            f"grobid_url={redact(self.grobid_url)!r}"
            ")"
        )

    __str__ = __repr__


def get_settings(*, load_env: bool = True) -> Settings:
    """Return settings, loading ``.env`` first unless disabled."""

    if load_env:
        load_dotenv()
    return Settings.from_env()


def secret_values() -> tuple[str, ...]:
    """Return the secret values this process knows, longest first.

    Covers the API keys and the password embedded in the configured DSN
    (URI or keyword/value, extracted with ``conninfo_to_dict``).  Empty and
    unset values are skipped.  Never log the result.
    """

    values: set[str] = set()
    for key in SECRET_ENV_KEYS:
        raw = os.environ.get(key)
        if not raw:
            continue
        if key == "WIKIMIND_DB":
            password = dsn_password(raw)
            if password:
                values.add(password)
            continue
        values.add(raw)
    for name, raw in os.environ.items():
        if name.endswith("_API_KEY") and raw:
            values.add(raw)
    return tuple(sorted(values, key=len, reverse=True))


def redact(
    value: object,
    extra: Iterable[str] | None = None,
    *,
    mask: str = "***",
) -> str:
    """Redact credentials from a DSN, key material, or diagnostic text.

    This is the single implementation shared with
    :func:`wikimind.llm.secrets.redact` (which keeps its historical
    ``[REDACTED]`` marker).  DSN passwords are masked structurally in both URI
    and keyword/value form, then every known secret value is replaced, then
    key-shaped substrings.
    """

    if value is None:
        return ""
    text = str(value)

    values = list(secret_values())
    if extra is not None:
        extras = [extra] if isinstance(extra, str) else extra
        values.extend(str(item) for item in extras if item)
    known = sorted(
        {item for item in values if len(item) >= MIN_SECRET_LENGTH},
        key=len,
        reverse=True,
    )
    # Exact values first: a structural pattern can stop at a delimiter inside
    # the secret (comma, space, quote) and leave its tail visible.
    for secret in known:
        text = text.replace(secret, mask)

    text = _DSN_PASSWORD.sub(lambda match: f"{match.group(1)}{mask}{match.group(3)}", text)
    text = _KV_PASSWORD_QUOTED.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{mask}{match.group(2)}", text
    )
    text = _KV_PASSWORD_BARE.sub(lambda match: f"{match.group(1)}{mask}", text)
    text = _BEARER.sub(lambda match: f"{match.group(1)}{mask}", text)

    text = _GOOGLE_KEY.sub(lambda _match: mask, text)
    text = _OPENROUTER_KEY.sub(lambda _match: mask, text)
    text = _API_KEY_ASSIGNMENT.sub(lambda match: f"{match.group(1)}{mask}", text)
    return text


def redact_secret(value: object, *, keep: int = 4) -> str:
    """Redact an opaque secret, retaining only a short suffix for debugging."""

    if value is None:
        return ""
    if keep <= 0:
        return "***"
    text = str(value)
    if len(text) <= keep:
        return "***"
    return "***" + text[-keep:]
