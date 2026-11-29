"""Generic query-time reasoning scaffold for the QA answer path.

The pinned system prompt in :mod:`wikimind.qa.prompts` is NOT changed. This
module only supplies an optional refinement instruction appended to the
*user* message for questions that require enumerating or combining several
claims. It is deliberately domain-agnostic: no fixture entity, count, or
document name is encoded here.
"""

from __future__ import annotations

import re

# Cheap question-side cues. The refinement is an *extra* metered call, so it is
# applied only when the question asks for enumeration/arithmetic/comparison.
AGGREGATION_CUES = (
    r"\btotal\b",
    r"\bsum\b",
    r"\bhow many\b",
    r"\bcombined\b",
    r"\bacross all\b",
    r"\baverage\b",
    r"\bdifference\b",
    r"\bmost\b",
    r"\bleast\b",
    r"\bhighest\b",
    r"\blowest\b",
    r"\bboth\b",
    r"\beach\b",
)

REFINEMENT_NUDGE = (
    "\n\nBefore the final JSON, work through the evidence explicitly: "
    "(1) name every claim that bears on the question, quoting its exact value "
    "or relation; (2) if counting, summing, or comparing is needed, enumerate "
    "each item once, show the running total, and cross-check that the number "
    "of items matches the claims you actually cited; (3) if claims conflict, "
    "keep both sides and cite both; (4) if a needed value is absent, set "
    "sufficient to false and say so plainly. Do not use outside knowledge."
)


def needs_reasoning_pass(question: str) -> bool:
    """Whether a question is likely to require multi-claim reasoning."""

    return any(re.search(cue, question, re.IGNORECASE) for cue in AGGREGATION_CUES)


__all__ = ["REFINEMENT_NUDGE", "needs_reasoning_pass"]
