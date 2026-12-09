"""Evaluation lane: RAG baseline arm and the paired V0 harness.

Only pure modules are imported here. Database and provider clients stay behind
function-level imports, so ``import wikimind.eval`` never needs a database, keys
or network access.
"""

from .baseline_answer import RAG_BASELINE_PROMPT, RAG_PROMPT_VERSION, RagAnswerPayload
from .baseline_retrieve import BM25Index, MMRReranker, reciprocal_rank_fusion, retrieve
from .chunking import ChannelText, Chunk, chunk_channels
from .metrics import (
    bootstrap_ci,
    grade_stored_answers,
    paired_interval,
    protocol_metrics,
    select_outcome_row,
)

__all__ = [
    "RAG_BASELINE_PROMPT",
    "RAG_PROMPT_VERSION",
    "BM25Index",
    "ChannelText",
    "Chunk",
    "MMRReranker",
    "RagAnswerPayload",
    "bootstrap_ci",
    "chunk_channels",
    "grade_stored_answers",
    "paired_interval",
    "protocol_metrics",
    "reciprocal_rank_fusion",
    "retrieve",
    "select_outcome_row",
]
