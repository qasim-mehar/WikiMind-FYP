"""Index lane: embedding store, incremental indexing, retrieval substrates.

Substrate only: QA-facing ranking/fusion policy and user-facing surfaces are
post-Gate-B scope.
"""

from __future__ import annotations

from .indexer import (
    DEFAULT_BATCH_SIZE,
    INDEX_CALL_SITE,
    IndexResult,
    ProjectRef,
    embedder_model_label,
    index_project,
    resolve_project,
)
from .retrieve import (
    DEFAULT_EXCLUDED_STATUSES,
    DEFAULT_RRF_K,
    NODE_STATUSES,
    AnnHit,
    FtsHit,
    FusionMode,
    GraphHit,
    HybridHits,
    RankedHit,
    ann_search,
    fulltext_search,
    hybrid_fetch,
    k_hop_expansion,
    rrf_fuse,
)
from .store import (
    format_vector,
    insert_embeddings,
    stored_version_ids,
    validate_query_vector,
)

__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_EXCLUDED_STATUSES",
    "DEFAULT_RRF_K",
    "INDEX_CALL_SITE",
    "NODE_STATUSES",
    "AnnHit",
    "FtsHit",
    "FusionMode",
    "GraphHit",
    "HybridHits",
    "IndexResult",
    "ProjectRef",
    "RankedHit",
    "ann_search",
    "embedder_model_label",
    "format_vector",
    "fulltext_search",
    "hybrid_fetch",
    "index_project",
    "insert_embeddings",
    "k_hop_expansion",
    "resolve_project",
    "rrf_fuse",
    "stored_version_ids",
    "validate_query_vector",
]
