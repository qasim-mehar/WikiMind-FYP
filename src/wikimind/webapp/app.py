"""FastAPI routes for the local interface prototype.

The app factory accepts an injected service, so TestClient tests never need a
database, API keys, or a network. Importing this module has no configuration
side effects: the real service is built lazily on the first request.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from ..chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from ..config import redact
from ..llm.errors import WikiMindLLMError
from ..qa.errors import QAError
from . import pages
from .config import WebConfigError
from .models import (
    ChatCitationView,
    ChatTurnView,
    ConversationView,
    CorpusClaim,
    CorpusNode,
    CorpusSnapshot,
    CreateConversationRequest,
    CreateProposalRequest,
    DecideProposalRequest,
    DocumentSummary,
    MessageView,
    PostMessageRequest,
    ProposalView,
)
from .service import WebService, build_service

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class AddRequest(BaseModel):
    """Either a named local file or uploaded bytes, never both."""

    path: str | None = None
    filename: str | None = None
    content_base64: str | None = None


class AskRequest(BaseModel):
    question: str = Field(default="", max_length=4000)


def _project(service: WebService) -> str:
    config = getattr(service, "config", None)
    return str(getattr(config, "project_ref", "")) if config is not None else ""


def _iso_z(value: datetime) -> str:
    """Render a tz-aware datetime as ISO8601-Z (contract §d wire format)."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _brief_json(view: ConversationView) -> dict[str, Any]:
    brief = view.brief
    return {
        "question": brief.question,
        "findings": list(brief.findings),
        "contradictions": list(brief.contradictions),
        "gaps": list(brief.gaps),
        "sources": list(brief.sources),
    }


def _conversation_json(view: ConversationView) -> dict[str, Any]:
    return {
        "id": view.id,
        "title": view.title,
        "status": view.status,
        "summary": view.summary,
        "summary_through_seq": view.summary_through_seq,
        "brief": _brief_json(view),
        "created_at": _iso_z(view.created_at),
        "updated_at": _iso_z(view.updated_at),
    }


def _citation_json(view: ChatCitationView) -> dict[str, Any]:
    return {
        "claim_id": view.claim_id,
        "ref": view.ref,
        "document_slug": view.document_slug,
        "node_status": view.node_status,
        "text": view.text,
        "document_title": view.document_title,
        "source_uri": view.source_uri,
    }


def _document_json(view: DocumentSummary) -> dict[str, Any]:
    """The Next.js ``WikiDocument`` shape (camelCase, contract-adjacent UI)."""

    return {
        "slug": view.slug,
        "title": view.title,
        "sourceUri": view.source_uri,
        "parser": view.parser,
        "sha256": view.sha256,
        "claims": view.claim_count,
        "status": "compiled",
        "addedAt": _iso_z(view.added_at) if view.added_at is not None else "",
    }


def _corpus_claim_json(view: CorpusClaim) -> dict[str, Any]:
    """The Next.js ``Claim`` shape.

    ``status``/``trust`` are display projections of the graph status only:
    the citation node's status is authoritative and is also sent verbatim
    as ``nodeStatus``. A derived trust tier (PROJECT.md §12) does not exist
    yet, so it is never claimed as high.
    """

    active = view.node_status == "active"
    return {
        "id": view.id,
        "ref": view.ref,
        "text": view.text,
        "quote": view.anchor_quote,
        "documentSlug": view.document_slug,
        "documentTitle": view.document_title,
        "sourceUri": view.source_uri,
        "status": "verified" if active else "needs-check",
        "trust": "medium" if active else "low",
        "nodeStatus": view.node_status,
    }


_NODE_TYPE_MAP = {
    "citation": "reference",
    "entity": "entity",
    "concept": "concept",
    "synthetic": "synthetic",
}


def _corpus_node_json(view: CorpusNode) -> dict[str, Any]:
    return {
        "id": view.id,
        "slug": view.slug,
        "title": view.title,
        "type": _NODE_TYPE_MAP.get(view.node_type, "reference"),
        "description": view.description,
        "documentSlugs": list(view.document_slugs),
        "edges": [{"to": to, "type": edge_type} for to, edge_type in view.edges],
    }


