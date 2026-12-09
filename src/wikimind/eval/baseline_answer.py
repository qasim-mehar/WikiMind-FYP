"""Answering for the RAG baseline arm (Arm A) with a pinned prompt.

The prompt is a pinned artifact of the evaluation package, never of
``qa/prompts.py``: any change -- including whitespace -- requires a governance
instruction and a digest update in the eval tests.

The baseline sees only raw-layer chunks: no compiled pages, no claim ledger,
and no WikiMind QA prompt ever enters this module.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from wikimind.llm.errors import ResponseFormatError
from wikimind.llm.protocols import Embedder, LLMClient

from .baseline_retrieve import (
    DEFAULT_CONTEXT_CHARS,
    DEFAULT_FINAL_K,
    DEFAULT_FUSION_K,
    DEFAULT_K_EACH,
    Reranker,
    RetrievalResult,
    retrieve,
)
from .chunking import Chunk

RAG_PROMPT_VERSION = "rag-baseline-v1"
# "qa." is an existing canonical prefix; cost.py is deliberately not edited.
CALL_SITE_RAG_ANSWER = "qa.rag_answer"
CALL_SITE_RAG_RERANK = "qa.rag_rerank"

RAG_BASELINE_PROMPT = """You are the answer composer for a retrieval-augmented question-answering system.
You receive one user question and a set of retrieved source passages (chunks)
from a document corpus. Each chunk has an identifier, the document it came
from, and its exact text.

Rules:
1. Answer using ONLY the provided chunks. Use no outside knowledge.
2. Every factual sentence in your answer must be supported by at least one
   provided chunk.
