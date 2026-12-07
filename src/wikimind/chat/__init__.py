"""Conversational memory (CRM-1): append-only conversation store.

Conversations are memory-graph state (``PROJECT.md`` §7) — "what was
asked", never "what is known". The store is library-level only; HTTP/CLI
surfaces are later lanes.
"""

from wikimind.chat.errors import (
    ChatStoreError,
    ConversationNotFoundError,
    EmptyMessageError,
    PromotionRefusedError,
    ProposalNotFoundError,
    SummaryWatermarkError,
)
from wikimind.chat.store import (
    CARRY_OVER_MAX_CLAIMS,
    CONTEXT_CHAR_BUDGET,
    DEFAULT_CONTEXT_TURNS,
    MAX_CONTEXT_TURNS,
    MAX_USER_TEXT_CHARS,
    PER_TURN_CHAR_CAP,
    SUMMARY_CHAR_CAP,
    SUMMARY_TRIGGER_TURNS,
    ChatProposal,
    Conversation,
    ConversationBrief,
    ConversationContext,
    ConversationStore,
    Message,
    SqlConversationStore,
    StoredCitation,
)

__all__ = [
    "CARRY_OVER_MAX_CLAIMS",
    "CONTEXT_CHAR_BUDGET",
    "DEFAULT_CONTEXT_TURNS",
    "MAX_CONTEXT_TURNS",
    "MAX_USER_TEXT_CHARS",
    "PER_TURN_CHAR_CAP",
    "SUMMARY_CHAR_CAP",
    "SUMMARY_TRIGGER_TURNS",
    "ChatProposal",
    "ChatStoreError",
    "Conversation",
    "ConversationBrief",
    "ConversationContext",
    "ConversationNotFoundError",
    "ConversationStore",
    "EmptyMessageError",
    "Message",
    "PromotionRefusedError",
    "ProposalNotFoundError",
    "SqlConversationStore",
    "StoredCitation",
    "SummaryWatermarkError",
]