def _corpus_json(view: CorpusSnapshot) -> dict[str, Any]:
    return {
        "project": view.project,
        "mode": "engine",
        "documents": [_document_json(item) for item in view.documents],
        "claims": [_corpus_claim_json(item) for item in view.claims],
        "nodes": [_corpus_node_json(item) for item in view.nodes],
    }


def _message_json(view: MessageView) -> dict[str, Any]:
    return {
        "id": view.id,
        "conversation_id": view.conversation_id,
        "seq": view.seq,
        "role": view.role,
        "content": view.content,
        "turn_kind": view.turn_kind,
        "standalone_question": view.standalone_question,
        "tier": view.tier,
        "tier_label": view.tier_label,
        "sufficient": view.sufficient,
        "citations": [_citation_json(item) for item in view.citations],
        "created_at": _iso_z(view.created_at),
    }


def _turn_json(view: ChatTurnView) -> dict[str, Any]:
    return {
        "conversation_id": view.conversation_id,
        "user_message": _message_json(view.user_message),
        "assistant_message": _message_json(view.assistant_message),
        "answer": view.answer,
        "standalone_question": view.standalone_question,
        "tier": view.tier,
        "tier_label": view.tier_label,
        "sufficient": view.sufficient,
        "citations": [_citation_json(item) for item in view.citations],
        "unverified_removed": view.unverified_removed,
        "clarifying": view.clarifying,
        "shadow_cost_usd": view.shadow_cost_usd,
    }


def _proposal_json(view: ProposalView) -> dict[str, Any]:
    return {
        "id": view.id,
        "conversation_id": view.conversation_id,
        "kind": view.kind,
        "status": view.status,
        "payload": view.payload,
        "applied_node_id": view.applied_node_id,
        "created_at": _iso_z(view.created_at),
        "decided_at": _iso_z(view.decided_at) if view.decided_at is not None else None,
    }


def _uuid_or_none(value: str) -> UUID | None:
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None


def _error_response(exc: Exception) -> JSONResponse:
    """Map service failures to the frozen §d.1 shapes (400/404/409/502/503)."""

    # Not-found errors get generic boundary messages: store phrasing embeds
    # the server-resolved project UUID, which must not leak to clients.
    if isinstance(exc, ConversationNotFoundError):
        return JSONResponse({"error": "conversation not found"}, status_code=404)
    if isinstance(exc, ProposalNotFoundError):
        return JSONResponse({"error": "proposal not found"}, status_code=404)
    if isinstance(exc, PromotionRefusedError):
        status_code = 409
    elif isinstance(exc, SummaryWatermarkError):
        # A stale G1 watermark is a refusal (rebase failed), not a bad request.
        status_code = 409
    elif isinstance(exc, WebConfigError):
        status_code = 503
    elif isinstance(exc, (QAError, WikiMindLLMError)):
        status_code = 502
    elif isinstance(exc, ChatStoreError):
        status_code = 400
    else:
        status_code = 502
    message = redact(str(exc)) or exc.__class__.__name__
    return JSONResponse({"error": message}, status_code=status_code)


def _safe_html(service: WebService, action: Callable[[], str]) -> HTMLResponse:
    try:
        return HTMLResponse(action())
    except Exception as exc:  # noqa: BLE001 - a dev tool must never leak a DSN in a traceback
        return HTMLResponse(pages.error_page(redact(str(exc)), project=_project(service)))