3. After each supported sentence, cite the supporting chunk identifiers in
   square brackets exactly as shown on the chunk, like
   [doc:attention#1a2b3c4d5e6f7081].
4. If the provided chunks conflict, present both sides and cite both.
   Never resolve a contradiction silently.
5. If the chunks do not contain enough information to answer, say so plainly
   and cite what is relevant. Never guess.
6. Return JSON only, no other text:
   {"answer": "<text with [doc:<slug>#<chunk_id>] citations>",
    "sufficient": <true|false>,
    "citations": [{"chunk_ref": "doc:<slug>#<chunk_id>", "document_slug": "<slug>"}]}"""

_REF = r"doc:[^\[\]\s#]+#[0-9a-f]{16}"
_BRACKET_REF = re.compile(rf"\[({_REF})\]")
_QUOTED = re.compile(r'"([^"\n]{4,})"')
_TYPOGRAPHIC_QUOTED = re.compile(r"\u201c([^\u201d\n]{4,})\u201d")


class UnmeteredCallError(RuntimeError):
    """A model call that emitted no cost event: refused by design."""


class RagCitation(BaseModel):
    """One baseline citation: a chunk reference and its document slug."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    chunk_ref: str = Field(min_length=1)
    document_slug: str = Field(min_length=1)


class RagAnswerPayload(BaseModel):
    """The exact JSON shape the baseline answer composer must return."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    answer: str = Field(min_length=1)
    sufficient: bool
    citations: list[RagCitation] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RagVerification:
    """Deterministic citation checks for one baseline answer."""

    citations: tuple[RagCitation, ...]
    problems: tuple[str, ...]
    quoted_spans: int
    quoted_spans_supported: int

    @property
    def verified(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, object]:
        return {
            "verified": self.verified,
            "problems": list(self.problems),
            "quoted_spans": self.quoted_spans,
            "quoted_spans_supported": self.quoted_spans_supported,
            "citations": [citation.model_dump() for citation in self.citations],
        }


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def _normalize(text: str) -> str:
    return " ".join(text.split())


def build_rag_user_message(question: str, chunks: Sequence[Chunk]) -> str:
    """Render the question and the untrusted chunk block appended to the prompt."""

    parts = [
        "<question>",
        _escape(question),
        "</question>",
        "",
        '<untrusted source="retrieved-chunks">',
    ]
    for chunk in chunks:
        parts.append(
            f'<chunk id="{_escape(chunk.ref)}" document="{_escape(chunk.document_slug)}" '
            f'channel="{_escape(chunk.channel_id)}">{_escape(chunk.text)}</chunk>'
        )
    parts.extend(
        [
            "</untrusted>",
            "",
            "Answer using only the chunks in the untrusted block above. Return JSON only.",
        ]
    )
    return "\n".join(parts)


def quoted_spans(answer: str) -> list[str]:
    """Quoted spans in the answer, straight and typographic quotes."""

    spans = [match.group(1) for match in _QUOTED.finditer(answer)]
    spans.extend(match.group(1) for match in _TYPOGRAPHIC_QUOTED.finditer(answer))
    return [span for span in spans if span.strip()]


def validate_rag_citations(payload: RagAnswerPayload, provided: Sequence[Chunk]) -> RagVerification:
    """Check cited chunks exist, slugs agree, and quoted spans come from them.

    A cited chunk is valid when it was actually supplied to the model. A
    quoted span is valid when it is a whitespace-normalized substring of at
    least one *cited* chunk's text. Problems never raise: they are recorded so
    the M3a rate stays measurable.
    """

    by_ref = {chunk.ref: chunk for chunk in provided}
    problems: list[str] = []
    resolved: list[RagCitation] = []
    seen: set[str] = set()
    for citation in payload.citations:
        ref = citation.chunk_ref.strip()
        chunk = by_ref.get(ref)
        if chunk is None:
            problems.append(f"unresolved chunk ref {ref}")
            continue
        if citation.document_slug != chunk.document_slug:
            problems.append(
                f"slug mismatch {ref}: shown {citation.document_slug}, stored {chunk.document_slug}"
            )
        if ref not in seen:
            seen.add(ref)
            resolved.append(RagCitation(chunk_ref=ref, document_slug=chunk.document_slug))

    for ref in _BRACKET_REF.findall(payload.answer):
        if ref not in by_ref:
            problems.append(f"unresolved prose ref {ref}")
        elif ref not in seen:
            seen.add(ref)
            chunk = by_ref[ref]
            resolved.append(RagCitation(chunk_ref=ref, document_slug=chunk.document_slug))

    cited_text = [_normalize(by_ref[ref].text) for ref in seen if ref in by_ref]
    spans = quoted_spans(payload.answer)
    supported = 0
    for span in spans:
        needle = _normalize(span)
        if any(needle in passage for passage in cited_text):
            supported += 1
        else:
            problems.append(f"quoted span not found in cited chunks: {span[:80]!r}")

    return RagVerification(
        citations=tuple(resolved),
        problems=tuple(problems),
        quoted_spans=len(spans),
        quoted_spans_supported=supported,
    )


def _compose(
    drafter: LLMClient,
    user_message: str,
    *,
    meter: object,
    max_retries: int = 3,
) -> RagAnswerPayload:
    """One drafter call plus at most one schema-validation retry.

    Every attempt must emit a cost event: an unmetered client is a bug, not a
    zero-cost call, so it raises instead of silently escaping the ledger.
    """

    current = user_message
    last_error: Exception | None = None
    for _ in range(2):
        events_before = len(meter.events)  # type: ignore[attr-defined]
        try:
            result = drafter.complete(
                system=RAG_BASELINE_PROMPT,
                user=current,
                response_schema=RagAnswerPayload,
                call_site=CALL_SITE_RAG_ANSWER,
                max_retries=max_retries,
                meta={"arm": "rag", "prompt_version": RAG_PROMPT_VERSION},
            )
        except ResponseFormatError as exc:
            last_error = exc
            current = user_message + (
                "\n\nYour previous response did not match the required JSON shape. "
                "Return only the required JSON object."
            )
            continue
        if len(meter.events) == events_before:  # type: ignore[attr-defined]
            raise UnmeteredCallError("the drafter call emitted no cost event")
        try:
            return RagAnswerPayload.model_validate(result.json)
        except ValidationError as exc:
            last_error = exc
            current = user_message + (
                "\n\nYour previous response did not match the required JSON shape. "
                "Return only the required JSON object."
            )
    raise ValueError(f"the drafter did not return a valid baseline answer: {last_error}")


@dataclass(frozen=True, slots=True)
class BaselineAnswerResult:
    question: str
    answer: str
    sufficient: bool
    payload: RagAnswerPayload
    verification: RagVerification
    retrieval: RetrievalResult
    shadow_cost_usd: float
    ledger_events: int
    wall_time_s: float


def answer_with_baseline(
    question: str,
    chunks: Sequence[Chunk],
    *,
    drafter: LLMClient,
    embedder: Embedder,
    meter: object,
    vectors: Mapping[str, Sequence[float]] | None = None,
    k_each: int = DEFAULT_K_EACH,
    fusion_k: int = DEFAULT_FUSION_K,
    reranker: Reranker | None = None,
    final_k: int = DEFAULT_FINAL_K,
    char_budget: int = DEFAULT_CONTEXT_CHARS,
    max_retries: int = 3,
) -> BaselineAnswerResult:
    """Retrieve, answer, and validate one baseline answer.

    ``meter`` is the shared ``CostMeter``; every drafter and embedder call is
    metered by the injected clients themselves, and the per-answer delta is
    reported from it.
    """

    if not question.strip():
        raise ValueError("question must not be empty")
    if not hasattr(meter, "total_shadow_cost_usd"):
        raise TypeError("meter must be a CostMeter")
    started = time.perf_counter()
    before = meter.total_shadow_cost_usd  # type: ignore[attr-defined]
    events_before = len(meter.events)  # type: ignore[attr-defined]
    retrieval = retrieve(
        question,
        chunks,
        embedder=embedder,
        vectors=vectors,
        k_each=k_each,
        fusion_k=fusion_k,
        reranker=reranker,
        final_k=final_k,
        char_budget=char_budget,
    )
    user_message = build_rag_user_message(question, retrieval.chunks)
    payload = _compose(drafter, user_message, meter=meter, max_retries=max_retries)
    verification = validate_rag_citations(payload, retrieval.chunks)
    return BaselineAnswerResult(
        question=question,
        answer=payload.answer,
        sufficient=payload.sufficient,
        payload=payload,
        verification=verification,
        retrieval=retrieval,
        shadow_cost_usd=meter.total_shadow_cost_usd - before,  # type: ignore[attr-defined]
        ledger_events=len(meter.events) - events_before,  # type: ignore[attr-defined]
        wall_time_s=time.perf_counter() - started,
    )
