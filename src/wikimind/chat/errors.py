"""Chat-store errors (CRM-1 contract §b.1).

Store validation raises this family only — never raw psycopg errors.
"""

from __future__ import annotations


class ChatStoreError(Exception):
    """Base class; store validation raises this family."""


class ConversationNotFoundError(ChatStoreError):
    """Unknown OR cross-project OR archived-for-write conversation."""


class SummaryWatermarkError(ChatStoreError):
    """Summary watermark predicate violations (§b.3)."""


class EmptyMessageError(ChatStoreError):
    """Blank content rejected pre-write."""


class ProposalNotFoundError(ChatStoreError):
    """Unknown/cross-project proposal."""


class PromotionRefusedError(ChatStoreError):
    """Promotion gate refusals (§f.4 G2 no verified citations etc.)."""
