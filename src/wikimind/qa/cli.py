"""CLI: ``wikimind ask "<question>"`` (terminal-only demo surface).

The root app in ``wikimind.cli`` mounts :func:`ask` as a top-level command,
alongside ``compile`` and ``index``. There is no web surface in Stage 1.

CRM-1 (contract §d.2) adds conversation continuity on the same surface:
``ask --conversation`` / ``--new-conversation``, the ``conversations``
sub-app (``list``/``show``) and the ``chat`` REPL — all over
:func:`wikimind.qa.chat.answer_turn`. One-shot ``ask`` without conversation
flags stays byte-compatible with the existing V4 contract.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
from psycopg import Error as PsycopgError
from psycopg.rows import dict_row

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
)
from wikimind.chat.promote import apply_proposal
from wikimind.chat.promote import decide_proposal as decide_chat_proposal
from wikimind.chat.store import (
    MAX_USER_TEXT_CHARS,
    ChatProposal,
    Conversation,
    Message,
    SqlConversationStore,
)
from wikimind.config import get_settings, redact
from wikimind.db.connection import connect
from wikimind.integrity.costs import build_meter
from wikimind.llm.cost import format_usd
from wikimind.llm.embedder import SentenceTransformerEmbedder
from wikimind.llm.errors import WikiMindLLMError
from wikimind.llm.gemini import GeminiClient
from wikimind.llm.judge import JudgeClient
from wikimind.llm.secrets import load_dotenv

from .chat import ChatCitation, ChatTurnResult, answer_turn, tier_label_for
from .entail import DEFAULT_SUPPORT_MAX_CLAIMS, SupportPolicy
from .errors import QAError
from .pipeline import (
    DEFAULT_CLAIM_CAP,
    DEFAULT_HOPS,
    DEFAULT_SEED_K,
    QA_BASE_DELAY,
    QA_MAX_ATTEMPTS,
    QA_TIMEOUT_S,
    AnswerResult,
    answer_question,
)
from .prompts import CALL_SITE_EMBED

DEFAULT_PROJECT = "v0-fixtures"
DsnOption = Annotated[
    str | None,
    typer.Option("--dsn", help="Postgres DSN; defaults to WIKIMIND_DB."),
]
CostsPathOption = Annotated[
    Path | None,
    typer.Option("--costs-path", help="JSONL cost ledger path (default: costs.jsonl)."),
]
ProjectOption = Annotated[
    str | None,
    typer.Option(
        "--project",
        "-p",
        help=f"Project to query (default: WIKIMIND_QA_PROJECT or {DEFAULT_PROJECT!r}).",
    ),
]
JsonOption = Annotated[
    bool,
    typer.Option("--json", help="Emit the verbatim V4 answer contract as JSON (no prose)."),
]
ConversationOption = Annotated[
    str | None,
    typer.Option("--conversation", help="Continue conversation <uuid> (CRM-1)."),
]
NewConversationOption = Annotated[
    bool,
    typer.Option("--new-conversation", help="Start a fresh conversation (CRM-1)."),
]
SupportOption = Annotated[
    SupportPolicy,
    typer.Option(
        "--verify-support",
        help="Claim-support check after citation verification: off, anchor, or judge.",
    ),
]
SupportMaxClaimsOption = Annotated[
    int,
    typer.Option(
        "--support-max-claims",
        help=f"Maximum metered judge checks per answer (default {DEFAULT_SUPPORT_MAX_CLAIMS}).",
        min=1,
    ),
]


def _fail(message: object, code: int = 1) -> None:
    typer.echo(f"error: {redact(str(message))}", err=True)
    raise typer.Exit(code)


def _resolve_project_ref(conn, ref: str):
    from ..compile.errors import CompileError
    from ..compile.graph import resolve_project

    try:
        return resolve_project(conn, ref)
    except CompileError as exc:
        _fail(str(exc), 2)


def _connect(dsn: str | None):
    resolved = dsn or get_settings().db_dsn
    if not resolved:
        _fail("no database DSN configured; set WIKIMIND_DB or pass --dsn", 2)
    return connect(resolved, row_factory=dict_row, autocommit=True)


def _print_json(result: AnswerResult) -> None:
    """The exact V4 contract — no diagnostics, no prose, no extra keys.

    ``citations[].claim_id`` is the canonical full UUID (Ruling 22) and
    ``document_slug`` is the slugified filename stem (Ruling 21), so the output
    pipes straight into ``integrity verify-answer`` with no shim.
    """

    typer.echo(
        json.dumps(
            {
                "answer": result.answer,
                "sufficient": result.sufficient,
                "citations": [
                    {"claim_id": citation.claim_id, "document_slug": citation.document_slug}
                    for citation in result.citations
                ],
            },
            ensure_ascii=False,
        )
    )


def _print_result(result: AnswerResult, question: str) -> None:
    typer.echo(f"question: {question}")
    typer.echo(f"answer:   {result.answer}")
    typer.echo(f"sufficient: {str(result.sufficient).lower()}")
    typer.echo("citations:")
    # Canonical citations carry full UUIDs; legacy/fake payloads may still use
    # short refs. Accept both so the human render stays informative and short.
    by_id = {str(claim.claim_id): claim for claim in result.claims}
    by_ref = {claim.ref: claim for claim in result.claims}
    if not result.citations:
        typer.echo("  (none)")
    for citation in result.citations:
        claim = by_id.get(citation.claim_id) or by_ref.get(citation.claim_id)
        ref = claim.ref if claim is not None else citation.claim_id
        suffix = f" — {claim.text}" if claim is not None else ""
        if claim is not None and claim.node_status != "active":
            suffix += f" [status: {claim.node_status}]"
        typer.echo(f"  [{ref}] {citation.document_slug}{suffix}")
    if result.unverified_removed:
        typer.echo(f"  {result.unverified_removed} unverified citation(s) removed")
    retrieval = (
        f"retrieval: {len(result.seeds)} seeds, {len(result.claims)}/{result.claim_cap} claims"
    )
    if result.truncated:
        retrieval += " (capped)"
    typer.echo(retrieval)
    typer.echo(
        f"shadow:   {format_usd(result.shadow_cost_usd)} ({result.ledger_events} ledger events)"
    )
    typer.echo(f"wall:     {result.wall_time_s:.3f}s")


# --- CRM-1 conversation surface (§d.2) -----------------------------------------
#
# Diagnostics and prompts always go to stderr; stdout carries only the
# specified payload (human turn render / one-line JSON / list / transcript).


def _parse_conversation_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except (ValueError, TypeError, AttributeError):
        _fail(f"invalid conversation id: {raw!r}", 2)
    raise AssertionError("unreachable")  # pragma: no cover - _fail always raises


def _validate_user_text(text: str) -> None:
    """CLI hard limit (§f ``MAX_USER_TEXT_CHARS``); usage errors exit 2."""

    if not text.strip():
        _fail("question must not be empty", 2)
    if len(text) > MAX_USER_TEXT_CHARS:
        _fail(f"question exceeds {MAX_USER_TEXT_CHARS} characters", 2)


def _connect_or_fail(dsn: str | None):
    try:
        return _connect(dsn)
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 2)
        raise AssertionError("unreachable")  # pragma: no cover


def _resolved_project(conn, project_ref: str | None):
    resolved = project_ref or os.environ.get("WIKIMIND_QA_PROJECT") or DEFAULT_PROJECT
    return _resolve_project_ref(conn, resolved)


def _build_chat_runtime(conn, *, dsn: str | None, costs_path: Path | None):
    """Shared meter/embedder/drafter/store wiring for conversation commands.

    The store and ``answer_turn`` MUST share the same connection object
    (§b.3 connection contract); ``_connect`` already yields the production
    ``dict_row`` + ``autocommit=True`` shape.
    """

    resolved_dsn = dsn or get_settings().db_dsn
    meter = build_meter(costs_path, dsn=resolved_dsn)
    embedder = SentenceTransformerEmbedder(meter=meter, call_site=CALL_SITE_EMBED)
    drafter = GeminiClient(
        meter=meter,
        temperature=0.0,
        base_delay=QA_BASE_DELAY,
        timeout=QA_TIMEOUT_S,
    )
    store = SqlConversationStore(conn)
    return store, embedder, drafter, meter


def _support_judge(policy: SupportPolicy, meter) -> JudgeClient | None:
    """The pinned non-Gemini judge, only when the support policy needs it."""

    if policy is not SupportPolicy.JUDGE:
        return None
    return JudgeClient(
        meter=meter,
        temperature=0.0,
        base_delay=QA_BASE_DELAY,
        timeout=QA_TIMEOUT_S,
    )


def _require_active_conversation(store, project_id: UUID, conversation_id: UUID) -> Conversation:
    """Pre-turn gate: unknown/cross-project/archived ids fail before any LLM spend."""

    conversation = store.get_conversation(project_id, conversation_id)
    if conversation is None or conversation.status != "active":
        raise ConversationNotFoundError(f"conversation not found: {conversation_id}")
    return conversation


def _format_ts(value: datetime) -> str:
    """UTC ``%Y-%m-%dT%H:%M:%SZ`` render (§d.2); also the JSON ISO8601-Z form."""

    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


def _truncate_title(text: str) -> str:
    return text[:80] + "…" if len(text) > 80 else text


def _display_title(conversation: Conversation, first_user_content: str | None) -> str:
    """§d.2 display-title algorithm (shared with the web surface, P3)."""

    explicit = _truncate_title(_collapse_whitespace(conversation.title))
    if explicit:
        return explicit
    from_message = _truncate_title(_collapse_whitespace(first_user_content or ""))
    if from_message:
        return from_message
    return str(conversation.id)[:8]


def _row_value(row: object, key: str, index: int) -> object:
    return row[key] if isinstance(row, dict) else row[index]  # type: ignore[index]


def _first_user_contents(conn, project_id, conversation_ids: Sequence[UUID]) -> dict[UUID, str]:
    """First user message per conversation, for display titles."""

    if not conversation_ids:
        return {}
    rows = conn.execute(
        """
        SELECT DISTINCT ON (conversation_id) conversation_id, content FROM messages
        WHERE project_id = %s AND conversation_id = ANY(%s) AND role = 'user'
        ORDER BY conversation_id, seq ASC
        """,
        (project_id, list(conversation_ids)),
    ).fetchall()
    first: dict[UUID, str] = {}
    for row in rows:
        conversation_id = UUID(str(_row_value(row, "conversation_id", 0)))
        first.setdefault(conversation_id, str(_row_value(row, "content", 1)))
    return first


def _claim_texts(conn, project_id, citations: Sequence[ChatCitation]) -> dict[str, str]:
    """Claim texts for the human turn render; best-effort (turn already persisted)."""

    ids: list[UUID] = []
    for citation in citations:
        try:
            ids.append(UUID(str(citation.claim_id)))
        except (ValueError, TypeError, AttributeError):
            continue
    if not ids:
        return {}
    try:
        rows = conn.execute(
            "SELECT id, text FROM claims WHERE project_id = %s AND id = ANY(%s)",
            (project_id, ids),
        ).fetchall()
    except Exception:  # noqa: BLE001 - render must not fail after persistence
        return {}
    return {str(_row_value(row, "id", 0)): str(_row_value(row, "text", 1)) for row in rows}


def _conversation_list_lines(
    conversations: Iterable[Conversation],
    first_user_by_id: dict[UUID, str],
) -> list[str]:
    return [
        f"{conversation.id}  {_format_ts(conversation.updated_at)}  "
        f"{_display_title(conversation, first_user_by_id.get(conversation.id))}"
        for conversation in conversations
    ]


def _list_conversation_lines(store, conn, project_id: UUID, *, limit: int = 20) -> list[str]:
    conversations = store.list_conversations(project_id, limit=limit)
    first_users = _first_user_contents(conn, project_id, [c.id for c in conversations])
    return _conversation_list_lines(conversations, first_users)


def _print_chat_turn(result: ChatTurnResult, claim_texts: dict[str, str] | None = None) -> None:
    """Byte-frozen human turn render (§d.2)."""

    texts = claim_texts or {}
    typer.echo(f"answer:   {result.answer}")
    typer.echo(f"sufficient: {str(result.sufficient).lower()}")
    typer.echo(f"tier:     {result.tier} — {result.tier_label}")
    typer.echo("citations:")
    if not result.citations:
        typer.echo("  (none)")
    for citation in result.citations:
        text = texts.get(str(citation.claim_id))
        suffix = f" — {text}" if text else ""
        typer.echo(f"  [{citation.ref}] {citation.document_slug}{suffix}")
    if result.unverified_removed:
        typer.echo(f"  {result.unverified_removed} unverified citation(s) removed")
    typer.echo(
        f"shadow:   {format_usd(result.shadow_cost_usd)} ({result.ledger_events} ledger events)"
    )


def _message_wire(message: Message) -> dict:
    return {
        "id": str(message.id),
        "project_id": str(message.project_id),
        "conversation_id": str(message.conversation_id),
        "seq": message.seq,
        "role": message.role,
        "content": message.content,
        "turn_kind": message.turn_kind,
        "standalone_question": message.standalone_question,
        "tier": message.tier,
        "sufficient": message.sufficient,
        "citations": [
            {"claim_id": citation.claim_id, "document_slug": citation.document_slug}
            for citation in message.citations
        ],
        "created_at": _format_ts(message.created_at),
    }


def _chat_turn_wire(result: ChatTurnResult) -> dict:
    """§b ``ChatTurnResult`` wire encoding: no enrichment, no extra keys."""

    return {
        "conversation_id": str(result.conversation_id),
        "user_message": _message_wire(result.user_message),
        "assistant_message": _message_wire(result.assistant_message),
        "answer": result.answer,
        "standalone_question": result.standalone_question,
        "tier": result.tier,
        "tier_label": result.tier_label,
        "sufficient": result.sufficient,
        "citations": [
            {"claim_id": citation.claim_id, "document_slug": citation.document_slug}
            for citation in result.citations
        ],
        "unverified_removed": result.unverified_removed,
        "clarifying": result.clarifying,
        "shadow_cost_usd": result.shadow_cost_usd,
        "ledger_events": result.ledger_events,
    }


def _print_conversation_show(conversation: Conversation, messages: Sequence[Message]) -> None:
    # Build every line first: a corrupt tier raises before anything hits stdout.
    lines: list[str] = []
    if conversation.summary:
        lines.append(f"summary: {conversation.summary}")
    for message in messages:
        suffix = ""
        if message.role == "assistant" and message.tier:
            label = tier_label_for(message.tier, bool(message.sufficient), message.content)
            suffix = f" (tier: {message.tier} — {label})"
        lines.append(f"[{message.seq} {message.role}{suffix}] {message.content}")
    for line in lines:
        typer.echo(line)


def run_ask_conversation(
    question: str,
    *,
    project_ref: str | None,
    dsn: str | None,
    costs_path: Path | None,
    ann_k: int,
    hops: int,
    claim_cap: int,
    max_retries: int,
    as_json: bool = False,
    conversation_id: UUID | None = None,
    new_conversation: bool = False,
    support_policy: SupportPolicy = SupportPolicy.ANCHOR,
    support_max_claims: int = DEFAULT_SUPPORT_MAX_CLAIMS,
) -> int:
    """Conversation-mode ``ask`` (§d.2); returns the process exit code."""

    _validate_user_text(question)
    if conversation_id is None and not new_conversation:
        _fail("conversation mode requires --conversation or --new-conversation", 2)
    conn = _connect_or_fail(dsn)
    result: ChatTurnResult
    claim_texts: dict[str, str] = {}
    try:
        project = _resolved_project(conn, project_ref)
        store, embedder, drafter, meter = _build_chat_runtime(conn, dsn=dsn, costs_path=costs_path)
        support_judge = _support_judge(support_policy, meter)
        if new_conversation:
            created = store.create_conversation(project.id)
            conversation_id = created.id
            # First stderr line, exactly (stdout stays payload-only).
            typer.echo(f"conversation: {conversation_id}", err=True)
        else:
            assert conversation_id is not None
            _require_active_conversation(store, project.id, conversation_id)
        result = answer_turn(
            store,
            conn,
            project.id,
            conversation_id,
            question,
            embedder=embedder,
            drafter=drafter,
            meter=meter,
            ann_k=ann_k,
            fts_k=ann_k,
            hops=hops,
            claim_cap=claim_cap,
            max_retries=max_retries,
            support_policy=support_policy,
            support_max_claims=support_max_claims,
            support_judge=support_judge,
        )
        # Fetch display texts while the connection is still open (turn persisted).
        claim_texts = _claim_texts(conn, project.id, result.citations)
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError) as exc:
        _fail(exc, 2)
        return 2
    except (ChatStoreError, ValueError) as exc:
        _fail(exc, 2)
        return 2
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return 1
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return 1
    finally:
        conn.close()

    if as_json:
        typer.echo(json.dumps(_chat_turn_wire(result), ensure_ascii=False))
    else:
        _print_chat_turn(result, claim_texts)
    return 0


def _all_messages(store, project_id: UUID, conversation_id: UUID) -> list[Message]:
    messages: list[Message] = []
    after_seq = 0
    while True:
        batch = store.list_messages(project_id, conversation_id, after_seq=after_seq, limit=1000)
        if not batch:
            return messages
        messages.extend(batch)
        after_seq = batch[-1].seq


conversations_app = typer.Typer(
    help="Browse conversation transcripts (CRM-1 memory graph).",
    no_args_is_help=True,
)


@conversations_app.command("list")
def conversations_list(
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum conversations to list (default 20).", min=1),
    ] = 20,
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """List conversations newest-updated first: ``<uuid>  <updated_at>  <title>``."""

    _ = costs_path  # accepted for uniformity (§d.2); listing makes no model calls
    load_dotenv()
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        lines = _list_conversation_lines(store, conn, project_row.id, limit=limit)
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
    for line in lines:
        typer.echo(line)


@conversations_app.command("show")
def conversations_show(
    conversation_id: Annotated[str, typer.Argument(help="Conversation UUID to show.")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """Print one transcript: optional ``summary:`` header, then one line per message."""

    _ = costs_path  # accepted for uniformity (§d.2); showing makes no model calls
    load_dotenv()
    parsed = _parse_conversation_id(conversation_id)
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        conversation = store.get_conversation(project_row.id, parsed)
        if conversation is None:
            _fail(f"conversation not found: {parsed}", 2)
        messages = _all_messages(store, project_row.id, parsed)
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
        # _fail raised above; conversation/messages bound on the success path.
    _print_conversation_show(conversation, messages)  # type: ignore[possibly-undefined]


# --- CRM-1 proposal review surface (§f.4) --------------------------------------
#
# Mounted under ``conversations`` because the root mount list is frozen:
# ``wikimind conversations proposals <command>``.  Applying is the same
# writer-lock transaction as the library (``chat.promote.apply_proposal``);
# nothing here re-implements a revalidation rule.

proposals_app = typer.Typer(
    help="Review, apply or reject chat proposals (G1 summary / G2 synthesis).",
    no_args_is_help=True,
)


def _parse_proposal_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except (ValueError, TypeError, AttributeError):
        _fail(f"invalid proposal id: {raw!r}", 2)
    raise AssertionError("unreachable")  # pragma: no cover - _fail always raises


def _proposal_detail(proposal: ChatProposal) -> str:
    payload = proposal.payload if isinstance(proposal.payload, dict) else {}
    if proposal.kind == "summary":
        return f"through seq {payload.get('summary_through_seq')}"
    return _truncate_title(_collapse_whitespace(str(payload.get("title") or "")))


def _proposal_wire(proposal: ChatProposal) -> dict:
    """Same shape as the webapp ProposalView (contract §d.1 / §e)."""

    return {
        "id": str(proposal.id),
        "conversation_id": str(proposal.conversation_id),
        "kind": proposal.kind,
        "status": proposal.status,
        "payload": dict(proposal.payload) if isinstance(proposal.payload, dict) else {},
        "applied_node_id": (
            str(proposal.applied_node_id) if proposal.applied_node_id is not None else None
        ),
        "created_at": _format_ts(proposal.created_at),
        "decided_at": _format_ts(proposal.decided_at) if proposal.decided_at else None,
    }


def _print_proposal(proposal: ChatProposal) -> None:
    typer.echo(f"id:            {proposal.id}")
    typer.echo(f"conversation:  {proposal.conversation_id}")
    typer.echo(f"kind:          {proposal.kind}")
    typer.echo(f"status:        {proposal.status}")
    typer.echo(f"created_at:    {_format_ts(proposal.created_at)}")
    typer.echo(f"decided_at:    {_format_ts(proposal.decided_at) if proposal.decided_at else '-'}")
    typer.echo(f"applied_node:  {proposal.applied_node_id if proposal.applied_node_id else '-'}")
    typer.echo("payload:")
    payload = proposal.payload if isinstance(proposal.payload, dict) else {}
    for key in sorted(payload):
        typer.echo(f"  {key}: {payload[key]}")


@proposals_app.command("list")
def proposals_list(
    conversation_id: Annotated[str, typer.Argument(help="Conversation UUID.")],
    show_all: Annotated[
        bool,
        typer.Option("--all", help="Include applied, rejected and superseded proposals."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Emit the proposals as JSON.")] = False,
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """List a conversation's proposals (pending only unless ``--all``)."""

    _ = costs_path  # accepted for uniformity (§d.2); listing makes no model calls
    load_dotenv()
    conversation_uuid = _parse_conversation_id(conversation_id)
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        conversation = store.get_conversation(project_row.id, conversation_uuid)
        if conversation is None:
            _fail(f"conversation not found: {conversation_uuid}", 2)
        proposals = store.list_proposals(
            project_row.id, conversation_uuid, status=None if show_all else "pending"
        )
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
    if as_json:
        typer.echo(json.dumps({"proposals": [_proposal_wire(p) for p in proposals]}))
        return
    for proposal in proposals:
        typer.echo(
            f"{proposal.id}  {proposal.kind}  {proposal.status}  "
            f"{_format_ts(proposal.created_at)}  {_proposal_detail(proposal)}"
        )


