"""User-message input blocks for the three pinned stage prompts.

The pinned prompts (``prompts.py``) are never edited; this module renders
only the input sections that follow each prompt's trailing "follows." line.
Channel text enters a prompt exclusively through the sanctioned Lane 1
helper (D4); candidate, neighborhood, and claim text are distilled data and
are wrapped in untrusted blocks with the same escaping (D8).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..parse.models import Channel, ChannelKind
from ..parse.prompt import channels_for_prompt
from .graph import NeighborhoodClaim
from .ids import normalize_claim_text
from .models import AnalyzedClaim

DEFAULT_CHANNEL_BUDGET = 60_000
# Distilled blocks are untrusted model output that can be arbitrarily long.
# Each block has an explicit character budget so one runaway stage response
# cannot blow up the next prompt; truncation is deterministic (prefix + a
# fixed marker) so prompts stay reproducible.
DEFAULT_CANDIDATE_BUDGET = 4_000
DEFAULT_NEIGHBORHOOD_BUDGET = 8_000
DEFAULT_CLAIM_BUDGET = 2_000
TRUNCATION_MARKER = "\n…[truncated]"


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _safe_prefix(text: str, length: int) -> str:
    """Cut at ``length`` without leaving half an XML entity (``&l``)."""

    kept = text[:length]
    amp = kept.rfind("&")
    if amp != -1 and ";" not in kept[amp:]:
        kept = kept[:amp]
    return kept


def _truncate(text: str, char_budget: int) -> str:
    """Deterministically cap ``text`` at ``char_budget`` characters.

    The budget is a hard cap on the returned string: the truncation marker is
    counted inside it, and the cut never splits an XML entity produced by
    ``_escape``.  A budget smaller than the marker keeps an entity-safe plain
    prefix; a non-positive budget yields the empty string.
    """

    if len(text) <= char_budget:
        return text
    if char_budget <= 0:
        return ""
    if char_budget <= len(TRUNCATION_MARKER):
        return _safe_prefix(text, char_budget)
    return _safe_prefix(text, char_budget - len(TRUNCATION_MARKER)) + TRUNCATION_MARKER


def passage_block(channel: Channel, char_budget: int = DEFAULT_CHANNEL_BUDGET) -> str:
    """The sanctioned tagged block for one channel unit."""

    return channels_for_prompt([channel], char_budget)


def channel_for_unit(unit: Any) -> Channel:
    """Rebuild a Lane 1 Channel from a persisted unit row."""

    return Channel(kind=ChannelKind(unit.kind), ordinal=unit.ordinal, text=unit.raw_text)


def candidate_block(candidate: AnalyzedClaim, char_budget: int = DEFAULT_CANDIDATE_BUDGET) -> str:
    lines = [
        f"claim_id_hint: {candidate.claim_id_hint}",
        f"text: {candidate.text}",
        f"support_quote: {candidate.support_quote}",
        f"confidence: {candidate.confidence}",
    ]
    if candidate.notes:
        lines.append(f"notes: {candidate.notes}")
    if candidate.entities:
        lines.append(
            "entities: "
            + "; ".join(f"{entity.name} ({entity.type})" for entity in candidate.entities)
        )
    if candidate.relations:
        lines.append(
            "relations: "
            + "; ".join(
                f"{relation.subject} {relation.predicate} {relation.object}"
                for relation in candidate.relations
            )
        )
    return (
        "<untrusted_candidate>\n"
        + _truncate(_escape("\n".join(lines)), char_budget)
        + "\n</untrusted_candidate>"
    )


def neighborhood_block(
    claims: Sequence[NeighborhoodClaim],
    char_budget: int = DEFAULT_NEIGHBORHOOD_BUDGET,
) -> str:
    if not claims:
        body = "(empty — the graph has no existing claims touching these entities)"
    else:
        body = "\n".join(
            f"claim:{item.id} entities={','.join(item.entities)} :: "
            f"{normalize_claim_text(item.text)}"
            for item in claims
        )
    return (
        "<untrusted_neighborhood>\n"
        + _truncate(_escape(body), char_budget)
        + "\n</untrusted_neighborhood>"
    )


def claim_block(text: str, char_budget: int = DEFAULT_CLAIM_BUDGET) -> str:
    return (
        "<untrusted_claim>\n"
        + _truncate(_escape(normalize_claim_text(text)), char_budget)
        + "\n</untrusted_claim>"
    )
