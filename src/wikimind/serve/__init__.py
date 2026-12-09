"""Read-only query surface over a compiled wiki (``serve/``).

The library entry points are project-scoped pure reads; the CLI mounts them
as ``wikimind read ...``.  See ``docs/serve/README.md`` for the read model.
"""

from __future__ import annotations

from .api import (
    DEFAULT_PAGE_LIMIT,
    DEFAULT_TOP_CLAIMS,
    DESCRIPTION_MAX_CHARS,
    MAX_PAGE_LIMIT,
    NODE_TYPES,
    SNIPPET_MAX_CHARS,
    claim_detail,
    derive_description,
    derive_title,
    list_nodes,
    node_card,
    node_page,
    project_overview,
    resolve_project,
    trust_tier,
)
from .errors import InvalidRequestError, NotFoundError, ServeError
from .models import (
    ClaimDetail,
    EdgeRecord,
    NodeCard,
    NodePage,
    NodeSummary,
    Page,
    PageClaim,
    ProjectOverview,
    SourceDocumentRef,
    TopClaim,
)
from .okf import OKF_SPEC_VERSION, export_node_okf

__all__ = [
    "DEFAULT_PAGE_LIMIT",
    "DEFAULT_TOP_CLAIMS",
    "DESCRIPTION_MAX_CHARS",
    "MAX_PAGE_LIMIT",
    "NODE_TYPES",
    "OKF_SPEC_VERSION",
    "SNIPPET_MAX_CHARS",
    "ClaimDetail",
    "EdgeRecord",
    "InvalidRequestError",
    "NodeCard",
    "NodePage",
    "NodeSummary",
    "NotFoundError",
    "Page",
    "PageClaim",
    "ProjectOverview",
    "ServeError",
    "SourceDocumentRef",
    "TopClaim",
    "claim_detail",
    "derive_description",
    "derive_title",
    "export_node_okf",
    "list_nodes",
    "node_card",
    "node_page",
    "project_overview",
    "resolve_project",
    "trust_tier",
]