@proposals_app.command("show")
def proposals_show(
    proposal_id: Annotated[str, typer.Argument(help="Proposal UUID.")],
    as_json: Annotated[bool, typer.Option("--json", help="Emit the proposal as JSON.")] = False,
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """Show one proposal: kind, payload, status and timestamps."""

    _ = costs_path  # accepted for uniformity (§d.2); showing makes no model calls
    load_dotenv()
    proposal_uuid = _parse_proposal_id(proposal_id)
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        proposal = store.get_proposal(project_row.id, proposal_uuid)
        if proposal is None:
            _fail(f"proposal not found: {proposal_uuid}", 2)
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
    if as_json:
        typer.echo(json.dumps(_proposal_wire(proposal)))  # type: ignore[possibly-undefined]
    else:
        _print_proposal(proposal)  # type: ignore[possibly-undefined]


@proposals_app.command("apply")
def proposals_apply(
    proposal_id: Annotated[str, typer.Argument(help="Proposal UUID to apply.")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """Apply a pending proposal (revalidated under the writer lock)."""

    _ = costs_path  # accepted for uniformity (§d.2); applying makes no model calls
    load_dotenv()
    proposal_uuid = _parse_proposal_id(proposal_id)
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        decided = apply_proposal(store, project_row.id, proposal_uuid)
        # The apply is committed; these are display reads only, so a failure
        # here must not turn a successful decision into a failed command.
        try:
            conversation = store.get_conversation(project_row.id, decided.conversation_id)
        except Exception:  # noqa: BLE001 - post-commit display is best-effort
            conversation = None
        try:
            node = conn.execute(
                "SELECT slug, node_type FROM nodes WHERE id = %s AND project_id = %s",
                (decided.applied_node_id, project_row.id),
            ).fetchone()
        except Exception:  # noqa: BLE001 - post-commit display is best-effort
            node = None
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
    typer.echo(f"applied: {decided.id}")
    typer.echo(f"kind:    {decided.kind}")
    if node is not None:
        typer.echo(f"node:    {decided.applied_node_id} ({_row_value(node, 'slug', 0)})")
    else:  # pragma: no cover - apply validated the node in its transaction
        typer.echo(f"node:    {decided.applied_node_id}")
    if decided.kind == "summary" and conversation is not None:
        typer.echo(f"summary_through_seq: {conversation.summary_through_seq}")
        typer.echo(f"summary: {conversation.summary or ''}")
    elif isinstance(decided.payload, dict):
        typer.echo(f"title:   {decided.payload.get('title') or ''}")


@proposals_app.command("reject")
def proposals_reject(
    proposal_id: Annotated[str, typer.Argument(help="Proposal UUID to reject.")],
    reason: Annotated[
        str | None,
        typer.Option("--reason", help="Free-text reason (echoed; chat_proposals has no column)."),
    ] = None,
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
) -> None:
    """Reject a pending proposal."""

    _ = costs_path  # accepted for uniformity (§d.2); rejecting makes no model calls
    load_dotenv()
    proposal_uuid = _parse_proposal_id(proposal_id)
    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store = SqlConversationStore(conn)
        decided = decide_chat_proposal(store, project_row.id, proposal_uuid, decision="rejected")
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
        return
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return
    finally:
        conn.close()
    typer.echo(f"rejected: {decided.id}")
    if reason:
        typer.echo(f"reason: {reason}")


conversations_app.add_typer(proposals_app, name="proposals")


def _chat_loop(
    conversation_id: UUID,
    *,
    read_line: Callable[[], str | None],
    run_turn: Callable[[UUID, str], ChatTurnResult],
    render_turn: Callable[[ChatTurnResult], None],
    make_new: Callable[[], UUID],
    list_lines: Callable[[], list[str]],
    open_conversation: Callable[[UUID], UUID],
) -> UUID:
    """REPL loop (§d.2): banner+prompt to stderr, turns to stdout, EOF exits 0.

    Each turn is fully persisted by ``answer_turn`` before the next prompt,
    so a crash between turns never leaves a half-written turn.
    """

    current_id = conversation_id
    typer.echo(f"conversation: {current_id}", err=True)
    while True:
        typer.echo("you> ", err=True, nl=False)
        try:
            raw = read_line()
        except KeyboardInterrupt:
            return current_id
        if raw is None:  # EOF (Ctrl-D)
            return current_id
        # Turn text is stored verbatim (minus the line terminator), matching
        # one-shot ask; command detection uses the stripped form.
        text = raw.rstrip("\r\n")
        line = text.strip()
        if not line:
            continue
        try:
            if line in {"/exit", "/quit"}:
                return current_id
            if line == "/new":
                current_id = make_new()
                typer.echo(f"conversation: {current_id}", err=True)
                continue
            if line == "/list":
                for entry in list_lines():
                    typer.echo(entry)
                continue
            if line == "/open" or line.startswith("/open "):
                parts = line.split()
                if len(parts) != 2:
                    typer.echo("error: usage: /open <uuid>", err=True)
                    continue
                try:
                    target = UUID(parts[1])
                except (ValueError, TypeError, AttributeError):
                    typer.echo(f"error: invalid conversation id: {parts[1]!r}", err=True)
                    continue
                current_id = open_conversation(target)
                typer.echo(f"conversation: {current_id}", err=True)
                continue
            if line.startswith("/"):
                typer.echo(f"error: unknown command: {line}", err=True)
                continue
            if len(text) > MAX_USER_TEXT_CHARS:
                typer.echo(f"error: message exceeds {MAX_USER_TEXT_CHARS} characters", err=True)
                continue
            result = run_turn(current_id, text)
        except KeyboardInterrupt:
            return current_id
        except Exception as exc:  # noqa: BLE001 - a failed turn must not kill the REPL
            typer.echo(f"error: {redact(str(exc))}", err=True)
            continue
        try:
            render_turn(result)
        except Exception as exc:  # noqa: BLE001 - turn persisted; keep the REPL alive
            typer.echo(f"error: {redact(str(exc))}", err=True)
    # pragma: no cover - loop only returns via /exit, /quit or EOF
    return current_id


def chat(
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
    conversation: ConversationOption = None,
    ann_k: Annotated[
        int,
        typer.Option(
            "--top-k",
            help=f"ANN/FTS seeds before citation filtering (default {DEFAULT_SEED_K}).",
            min=1,
        ),
    ] = DEFAULT_SEED_K,
    hops: Annotated[
        int,
        typer.Option(
            "--hops", help=f"Graph expansion depth (default {DEFAULT_HOPS}).", min=0, max=3
        ),
    ] = DEFAULT_HOPS,
    max_claims: Annotated[
        int,
        typer.Option("--max-claims", help=f"Claim cap (default {DEFAULT_CLAIM_CAP}).", min=1),
    ] = DEFAULT_CLAIM_CAP,
    max_attempts: Annotated[
        int,
        typer.Option(
            "--max-attempts",
            help=f"Drafter transport attempts on 503/timeout (default {QA_MAX_ATTEMPTS}).",
            min=1,
            max=QA_MAX_ATTEMPTS,
        ),
    ] = QA_MAX_ATTEMPTS,
    as_json: JsonOption = False,
    support: SupportOption = SupportPolicy.ANCHOR,
    support_max_claims: SupportMaxClaimsOption = DEFAULT_SUPPORT_MAX_CLAIMS,
) -> None:
    """Open a conversation REPL (bare ``chat`` starts a new conversation)."""

    load_dotenv()
    if as_json:
        _fail("--json is not supported on chat", 2)
    initial_id: UUID | None = None
    if conversation is not None:
        initial_id = _parse_conversation_id(conversation)

    conn = _connect_or_fail(dsn)
    try:
        project_row = _resolved_project(conn, project)
        store, embedder, drafter, meter = _build_chat_runtime(conn, dsn=dsn, costs_path=costs_path)
        support_judge = _support_judge(support, meter)
        if initial_id is None:
            initial_id = store.create_conversation(project_row.id).id
        else:
            _require_active_conversation(store, project_row.id, initial_id)

        def _run_turn(cid: UUID, text: str) -> ChatTurnResult:
            _require_active_conversation(store, project_row.id, cid)
            return answer_turn(
                store,
                conn,
                project_row.id,
                cid,
                text,
                embedder=embedder,
                drafter=drafter,
                meter=meter,
                ann_k=ann_k,
                fts_k=ann_k,
                hops=hops,
                claim_cap=max_claims,
                max_retries=max_attempts,
                support_policy=support,
                support_max_claims=support_max_claims,
                support_judge=support_judge,
            )

        def _render(result: ChatTurnResult) -> None:
            _print_chat_turn(result, _claim_texts(conn, project_row.id, result.citations))

        def _make_new() -> UUID:
            return store.create_conversation(project_row.id).id

        def _list_lines() -> list[str]:
            return _list_conversation_lines(store, conn, project_row.id)

        def _open(target: UUID) -> UUID:
            _require_active_conversation(store, project_row.id, target)
            return target

        def _read_line() -> str | None:
            raw = sys.stdin.readline()
            return raw if raw != "" else None

        _chat_loop(
            initial_id,
            read_line=_read_line,
            run_turn=_run_turn,
            render_turn=_render,
            make_new=_make_new,
            list_lines=_list_lines,
            open_conversation=_open,
        )
    except typer.Exit:
        raise
    except (ConversationNotFoundError, EmptyMessageError, ChatStoreError) as exc:
        _fail(exc, 2)
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
    finally:
        conn.close()


def run_ask(
    question: str,
    *,
    project_ref: str,
    dsn: str | None,
    costs_path: Path | None,
    ann_k: int,
    hops: int,
    claim_cap: int,
    max_retries: int,
    as_json: bool = False,
    conversation_id: UUID | None = None,
    new_conversation: bool = False,
    support_policy: SupportPolicy = SupportPolicy.ANCHOR,
    support_max_claims: int = DEFAULT_SUPPORT_MAX_CLAIMS,
) -> int:
    """Shared implementation; returns the process exit code."""

    if conversation_id is not None and new_conversation:
        _fail("--conversation and --new-conversation are mutually exclusive", 2)
    if conversation_id is not None or new_conversation:
        return run_ask_conversation(
            question,
            project_ref=project_ref,
            dsn=dsn,
            costs_path=costs_path,
            ann_k=ann_k,
            hops=hops,
            claim_cap=claim_cap,
            max_retries=max_retries,
            as_json=as_json,
            conversation_id=conversation_id,
            new_conversation=new_conversation,
            support_policy=support_policy,
            support_max_claims=support_max_claims,
        )

    resolved = dsn or get_settings().db_dsn
    try:
        conn = _connect(dsn)
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 2)
        return 2
    try:
        project = _resolve_project_ref(conn, project_ref)
        # R3: same sink factory as compile — WIKIMIND_COST_DB_MIRROR=1 opts into
        # MirroringCostSink; default behaviour stays JSONL-only.
        meter = build_meter(costs_path, dsn=resolved)
        embedder = SentenceTransformerEmbedder(meter=meter, call_site=CALL_SITE_EMBED)
        drafter = GeminiClient(
            meter=meter,
            temperature=0.0,
            base_delay=QA_BASE_DELAY,
            timeout=QA_TIMEOUT_S,
        )
        result = answer_question(
            conn,
            project.id,
            question,
            embedder=embedder,
            drafter=drafter,
            meter=meter,
            ann_k=ann_k,
            hops=hops,
            claim_cap=claim_cap,
            max_retries=max_retries,
            support_policy=support_policy,
            support_max_claims=support_max_claims,
            support_judge=_support_judge(support_policy, meter),
        )
    except typer.Exit:
        raise
    except (QAError, WikiMindLLMError, PsycopgError) as exc:
        _fail(exc, 1)
        return 1
    except Exception as exc:  # noqa: BLE001
        _fail(exc, 1)
        return 1
    finally:
        conn.close()

    if as_json:
        _print_json(result)
    else:
        _print_result(result, question)
    return 0


def ask(
    question: Annotated[str, typer.Argument(help="Question to answer from the compiled wiki.")],
    project: ProjectOption = None,
    dsn: DsnOption = None,
    costs_path: CostsPathOption = None,
    ann_k: Annotated[
        int,
        typer.Option(
            "--top-k",
            help=f"ANN/FTS seeds before citation filtering (default {DEFAULT_SEED_K}).",
            min=1,
        ),
    ] = DEFAULT_SEED_K,
    hops: Annotated[
        int,
        typer.Option(
            "--hops", help=f"Graph expansion depth (default {DEFAULT_HOPS}).", min=0, max=3
        ),
    ] = DEFAULT_HOPS,
    max_claims: Annotated[
        int,
        typer.Option("--max-claims", help=f"Claim cap (default {DEFAULT_CLAIM_CAP}).", min=1),
    ] = DEFAULT_CLAIM_CAP,
    max_attempts: Annotated[
        int,
        typer.Option(
            "--max-attempts",
            help=(
                f"Drafter transport attempts on 503/timeout (default {QA_MAX_ATTEMPTS}). "
                f"Worst case {QA_MAX_ATTEMPTS} transport x 2 validation attempts; "
                f"base delay {QA_BASE_DELAY}s, timeout {QA_TIMEOUT_S}s."
            ),
            min=1,
            max=QA_MAX_ATTEMPTS,
        ),
    ] = QA_MAX_ATTEMPTS,
    as_json: JsonOption = False,
    conversation: ConversationOption = None,
    new_conversation: NewConversationOption = False,
    support: SupportOption = SupportPolicy.ANCHOR,
    support_max_claims: SupportMaxClaimsOption = DEFAULT_SUPPORT_MAX_CLAIMS,
) -> None:
    """Answer a question by traversing the knowledge graph and reading its claims."""

    load_dotenv()
    if conversation is not None and new_conversation:
        _fail("--conversation and --new-conversation are mutually exclusive", 2)
    conversation_id = _parse_conversation_id(conversation) if conversation is not None else None
    resolved_project = project or os.environ.get("WIKIMIND_QA_PROJECT") or DEFAULT_PROJECT
    raise typer.Exit(
        run_ask(
            question,
            project_ref=resolved_project,
            dsn=dsn,
            costs_path=costs_path,
            ann_k=ann_k,
            hops=hops,
            claim_cap=max_claims,
            max_retries=max_attempts,
            as_json=as_json,
            conversation_id=conversation_id,
            new_conversation=new_conversation,
            support_policy=support,
            support_max_claims=support_max_claims,
        )
    )


def main() -> None:
    """Run the QA command standalone."""

    typer.run(ask)


if __name__ == "__main__":
    main()