def create_app(*, service: WebService | None = None) -> FastAPI:
    """Build the app. ``service=None`` wires the sandbox on first request."""

    app = FastAPI(title="WikiMind local interface", docs_url=None, redoc_url=None)
    app.state.service = service

    def svc() -> WebService:
        if app.state.service is None:
            app.state.service = build_service()
        return app.state.service

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Frozen §d.1: FastAPI's default 422 becomes a redacted 400.
        errors = exc.errors()
        message = str(errors[0].get("msg") or "invalid request") if errors else "invalid request"
        return JSONResponse({"error": redact(message)}, status_code=400)

    @app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        return _safe_html(
            svc(),
            lambda: pages.index_page(_project(svc()), len(svc().list_documents())),
        )

    @app.get("/documents", response_class=HTMLResponse)
    def documents() -> HTMLResponse:
        service = svc()
        return _safe_html(
            service,
            lambda: pages.documents_page(service.list_documents(), _project(service)),
        )

    @app.get("/add", response_class=HTMLResponse)
    def add_form() -> HTMLResponse:
        service = svc()
        config = getattr(service, "config", None)
        files = service.selectable_files()
        message = (
            ""
            if config is None or getattr(config, "live", False)
            else (
                "Real model calls are disabled. Set WIKIMIND_LIVE=1 before compiling; "
                "the pages remain browsable without it."
            )
        )
        return HTMLResponse(pages.add_page(files, project=_project(service), message=message))

    @app.post("/add")
    def add_start(payload: AddRequest) -> JSONResponse:
        service = svc()
        config = getattr(service, "config", None)
        upload_dir = Path(getattr(config, "upload_dir", "data/webapp/uploads"))
        upload_dir.mkdir(parents=True, exist_ok=True)

        try:
            if payload.path:
                candidate = Path(payload.path).expanduser().resolve()
                base = upload_dir.resolve()
                if not candidate.is_relative_to(base):
                    return JSONResponse(
                        {"error": "selected path is outside the upload directory"}, status_code=400
                    )
                if not candidate.is_file():
                    return JSONResponse({"error": "selected file does not exist"}, status_code=400)
                source = candidate
            elif payload.filename and payload.content_base64 is not None:
                name = Path(payload.filename).name
                if not name or name in {".", ".."}:
                    return JSONResponse({"error": "invalid filename"}, status_code=400)
                raw = base64.b64decode(payload.content_base64, validate=True)
                if not raw:
                    return JSONResponse({"error": "uploaded file is empty"}, status_code=400)
                if len(raw) > _MAX_UPLOAD_BYTES:
                    return JSONResponse({"error": "uploaded file exceeds 10 MiB"}, status_code=400)
                stem, suffix = Path(name).stem, Path(name).suffix
                safe = "".join(char for char in stem if char.isalnum() or char in "-_ ") or "source"
                source = upload_dir / f"{safe.strip()}-{uuid4().hex[:8]}{suffix}"
                source.write_bytes(raw)
                candidate = source.resolve()
            else:
                return JSONResponse(
                    {"error": "provide a local path or an uploaded file"}, status_code=400
                )

            job_id = service.start_ingest(candidate)
            return JSONResponse({"job_id": job_id})
        except (OSError, ValueError, binascii.Error, UnicodeDecodeError) as exc:
            return JSONResponse({"error": redact(str(exc))}, status_code=400)

    @app.get("/add/{job_id}/progress")
    def add_progress(job_id: str) -> JSONResponse:
        progress = svc().progress(job_id)
        if progress is None:
            return JSONResponse({"error": "unknown job"}, status_code=404)
        return JSONResponse(pages.progress_json(progress))

    @app.get("/add/{job_id}", response_class=HTMLResponse)
    def add_job(job_id: str) -> HTMLResponse:
        service = svc()
        progress = service.progress(job_id)
        if progress is None:
            return HTMLResponse(pages.error_page("unknown job"), status_code=404)
        return HTMLResponse(pages.job_page(progress, project=_project(service)))

    @app.post("/ask", response_class=HTMLResponse)
    def ask_submit(payload: AskRequest) -> HTMLResponse:
        service = svc()
        question = payload.question.strip()
        if not question:
            return HTMLResponse("<div class='notice'>Enter a question to search the wiki.</div>")
        return _safe_html(service, lambda: pages.ask_result_html(service.ask(question)))

    @app.get("/ask", response_class=HTMLResponse)
    def ask_form() -> HTMLResponse:
        return HTMLResponse(pages.ask_page(_project(svc())))

    # -- read-only JSON for the Next.js workspace --

    @app.get("/api/corpus")
    def api_corpus() -> JSONResponse:
        try:
            return JSONResponse(_corpus_json(svc().corpus()))
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.get("/api/documents")
    def api_documents() -> JSONResponse:
        service = svc()
        try:
            documents = service.list_documents()
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)
        return JSONResponse(
            {
                "project": _project(service),
                "documents": [_document_json(item) for item in documents],
            }
        )

    @app.get("/api/claims/{claim_id}")
    def api_claim(claim_id: str) -> JSONResponse:
        try:
            detail = svc().claim_detail(claim_id)
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)
        if detail is None:
            return JSONResponse({"error": "claim not found"}, status_code=404)
        return JSONResponse(
            {
                "claim_id": detail.claim_id,
                "ref": detail.ref,
                "text": detail.text,
                "anchor_quote": detail.anchor_quote,
                "document_slug": detail.document_slug,
                "document_title": detail.document_title,
                "source_uri": detail.source_uri,
                "status": detail.status,
            }
        )

    @app.get("/claims/{claim_id}", response_class=HTMLResponse)
    def claim(claim_id: str) -> HTMLResponse:
        service = svc()
        detail = service.claim_detail(claim_id)
        if detail is None:
            return HTMLResponse(
                pages.error_page("claim not found", project=_project(service)), status_code=404
            )
        return HTMLResponse(pages.claim_page(detail, project=_project(service)))

    # -- CRM-1 conversations (contract §d.1) --

    @app.post("/conversations", status_code=201)
    def create_conversation(
        payload: CreateConversationRequest | None = None,
    ) -> JSONResponse:
        title = payload.title.strip() if payload is not None and payload.title else ""
        if len(title) > 200:
            return JSONResponse({"error": "title must be at most 200 characters"}, status_code=400)
        try:
            view = svc().create_conversation(title=title)
            return JSONResponse(_conversation_json(view), status_code=201)
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.get("/conversations")
    def list_conversations(limit: int = 20, offset: int = 0) -> JSONResponse:
        try:
            result = svc().list_conversations(limit=limit, offset=offset)
            return JSONResponse(
                {
                    "conversations": [_conversation_json(item) for item in result.conversations],
                    "limit": result.limit,
                    "offset": result.offset,
                }
            )
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.get("/conversations/{conversation_id}")
    def get_conversation(
        conversation_id: str, after_seq: int = 0, limit: int = 200
    ) -> JSONResponse:
        cid = _uuid_or_none(conversation_id)
        if cid is None:
            return JSONResponse({"error": "conversation not found"}, status_code=404)
        try:
            result = svc().get_conversation(cid, after_seq=after_seq, limit=limit)
            if result is None:
                return JSONResponse({"error": "conversation not found"}, status_code=404)
            view, messages = result
            return JSONResponse(
                {
                    "conversation": _conversation_json(view),
                    "messages": [_message_json(item) for item in messages],
                }
            )
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.post("/conversations/{conversation_id}/messages", status_code=201)
    def post_message(conversation_id: str, payload: PostMessageRequest) -> JSONResponse:
        cid = _uuid_or_none(conversation_id)
        if cid is None:
            return JSONResponse({"error": "conversation not found"}, status_code=404)
        content = payload.content
        if not content.strip():
            return JSONResponse({"error": "content must not be empty"}, status_code=400)
        try:
            view = svc().post_message(cid, content)
            return JSONResponse(_turn_json(view), status_code=201)
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.post("/conversations/{conversation_id}/proposals", status_code=201)
    def create_proposal(conversation_id: str, payload: CreateProposalRequest) -> JSONResponse:
        if payload.kind not in ("summary", "synthesis"):
            return JSONResponse({"error": "kind must be 'summary' or 'synthesis'"}, status_code=400)
        cid = _uuid_or_none(conversation_id)
        if cid is None:
            return JSONResponse({"error": "conversation not found"}, status_code=404)
        try:
            view = svc().create_proposal(cid, payload.kind)
            return JSONResponse(_proposal_json(view), status_code=201)
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.get("/conversations/{conversation_id}/proposals")
    def list_proposals(conversation_id: str) -> JSONResponse:
        cid = _uuid_or_none(conversation_id)
        if cid is None:
            return JSONResponse({"error": "conversation not found"}, status_code=404)
        try:
            proposals = svc().list_proposals(cid)
            return JSONResponse({"proposals": [_proposal_json(item) for item in proposals]})
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    @app.post("/proposals/{proposal_id}/decide")
    def decide_proposal(proposal_id: str, payload: DecideProposalRequest) -> JSONResponse:
        if payload.decision not in ("applied", "rejected"):
            return JSONResponse(
                {"error": "decision must be 'applied' or 'rejected'"}, status_code=400
            )
        pid = _uuid_or_none(proposal_id)
        if pid is None:
            return JSONResponse({"error": "proposal not found"}, status_code=404)
        try:
            view = svc().decide_proposal(pid, payload.decision)
            return JSONResponse(_proposal_json(view))
        except Exception as exc:  # noqa: BLE001 - JSON routes must never leak a traceback
            return _error_response(exc)

    return app


app = create_app()
