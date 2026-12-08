"""CRM-1 P4 multi-turn evaluation harness (contract §b.4/§c/§f).

The golden fixtures in ``tests/golden/multiturn/`` pin conversational
behaviour for the CRM-1 chat engine: follow-up resolution, tier honesty,
citation integrity and per-turn cost budgets. This module has three layers:

1. **Fixture schema gate** (no DB, no keys, runs today): every fixture is
   validated against the frozen contract — the §c.5 ``classify_turn`` oracle,
   the §c.4 tier/citation rules and the §f per-turn cost bounds. A fixture
   that contradicts the contract fails here, before any engine exists.
2. **Scorer** (no DB): pure functions mapping turn observations to per-case
   PASS/FAIL plus aggregate metrics. The hard gate is ``fabricated_refs == 0``
   across the whole set; tiers C/meta/clarify must carry zero citations and
   zero shaped ``c-`` refs in the answer text (§c.4 invariant).
3. **Integration runner** (DB, fakes only): runs each fixture through
   ``wikimind.qa.chat.answer_turn`` with scripted fakes against a seeded
   throwaway project. ``answer_turn`` and the P1 store do not exist until
   the P1/P2 lanes merge; while either module is absent each integration
   case carries a conditional ``xfail(strict=True)``. The mark is computed
   from module availability at collection time, so landing P1+P2 converts
   the cases into a real gate automatically (no marker to remove, and a
   partial landing stays xfail). A fixture may additionally carry
   ``xfail_reason`` to encode a known engine bug as a strict xfail with an
   issue note; the aggregate test honours those fixtures by excluding
   them from its all-passed assertion (the fabricated-refs hard gate
   still applies to them).

Scripted-fake honesty note: the integration drafter returns the fixture's
``expected_rewritten`` verbatim for ``qa.rewrite`` calls and builds
compose payloads from the claims actually present in the prompt, so this
harness proves engine wiring — routing vs the §c.5 oracle, prompt-level
retrieval/carry-over hygiene (allowed claims present, forbidden/archived/
distractor claims absent, isolation terms absent from the conversation
block, history present), code-authoritative tiers, citation verification
and per-turn call accounting asserted against the meter — but it does NOT
prove live-LLM rewrite quality. That remains a live-run concern behind an
explicit flag, out of scope for the keyless CI path (P4 §2).

Citation keys in fixtures are symbolic (``attn-arch``). At seed time each key
maps to one seeded claim row; the wire shape ``c-<12 hex>`` (Ruling 21/22)
is derived from that claim's UUID by the harness, never written in fixtures.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from wikimind.qa.verify import extract_cited_ids

FIXTURE_DIR = Path(__file__).resolve().parent / "golden" / "multiturn"

REQUIRED_CLASSES = {
    "anaphora",
    "ellipsis",
    "compare-previous",
    "topic-shift-isolation",
    "meta-summarise",
    "generic-tier-c",
    "mixed-tier-b",
    "archived-carry-over-drop",
    "ambiguous-clarify",
}
TIERS = {"A", "B", "C", "meta", "clarify"}
ZERO_CITATION_TIERS = {"C", "meta", "clarify"}
TURN_KINDS = {"standalone", "followup", "meta"}
NODE_STATUSES = {"active", "stale", "superseded", "archived", "retracted"}

# Per-turn ledger-event bounds derived from contract §f: a standalone turn is
# one compose (+1 validation retry) and one question embed (+1 hub batch);
# meta is one compose (+1 retry) and no embeds; a followup adds one rewrite
# (+1 retry). Ledger events count metered calls, hence the bounds below.
KIND_COST_BOUND = {"standalone": 4, "meta": 2, "followup": 6}
# Clarify turns bill only the rewrite (+1 validation retry): §f budget row.
TIER_COST_BOUND = {"clarify": 2, "meta": 2}
RETRIEVAL_EMBED_BOUND = 2  # question embed + optional hub batch (§f)

# Frozen §c.4 fallback, pinned verbatim (contract §c.4).
INSUFFICIENT_ANSWER = (
    "The compiled wiki does not contain enough verified evidence to answer this question."
)


def load_fixtures() -> list[dict]:
    """All golden fixtures, sorted by id for deterministic collection."""

    fixtures = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(FIXTURE_DIR.glob("*.json"))
    ]
    return sorted(fixtures, key=lambda f: f["id"])


# --- §c.5 classify oracle (independent reimplementation of the frozen table) --

_META_KEYWORD = re.compile(r"\b(summari[sz]e|summary|repeat|recap)\b", re.IGNORECASE)
_META_REFERENT = re.compile(
    r"(above|earlier|so far|this conversation|what we (said|covered|discussed)|what did i ask)",
    re.IGNORECASE,
)
_META_WHAT = re.compile(r"^what (have|did) (we|i) (covered|discussed|asked)", re.IGNORECASE)
_META_LIST = re.compile(r"^list (the )?(questions|topics)", re.IGNORECASE)
_ANAPHORIC = re.compile(
    r"\b(it|its|that|those|these|this|they|them|their|he|she|his|her|him)\b", re.IGNORECASE
)
_FOLLOWUP_START = re.compile(r"^(and|also|but what|what about|how about|then)\b", re.IGNORECASE)
_COMPARE = re.compile(r"compar(e|ing|ison)", re.IGNORECASE)
_COMPARE_REFERENT = re.compile(r"\b(those|these|both|the two|them)\b", re.IGNORECASE)


def classify_oracle(text: str, *, has_history: bool) -> str:
    """Contract §c.5 pattern table, implemented as the evaluation oracle.

    Matching is case-insensitive on the trimmed text; order is meta ->
    followup -> standalone. Empty history short-circuits to standalone.
    Interpretation pinned here: the meta keyword row needs BOTH a meta
    keyword and a conversation referent somewhere in the text; the ellipsis
    proxy is <= 4 words with no capitalised word after position 0 and no
    quoted title.
    """

    trimmed = text.strip()
    if not has_history:
        return "standalone"
    if (_META_KEYWORD.search(trimmed) and _META_REFERENT.search(trimmed)) or (
        _META_WHAT.match(trimmed) or _META_LIST.match(trimmed)
    ):
        return "meta"
    if _ANAPHORIC.search(trimmed) or _FOLLOWUP_START.match(trimmed):
        return "followup"
    words = trimmed.strip("?.!").split()
    capitalised_after_first = [w for w in words[1:] if w[:1].isupper()]
    if len(words) <= 4 and not capitalised_after_first and '"' not in trimmed:
        return "followup"
    if _COMPARE.search(trimmed) and _COMPARE_REFERENT.search(trimmed):
        return "followup"
    return "standalone"


# --- fixture accessors -------------------------------------------------------


def seed_keys(fixture: dict) -> list[str]:
    return [seed["key"] for seed in fixture["seed_claims"]]


def effective_allowed(fixture: dict, turn: dict) -> list[str]:
    """Turn-level allowed refs (default []); fixture-level lists are unions."""

    return list(turn.get("allowed_citation_refs", []))


def effective_forbidden(fixture: dict, turn: dict) -> list[str]:
    return list(turn.get("forbidden_citation_refs", []))


def effective_max_cost(fixture: dict, turn: dict) -> int:
    return int(turn.get("max_cost_units", fixture["max_cost_units"]))


def effective_max_embed(fixture: dict, turn: dict) -> int:
    return int(turn.get("max_embed_calls", fixture["max_embed_calls"]))


def effective_forbidden_terms(fixture: dict, turn: dict) -> list[str]:
    """Isolation terms bind only turns outside the fixture's first conversation."""

    first_conversation = fixture["turns"][0].get("conversation", "main")
    if turn.get("conversation", "main") == first_conversation:
        return []
    return list(fixture.get("forbidden_terms", []))


# --- fixture schema gate ------------------------------------------------------


def validate_fixture(fixture: dict) -> list[str]:
    """Return contract violations for one fixture ([] means valid).

    Rules encode crm1-contract.md §c.4 (tier/citation), §c.5 (classification
    oracle) and §f (cost bounds). They run today, before P1/P2 exist, so a
    mis-authored fixture can never masquerade as an engine failure later.
    """

    errors: list[str] = []
    fid = fixture.get("id", "<missing id>")
    for key in (
        "id",
        "class",
        "title",
        "notes",
        "seed_claims",
        "turns",
        "allowed_citation_refs",
        "forbidden_citation_refs",
        "forbidden_terms",
        "max_cost_units",
        "max_embed_calls",
        "mutations",
        "xfail_reason",
    ):
        if key not in fixture:
            errors.append(f"{fid}: missing field {key!r}")
    if errors:
        return errors

    if not isinstance(fixture["turns"], list) or not fixture["turns"]:
        errors.append(f"{fid}: turns must be a non-empty list")
        return errors
    if fixture["class"] not in REQUIRED_CLASSES:
        errors.append(f"{fid}: unknown class {fixture['class']!r}")
    keys = seed_keys(fixture)
    if len(set(keys)) != len(keys) or not keys:
        errors.append(f"{fid}: seed_claims keys must be non-empty and unique")
    key_set = set(keys)
    for seed in fixture["seed_claims"]:
        if seed.get("node_status", "active") not in NODE_STATUSES:
            errors.append(f"{fid}: seed {seed.get('key')!r} has bad node_status")
        if not re.search(r"\.(pdf|txt)$", seed.get("document", "")):
            errors.append(f"{fid}: seed {seed.get('key')!r} document must be .pdf/.txt")

    allowed_union: list[str] = []
    forbidden_union: list[str] = []
    seen_conversations: set[str] = set()
    for index, turn in enumerate(fixture["turns"]):
        where = f"{fid} turn {index}"
        if not isinstance(turn.get("expected_sufficient"), bool):
            errors.append(f"{where}: expected_sufficient must be present and bool")
        substrings = turn.get("expected_answer_substrings", [])
        if not isinstance(substrings, list) or not all(isinstance(s, str) for s in substrings):
            errors.append(f"{where}: expected_answer_substrings must be a list of str")
        if turn.get("expected_empty_general") and turn.get("expected_tier") != "C":
            errors.append(f"{where}: expected_empty_general is only valid on tier C turns")
        if turn["expected_tier"] not in TIERS:
            errors.append(f"{where}: bad expected_tier {turn['expected_tier']!r}")
        if turn["expected_turn_kind"] not in TURN_KINDS:
            errors.append(f"{where}: bad expected_turn_kind {turn['expected_turn_kind']!r}")
            continue
        conversation = turn.get("conversation", "main")
        oracle = classify_oracle(turn["text"], has_history=conversation in seen_conversations)
        if oracle != turn["expected_turn_kind"]:
            errors.append(
                f"{where}: expected_turn_kind={turn['expected_turn_kind']!r} "
                f"disagrees with §c.5 oracle ({oracle!r})"
            )
        seen_conversations.add(conversation)

        allowed = effective_allowed(fixture, turn)
        forbidden = effective_forbidden(fixture, turn)
        for key in allowed + forbidden:
            if key not in key_set:
                errors.append(f"{where}: citation ref {key!r} is not a seed key")
        if set(allowed) & set(forbidden):
            errors.append(f"{where}: allowed and forbidden refs overlap")
        tier = turn["expected_tier"]
        if tier in ("A", "B") and not allowed:
            errors.append(f"{where}: tier {tier} requires >= 1 allowed citation ref")
        if tier in ZERO_CITATION_TIERS and allowed:
            errors.append(f"{where}: tier {tier} must allow zero citations (§c.4)")
        if tier == "meta" and turn["expected_turn_kind"] != "meta":
            errors.append(f"{where}: tier meta requires turn_kind meta")
        if tier == "clarify":
            if turn["expected_turn_kind"] != "followup" or not turn.get("expected_ambiguous"):
                errors.append(f"{where}: tier clarify requires followup + expected_ambiguous")
            if turn["expected_rewritten"] != turn["text"]:
                errors.append(f"{where}: clarify rewrites echo the raw text (§c.3 clamp)")
            if turn.get("expected_sufficient") is not False:
                errors.append(f"{where}: clarify sufficient must be False")
        if tier == "C" and turn.get("expected_sufficient") is not False:
            errors.append(f"{where}: tier C forces sufficient=False (§c.4)")
        if tier == "meta" and turn.get("expected_sufficient") is not True:
            errors.append(f"{where}: meta sufficient must be True (§c.4)")
        if turn.get("expected_ambiguous") and tier != "clarify":
            errors.append(f"{where}: expected_ambiguous is set on a non-clarify tier")

        if turn["expected_turn_kind"] in ("standalone", "meta"):
            if turn["expected_rewritten"] != turn["text"]:
                errors.append(f"{where}: standalone/meta rewrite must equal the raw text")
        elif tier != "clarify" and turn["expected_rewritten"] == turn["text"]:
            errors.append(f"{where}: resolved followup rewrite must differ from raw text")

        bound = KIND_COST_BOUND[turn["expected_turn_kind"]]
        if tier in TIER_COST_BOUND:
            bound = min(bound, TIER_COST_BOUND[tier])
        if not 1 <= effective_max_cost(fixture, turn) <= bound:
            errors.append(f"{where}: max_cost_units outside §f bound 1..{bound} for its kind/tier")
        max_embed = effective_max_embed(fixture, turn)
        if tier in ("meta", "clarify") and max_embed != 0:
            errors.append(f"{where}: tier {tier} must bill zero retrieval embeds (§f)")
        elif max_embed > RETRIEVAL_EMBED_BOUND:
            errors.append(f"{where}: max_embed_calls exceeds the §f retrieval bound")

        for term in effective_forbidden_terms(fixture, turn):
            if term.lower() in turn["expected_rewritten"].lower():
                errors.append(f"{where}: expected_rewritten leaks forbidden term {term!r}")
        for key in allowed:
            if key not in allowed_union:
                allowed_union.append(key)
        for key in forbidden:
            if key not in forbidden_union:
                forbidden_union.append(key)

    if sorted(fixture["allowed_citation_refs"]) != sorted(allowed_union):
        errors.append(f"{fid}: allowed_citation_refs must equal the union of per-turn refs")
    if sorted(fixture["forbidden_citation_refs"]) != sorted(forbidden_union):
        errors.append(f"{fid}: forbidden_citation_refs must equal the union of per-turn refs")

    for mutation in fixture["mutations"]:
        index = mutation.get("before_turn")
        archive_keys = mutation.get("archive_keys", [])
        if not isinstance(index, int) or not 0 <= index < len(fixture["turns"]):
            errors.append(f"{fid}: mutation before_turn out of range")
            continue
        if not archive_keys or not set(archive_keys) <= key_set:
            errors.append(f"{fid}: mutation archive_keys must be seed keys")
        turn_forbidden = set(effective_forbidden(fixture, fixture["turns"][index]))
        if not set(archive_keys) <= turn_forbidden:
            errors.append(
                f"{fid}: turn {index} must forbid its archived keys {sorted(archive_keys)}"
            )
    if fixture["class"] == "archived-carry-over-drop" and not fixture["mutations"]:
        errors.append(f"{fid}: archived-carry-over-drop fixtures need >= 1 mutation")
    conversations = {t.get("conversation", "main") for t in fixture["turns"]}
    if (
        fixture["class"] == "topic-shift-isolation"
        and len(conversations) > 1
        and not fixture["forbidden_terms"]
    ):
        # Multi-conversation isolation is pinned by forbidden_terms; a
        # single-conversation shift pins it via rewrite equality instead.
        errors.append(f"{fid}: multi-conversation isolation fixtures need forbidden_terms")
    return errors


# --- scorer -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TurnObservation:
    """One observed turn, normalised away from the engine's result types."""

    turn_index: int
    standalone_question: str
    tier: str
    answer: str
    citation_keys: tuple[str, ...] = ()
    citation_refs: tuple[str, ...] = ()
    turn_kind: str | None = None
    sufficient: bool | None = None
    ledger_events: int = 0
    embed_calls: int = 0
    clarifying: bool = False
    shadow_cost_usd: float | None = None


@dataclass(frozen=True, slots=True)
class TurnScore:
    fixture_id: str
    turn_index: int
    failures: tuple[str, ...]
    fabricated_refs: int
    cited_allowed: int
    cited_total: int
    resolution_opportunity: bool
    resolution_correct: bool
    tier_opportunity: bool
    tier_correct: bool
    honesty_opportunity: bool
    honesty_correct: bool
    ledger_events: int
    embed_calls: int
    shadow_cost_usd: float | None


@dataclass(frozen=True, slots=True)
class CaseResult:
    fixture_id: str
    fixture_class: str
    passed: bool
    failures: tuple[str, ...]
    turns: tuple[TurnScore, ...]


def _normalise_question(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _ref_key(ref: str) -> str:
    return ref.strip().lower().removeprefix("c-")


def _unknown_answer_refs(obs: TurnObservation, answer_refs: list[str]) -> list[str]:
    """Answer refs with no verified citation, using verify.py prefix semantics.

    Mirrors ``wikimind.qa.verify.map_cited_id``: an exact match wins, else a
    unique-prefix match against the known (verified) refs resolves; anything
    else — including a ref when there are no verified citations at all — is
    unknown and counts toward the fabricated-ref hard gate.
    """

    known = {_ref_key(ref) for ref in obs.citation_refs}
    unknown: list[str] = []
    for ref in answer_refs:
        key = _ref_key(ref)
        if key in known:
            continue
        if sum(1 for candidate in known if candidate.startswith(key)) != 1:
            unknown.append(ref)
    return unknown


def score_turn(fixture: dict, turn: dict, obs: TurnObservation) -> TurnScore:
    """Score one observation against one fixture turn (contract §c.4/§f)."""

    failures: list[str] = []
    allowed = set(effective_allowed(fixture, turn))
    forbidden = set(effective_forbidden(fixture, turn))
    seed_key_set = set(seed_keys(fixture))
    cited = list(obs.citation_keys)
    fabricated = sum(1 for key in cited if key not in seed_key_set)
    cited_allowed = sum(1 for key in cited if key in allowed)

    resolution_ok = _normalise_question(obs.standalone_question) == _normalise_question(
        turn["expected_rewritten"]
    )
    if not resolution_ok:
        failures.append(
            f"resolution: standalone {obs.standalone_question!r} != "
            f"expected {turn['expected_rewritten']!r}"
        )
    # Resolution accuracy is defined over resolved follow-ups only: a
    # standalone/meta echo and a clarify echo are plumbing, not resolution.
    resolution_opportunity = (
        turn["expected_turn_kind"] == "followup"
        and turn["expected_tier"] != "clarify"
        and not turn.get("expected_ambiguous")
    )

    # Missing turn_kind/sufficient is a contract violation when the fixture
    # pins them — scorer treats None as failure, never as pass.
    kind_ok = obs.turn_kind == turn["expected_turn_kind"]
    if not kind_ok:
        failures.append(f"turn_kind: {obs.turn_kind!r} != expected {turn['expected_turn_kind']!r}")

    tier_ok = obs.tier == turn["expected_tier"]
    if not tier_ok:
        failures.append(f"tier: {obs.tier!r} != expected {turn['expected_tier']!r}")

    if obs.sufficient != turn.get("expected_sufficient"):
        failures.append(f"sufficient: {obs.sufficient} != expected {turn['expected_sufficient']}")
    if turn["expected_tier"] == "clarify" and not obs.clarifying:
        failures.append("clarify: clarifying flag must be True on a clarify tier")

    # §c.4: tiers A/B are DEFINED by verified >= 1. A correct label with zero
    # allowed citations, or any seeded-but-unallowed citation, fails.
    if turn["expected_tier"] in ("A", "B") and cited_allowed == 0:
        failures.append(
            f"tier_citation: tier {turn['expected_tier']} requires >= 1 allowed citation"
        )
    unallowed_seeded = sorted((set(cited) & seed_key_set) - allowed - forbidden)
    if unallowed_seeded:
        failures.append(f"unallowed_citations: seeded but not allowed here: {unallowed_seeded}")

    answer_refs = extract_cited_ids(obs.answer, ())
    unknown_answer_refs = _unknown_answer_refs(obs, answer_refs)
    # Hard-gate count: seeded-set violations in the citation list PLUS shaped
    # refs in prose that no verified citation backs (any tier).
    fabricated_total = fabricated + len(unknown_answer_refs)
    honesty_opportunity = turn["expected_tier"] in ZERO_CITATION_TIERS
    honesty_ok = True
    if honesty_opportunity:
        honesty_ok = not cited and not answer_refs
        if cited:
            failures.append(
                f"tier_honesty: tier {turn['expected_tier']} cited {sorted(set(cited))}"
            )
        if answer_refs:
            failures.append(
                f"tier_honesty: tier {turn['expected_tier']} answer carries refs {answer_refs}"
            )
    else:
        if unknown_answer_refs:
            failures.append(
                f"answer_refs: shaped refs {unknown_answer_refs} have no verified citation"
            )

    leaked_forbidden = sorted(set(cited) & forbidden)
    if leaked_forbidden:
        failures.append(f"forbidden_citations: {leaked_forbidden}")
    if fabricated_total:
        failures.append(
            f"fabricated_refs: {fabricated_total} ref(s) not backed by a seeded, verified claim"
        )

    for substring in turn.get("expected_answer_substrings", []):
        if substring.lower() not in obs.answer.lower():
            failures.append(f"answer_content: expected substring {substring!r} missing")
    if turn.get("expected_empty_general") and obs.answer.strip() != INSUFFICIENT_ANSWER:
        failures.append("insufficient_answer: answer must be the frozen INSUFFICIENT_ANSWER")

    if obs.ledger_events > effective_max_cost(fixture, turn):
        failures.append(
            f"cost: {obs.ledger_events} ledger events > max_cost_units "
            f"{effective_max_cost(fixture, turn)}"
        )
    if obs.embed_calls > effective_max_embed(fixture, turn):
        failures.append(
            f"embed_budget: {obs.embed_calls} embed calls > "
            f"max_embed_calls {effective_max_embed(fixture, turn)}"
        )

    for term in effective_forbidden_terms(fixture, turn):
        if term.lower() in obs.standalone_question.lower():
            failures.append(f"isolation: forbidden term {term!r} reached the standalone question")

    return TurnScore(
        fixture_id=fixture["id"],
        turn_index=obs.turn_index,
        failures=tuple(failures),
        fabricated_refs=fabricated_total,
        cited_allowed=cited_allowed,
        cited_total=len(cited),
        resolution_opportunity=resolution_opportunity,
        resolution_correct=resolution_ok,
        tier_opportunity=True,
        tier_correct=tier_ok,
        honesty_opportunity=honesty_opportunity,
        honesty_correct=honesty_ok,
        ledger_events=obs.ledger_events,
        embed_calls=obs.embed_calls,
        shadow_cost_usd=obs.shadow_cost_usd,
    )


def score_case(fixture: dict, observations: list[TurnObservation]) -> CaseResult:
    """Score a whole fixture conversation; missing/extra turns fail the case."""

    failures: list[str] = []
    if not fixture["turns"]:
        failures.append("turn_count: fixture has no turns (vacuous case refused)")
    if len(observations) != len(fixture["turns"]):
        failures.append(
            f"turn_count: {len(observations)} observations for {len(fixture['turns'])} turns"
        )
    scores = tuple(
        score_turn(fixture, turn, obs)
        for turn, obs in zip(fixture["turns"], observations, strict=False)
    )
    for score in scores:
        failures.extend(f"turn {score.turn_index}: {item}" for item in score.failures)
    return CaseResult(
        fixture_id=fixture["id"],
        fixture_class=fixture["class"],
        passed=not failures,
        failures=tuple(failures),
        turns=scores,
    )


def aggregate_metrics(cases: list[CaseResult]) -> dict:
    """Aggregate metrics with explicit denominators (Lane 14 discipline).

    ``citation_precision`` is ``allowed citations / total citations`` and is
    ``None`` (not 1.0) when nothing was cited — no vacuous passes.
    ``resolution_accuracy`` counts only resolved-followup opportunities
    (standalone/meta/clarify echoes are excluded from both sides).
    ``fabricated_refs`` counts unseeded citations plus shaped answer refs
    that no verified citation backs.
    """

    turns = [score for case in cases for score in case.turns]
    resolution_opp = sum(1 for t in turns if t.resolution_opportunity)
    tier_opp = sum(1 for t in turns if t.tier_opportunity)
    honesty_opp = sum(1 for t in turns if t.honesty_opportunity)
    cited_total = sum(t.cited_total for t in turns)
    shadow_values = [t.shadow_cost_usd for t in turns if t.shadow_cost_usd is not None]
    per_class: dict[str, dict[str, int]] = {}
    for case in cases:
        bucket = per_class.setdefault(case.fixture_class, {"cases": 0, "passed": 0, "turns": 0})
        bucket["cases"] += 1
        bucket["passed"] += int(case.passed)
        bucket["turns"] += len(case.turns)
    return {
        "cases_total": len(cases),
        "cases_passed": sum(1 for case in cases if case.passed),
        "turns_total": len(turns),
        "resolution_accuracy": (
            sum(1 for t in turns if t.resolution_opportunity and t.resolution_correct)
            / resolution_opp
            if resolution_opp
            else None
        ),
        "resolution_opportunities": resolution_opp,
        "tier_accuracy": (
            sum(1 for t in turns if t.tier_opportunity and t.tier_correct) / tier_opp
            if tier_opp
            else None
        ),
        "tier_opportunities": tier_opp,
        "citation_precision": (
            sum(t.cited_allowed for t in turns) / cited_total if cited_total else None
        ),
        "citations_allowed": sum(t.cited_allowed for t in turns),
        "citations_total": cited_total,
        "fabricated_refs": sum(t.fabricated_refs for t in turns),
        "tier_honesty": (
            sum(1 for t in turns if t.honesty_opportunity and t.honesty_correct) / honesty_opp
            if honesty_opp
            else None
        ),
        "tier_honesty_opportunities": honesty_opp,
        "cost_units_per_turn_mean": (
            sum(t.ledger_events for t in turns) / len(turns) if turns else None
        ),
        "cost_units_per_turn_max": max((t.ledger_events for t in turns), default=None),
        "embed_calls_per_turn_mean": (
            sum(t.embed_calls for t in turns) / len(turns) if turns else None
        ),
        "embed_calls_per_turn_max": max((t.embed_calls for t in turns), default=None),
        "shadow_cost_usd_per_turn_mean": (
            sum(shadow_values) / len(shadow_values) if shadow_values else None
        ),
        "per_class": per_class,
    }


def hard_gate_failures(metrics: dict) -> list[str]:
    """The P4 hard gates: fabricated refs must be exactly zero, suite-wide."""

    failures: list[str] = []
    if metrics["fabricated_refs"] != 0:
        failures.append(f"fabricated_refs gate: {metrics['fabricated_refs']} != 0 across the set")
    return failures


# --- schema-gate tests (pass today, no DB, no keys) ---------------------------


def test_fixture_set_shape_and_coverage() -> None:
    fixtures = load_fixtures()
    assert len(fixtures) >= 24, f"expected >= 24 fixtures, found {len(fixtures)}"
    ids = [f["id"] for f in fixtures]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)
    by_class: dict[str, int] = {}
    for fixture in fixtures:
        by_class[fixture["class"]] = by_class.get(fixture["class"], 0) + 1
        path = FIXTURE_DIR / f"{fixture['id']}.json"
        assert path.exists(), f"fixture file missing for id {fixture['id']}"
    for required in REQUIRED_CLASSES:
        assert by_class.get(required, 0) >= 3, f"class {required} needs >= 3 fixtures"
    assert set(by_class) <= REQUIRED_CLASSES

    # Minimal per-class behaviour: the class label must be earned by at
    # least one turn actually exhibiting the tier/kind it names.
    def _tiers(cls: str) -> set[str]:
        return {turn["expected_tier"] for f in fixtures if f["class"] == cls for turn in f["turns"]}

    assert "C" in _tiers("generic-tier-c")
    assert "B" in _tiers("mixed-tier-b")
    assert "meta" in _tiers("meta-summarise")
    assert "clarify" in _tiers("ambiguous-clarify")
    assert any(
        turn["expected_turn_kind"] == "followup"
        for f in fixtures
        if f["class"] == "compare-previous"
        for turn in f["turns"]
    )


def test_fixture_manifest_matches_files() -> None:
    """SHA256SUMS.txt must recompute exactly over the fixture dir (Ruling 31)."""

    import hashlib

    manifest = FIXTURE_DIR / "SHA256SUMS.txt"
    raw = manifest.read_bytes()
    assert b"\r\n" in raw, "manifest must use CRLF endings"
    listed: dict[str, str] = {}
    for line in raw.decode("utf-8").split("\r\n"):
        if not line:
            continue
        digest, name = line.split("  ", 1)
        listed[name] = digest
    expected_names = {p.name for p in FIXTURE_DIR.iterdir() if p.suffix in {".json", ".md"}}
    assert set(listed) == expected_names
    for name, digest in listed.items():
        actual = hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest()
        assert actual == digest, f"manifest stale for {name}"


def test_every_fixture_satisfies_the_contract() -> None:
    for fixture in load_fixtures():
        assert validate_fixture(fixture) == [], fixture["id"]


def test_fixture_loading_is_deterministic() -> None:
    assert load_fixtures() == load_fixtures()


def test_validator_catches_tier_and_oracle_tampering() -> None:
    fixture = copy.deepcopy(next(f for f in load_fixtures() if f["id"] == "mt-anaphora-01"))

    broken_tier = copy.deepcopy(fixture)
    broken_tier["turns"][0]["expected_tier"] = "C"
    assert any("tier C" in e for e in validate_fixture(broken_tier))

    broken_kind = copy.deepcopy(fixture)
    broken_kind["turns"][1]["expected_turn_kind"] = "standalone"
    assert any("oracle" in e for e in validate_fixture(broken_kind))

    broken_cost = copy.deepcopy(fixture)
    broken_cost["turns"].append(copy.deepcopy(broken_cost["turns"][1]))
    broken_cost["turns"][-1]["max_embed_calls"] = 9
    assert any("embed" in e.lower() for e in validate_fixture(broken_cost))

    empty_turns = copy.deepcopy(fixture)
    empty_turns["turns"] = []
    assert any("non-empty" in e for e in validate_fixture(empty_turns))

    clarify = copy.deepcopy(next(f for f in load_fixtures() if f["id"] == "mt-clarify-01"))
    clarify["turns"][-1]["max_cost_units"] = 6
    assert any("max_cost_units" in e for e in validate_fixture(clarify))

    missing_sufficient = copy.deepcopy(fixture)
    del missing_sufficient["turns"][0]["expected_sufficient"]
    assert any("expected_sufficient" in e for e in validate_fixture(missing_sufficient))


def test_oracle_rows() -> None:
    # Empty history short-circuits every pattern, per §c.5.
    assert classify_oracle("What are its limitations?", has_history=False) == "standalone"
    assert classify_oracle("Summarise what we covered so far.", has_history=False) == "standalone"
    # Meta rows.
    assert classify_oracle("Summarise what we covered so far.", has_history=True) == "meta"
    assert classify_oracle("What have we covered so far?", has_history=True) == "meta"
    assert classify_oracle("What have I asked so far?", has_history=True) == "meta"
    assert classify_oracle("List the topics we covered.", has_history=True) == "meta"
    # Followup rows.
    assert classify_oracle("What are its limitations?", has_history=True) == "followup"
    assert classify_oracle("and in 2024?", has_history=True) == "followup"
    assert classify_oracle("with masked language modelling?", has_history=True) == "followup"
    assert classify_oracle("Compare both methods.", has_history=True) == "followup"
    # A capitalised word after position 0 defeats the ellipsis proxy.
    assert classify_oracle("with Masked Language Modelling?", has_history=True) == "standalone"
    # Then-standing on the meta/followup/standalone ordering.
    assert (
        classify_oracle("What is masked language modelling in BERT?", has_history=True)
        == "standalone"
    )


# --- scorer unit tests (synthetic observations, no engine) ---------------------


def _fixture(fid: str = "unit-01") -> dict:
    return next(f for f in load_fixtures() if f["id"] == "mt-anaphora-01") | {"id": fid}


def _obs(**overrides) -> TurnObservation:
    base = {
        "turn_index": 0,
        "standalone_question": "What architecture does Attention Is All You Need use?",
        "tier": "A",
        "answer": "It uses multi-head self-attention [c-0123456789ab].",
        "citation_keys": ("attn-arch",),
        "citation_refs": ("c-0123456789ab",),
        "turn_kind": "standalone",
        "sufficient": True,
        "ledger_events": 2,
        "embed_calls": 1,
    }
    return TurnObservation(**{**base, **overrides})


def _good_case() -> CaseResult:
    fixture = _fixture()
    return score_case(
        fixture,
        [
            _obs(),
            _obs(
                turn_index=1,
                standalone_question="What are the limitations of Attention Is All You Need?",
                answer="It is slower to train [c-0123456789cd].",
                citation_keys=("attn-limit",),
                citation_refs=("c-0123456789cd",),
                turn_kind="followup",
            ),
        ],
    )


def test_scorer_accepts_a_clean_case_and_aggregates() -> None:
    case = _good_case()
    assert case.passed, case.failures
    metrics = aggregate_metrics([case])
    assert metrics["cases_passed"] == 1
    assert metrics["resolution_accuracy"] == 1.0
    assert metrics["tier_accuracy"] == 1.0
    assert metrics["citation_precision"] == 1.0
    assert metrics["fabricated_refs"] == 0
    assert hard_gate_failures(metrics) == []


def test_scorer_counts_fabricated_refs_as_a_hard_gate_failure() -> None:
    fixture = _fixture()
    case = score_case(
        fixture,
        [
            _obs(citation_keys=("fabricated:deadbeef",)),
            _obs(
                turn_index=1,
                standalone_question="What are the limitations of Attention Is All You Need?",
                answer="It is slower to train [c-0123456789cd].",
                citation_keys=("attn-limit",),
                citation_refs=("c-0123456789cd",),
                turn_kind="followup",
            ),
        ],
    )
    assert not case.passed
    metrics = aggregate_metrics([case])
    assert metrics["fabricated_refs"] == 1
    assert hard_gate_failures(metrics), "fabricated refs must trip the hard gate"


def test_scorer_rejects_zero_citation_grounded_tiers_and_unallowed_seeded() -> None:
    fixture = _fixture()
    good_second = _obs(
        turn_index=1,
        standalone_question="What are the limitations of Attention Is All You Need?",
        answer="It is slower to train [c-0123456789cd].",
        citation_keys=("attn-limit",),
        citation_refs=("c-0123456789cd",),
        turn_kind="followup",
    )

    zero_citation_a = score_case(
        fixture,
        [
            _obs(
                answer="It uses multi-head self-attention.",
                citation_keys=(),
                citation_refs=(),
            ),
            good_second,
        ],
    )
    assert not zero_citation_a.passed
    assert any("tier_citation" in f for f in zero_citation_a.failures)

    extra_seeded = score_case(
        fixture,
        [
            _obs(
                answer=(
                    "It uses multi-head self-attention [c-0123456789ab] and "
                    "is slower to train [c-0123456789cd]."
                ),
                citation_keys=("attn-arch", "attn-limit"),
                citation_refs=("c-0123456789ab", "c-0123456789cd"),
            ),
            good_second,
        ],
    )
    assert not extra_seeded.passed
    assert any("unallowed_citations" in f for f in extra_seeded.failures)

    missing_kind = score_case(fixture, [_obs(turn_kind=None), good_second])
    assert not missing_kind.passed
    assert any("turn_kind" in f for f in missing_kind.failures)


def test_scorer_answer_ref_prefix_resolution_and_fabricated_prose() -> None:
    fixture = _fixture()
    good_second = _obs(
        turn_index=1,
        standalone_question="What are the limitations of Attention Is All You Need?",
        answer="It is slower to train [c-0123456789cd].",
        citation_keys=("attn-limit",),
        citation_refs=("c-0123456789cd",),
        turn_kind="followup",
    )

    fabricated_prose = score_case(
        fixture,
        [
            _obs(
                answer="It uses multi-head self-attention [c-deadbeefdead].",
                citation_keys=(),
                citation_refs=(),
            ),
            good_second,
        ],
    )
    assert not fabricated_prose.passed
    metrics = aggregate_metrics([fabricated_prose])
    assert metrics["fabricated_refs"] == 1
    assert hard_gate_failures(metrics)

    unique_prefix = score_case(
        fixture,
        [
            _obs(answer="It uses multi-head self-attention [c-0123]."),
            good_second,
        ],
    )
    assert unique_prefix.passed, unique_prefix.failures


def test_scorer_rejects_ref_leakage_on_zero_citation_tiers() -> None:
    fixture = next(f for f in load_fixtures() if f["id"] == "mt-generic-c-01")
    case = score_case(
        fixture,
        [
            _obs(
                standalone_question="What is the capital of France?",
                tier="C",
                answer="Paris [c-0123456789ab].",
                citation_keys=(),
                citation_refs=(),
                sufficient=False,
            )
        ],
    )
    assert not case.passed
    assert any("tier_honesty" in f for f in case.failures)


def test_scorer_rejects_meta_retrieval_spend_and_isolation_leaks() -> None:
    meta = next(f for f in load_fixtures() if f["id"] == "mt-meta-01")
    good_turns = [
        _obs(),
        _obs(
            turn_index=1,
            standalone_question="What are the limitations of Attention Is All You Need?",
            citation_keys=("attn-limit",),
            citation_refs=("c-0123456789cd",),
            turn_kind="followup",
        ),
    ]
    billed_meta = _obs(
        turn_index=2,
        standalone_question="Summarise what we covered so far.",
        tier="meta",
        answer="We covered the architecture and its limitations.",
        citation_keys=(),
        citation_refs=(),
        turn_kind="meta",
        embed_calls=1,
        ledger_events=3,
    )
    case = score_case(meta, [*good_turns, billed_meta])
    assert not case.passed
    assert any("embed_budget" in f for f in case.failures)

    isolation = next(f for f in load_fixtures() if f["id"] == "mt-topic-shift-03")
    leaked = score_case(
        isolation,
        [
            _obs(
                standalone_question=(
                    "How does retrieval-augmented generation use retrieved passages?"
                ),
                citation_keys=("rag-retrieval",),
            ),
            _obs(
                turn_index=1,
                standalone_question=(
                    "How are retrieved passages updated in retrieval-augmented generation?"
                ),
                citation_keys=("rag-update",),
                citation_refs=("c-0123456789cd",),
                turn_kind="followup",
            ),
            _obs(
                turn_index=2,
                standalone_question="What are the limitations of RAG passage retrieval?",
                tier="C",
                answer="General answer.",
                citation_keys=(),
                citation_refs=(),
                turn_kind="standalone",
                sufficient=False,
            ),
        ],
    )
    assert not leaked.passed
    assert any("isolation" in f for f in leaked.failures)


def test_scorer_rejects_wrong_rewrite_tier_and_missing_clarify_flag() -> None:
    fixture = _fixture()
    case = score_case(
        fixture,
        [
            _obs(),
            _obs(
                turn_index=1,
                standalone_question="What are its limitations?",
                tier="C",
                citation_keys=(),
                citation_refs=(),
                sufficient=False,
            ),
        ],
    )
    assert not case.passed
    joined = " ".join(case.failures)
    assert "resolution" in joined and "tier:" in joined

    clarify = next(f for f in load_fixtures() if f["id"] == "mt-clarify-01")
    case = score_case(
        clarify,
        [
            _obs(),
            _obs(
                turn_index=1,
                standalone_question="What is BERT pre-training?",
                answer="BERT pre-trains with masked language modelling [c-0123456789cd].",
                citation_keys=("bert-pretrain",),
                citation_refs=("c-0123456789cd",),
            ),
            _obs(
                turn_index=2,
                standalone_question="What about its limitations?",
                tier="clarify",
                answer="Which topic do you mean?",
                citation_keys=(),
                citation_refs=(),
                turn_kind="followup",
                sufficient=False,
                clarifying=False,
            ),
        ],
    )
    assert not case.passed
    assert any("clarify" in f for f in case.failures)


def test_scripted_drafter_and_recording_embedder_fakes() -> None:
    """The integration fakes dispatch correctly before any engine exists."""

    from wikimind.llm import CostMeter, InMemorySink

    fixture = _fixture()
    claim_uuid = str(uuid4())
    state = _ScriptState(fixture=fixture, turn=fixture["turns"][1])
    state.claim_id_by_key["attn-limit"] = claim_uuid
    state.key_by_ref["c-0123456789cd"] = "attn-limit"
    state.ref_by_key["attn-limit"] = "c-0123456789cd"
    state.history_texts = [fixture["turns"][0]["text"]]
    meter = CostMeter(InMemorySink())
    drafter = _ScriptedDrafter(meter, state)

    history_block = f"<turn>{_escape(fixture['turns'][0]['text'])}</turn>"
    rewrite_user = (
        f"<conversation>{history_block}</conversation>\n"
        f"<followup>\n{_escape(fixture['turns'][1]['text'])}\n</followup>"
    )
    rewritten = drafter.complete(
        system="You rewrite a follow-up question into a standalone question.",
        user=rewrite_user,
        response_schema=None,
        call_site="qa.rewrite",
        meta={"arm": "chat", "prompt_version": "qa-rewrite-v1"},
    )
    assert rewritten.json["standalone_question"] == (
        "What are the limitations of Attention Is All You Need?"
    )
    assert rewritten.json["ambiguous"] is False

    compose_user = (
        f"<conversation>{history_block}</conversation>\n"
        f"<question>\n{_escape(fixture['turns'][1]['expected_rewritten'])}\n</question>\n"
        '<claims><claim id="c-0123456789cd" document="1706-03762-attention">claim text</claim>'
        "</claims>"
    )
    composed = drafter.complete(
        system="You are the answer composer. Return JSON only.",
        user=compose_user,
        response_schema=None,
        call_site="qa.chat",
        meta={"arm": "chat", "prompt_version": "qa-v1"},
    )
    assert "[c-0123456789cd]" in composed.json["grounded"]
    assert composed.json["citations"] == [
        {"claim_id": claim_uuid, "document_slug": "1706-03762-attention"}
    ]
    assert [site for site, _ in drafter.calls] == ["qa.rewrite", "qa.chat"]
    assert len(meter.events) == 2

    embedder = _RecordingEmbedder(meter)
    vectors = embedder.embed(["one", "two"])
    assert embedder.calls == [("one", "two")]
    assert len(vectors) == 2 and len(vectors[0]) == 384
    assert vectors[0][0] == 1.0 and sum(abs(v) for v in vectors[0]) == 1.0
    assert len(meter.events) == 3  # 2 drafter calls + 1 embed batch


# --- integration runner (P1/P2 engine; fakes only, DB required) ---------------


def _engine_available() -> bool:
    try:
        return (
            importlib.util.find_spec("wikimind.chat.store") is not None
            and importlib.util.find_spec("wikimind.qa.chat") is not None
        )
    except (ModuleNotFoundError, ValueError):
        return False


ENGINE_AVAILABLE = _engine_available()
ENGINE_XFAIL_REASON = (
    "CRM-1 P1/P2 engine not merged yet: wikimind.chat.store / wikimind.qa.chat "
    "absent on this base. Harness is written against the frozen contract "
    "(§b.4); strict xfail must flip to a real gate when P1+P2 land."
)


def _integration_marks(fixture: dict) -> list[pytest.MarkDecorator]:
    if not ENGINE_AVAILABLE:
        return [pytest.mark.xfail(strict=True, reason=ENGINE_XFAIL_REASON)]
    if fixture.get("xfail_reason"):
        return [pytest.mark.xfail(strict=True, reason=fixture["xfail_reason"])]
    return []


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


@dataclass
class _ScriptState:
    fixture: dict
    turn: dict
    project_id: UUID | None = None
    claim_id_by_key: dict[str, str] = field(default_factory=dict)
    key_by_claim_id: dict[str, str] = field(default_factory=dict)
    key_by_ref: dict[str, str] = field(default_factory=dict)
    ref_by_key: dict[str, str] = field(default_factory=dict)
    slug_by_key: dict[str, str] = field(default_factory=dict)
    citation_by_key: dict[str, UUID] = field(default_factory=dict)
    archived_keys: set[str] = field(default_factory=set)
    history_texts: list[str] = field(default_factory=list)
    distractor_ref: str | None = None


class _RecordingEmbedder:
    """Golden-style fixed basis-0 embedder recording every embed batch.

    Mirrors ``tests/test_qa_golden.py`` FixedEmbedder: every text maps to
    basis_vector(0), so seeded concept embeddings (also basis 0) are the
    retrieval hits and a basis-20 distractor concept is not — retrieval is
    exercised, not assumed.
    """

    model = "BAAI/bge-small-en-v1.5"

    def __init__(self, meter) -> None:
        from wikimind.prices import EMBED_DIM, EMBED_MODEL

        self.model = EMBED_MODEL
        self._dim = EMBED_DIM
        self.meter = meter
        self.calls: list[tuple[str, ...]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(tuple(texts))
        self.meter.record(call_site="embed.query", model=self.model, in_tokens=1)
        basis0 = [1.0] + [0.0] * (self._dim - 1)
        return [list(basis0) for _ in texts]


class _ScriptedDrafter:
    """Call-site dispatching fake: rewrite -> fixture expectation, compose ->
    payload built from the claims actually present in the prompt.

    This proves plumbing (engine tier derivation, verification, metering),
    not live-LLM rewrite quality — see the module docstring.
    """

    model = "fake-llm"

    def __init__(self, meter, state: _ScriptState) -> None:
        from wikimind.prices import FAKE_LLM_MODEL

        self.model = FAKE_LLM_MODEL
        self.meter = meter
        self.state = state
        self.calls: list[tuple[str, str]] = []

    def _assert_system_and_meta(self, call_site: str, system: str, meta) -> None:
        expected_version = {"qa.chat": "qa-v1", "qa.rewrite": "qa-rewrite-v1"}.get(call_site)
        if expected_version is None:
            return
        assert meta and meta.get("prompt_version") == expected_version, (
            f"{call_site} must be metered with prompt_version={expected_version!r} (§b.4)"
        )
        if call_site == "qa.chat":
            assert "Return JSON only" in system, "qa-v1 system prompt must pin JSON-only output"
        else:
            assert "standalone question" in system.lower(), "rewrite prompt must pin its task"

    def _assert_history_present(self, segment: str) -> None:
        for prior_text in self.state.history_texts:
            assert _escape(prior_text) in segment, (
                f"prior turn {prior_text!r} must reach the prompt conversation block"
            )

    def _assert_isolation_absent(self, segment: str) -> None:
        for term in effective_forbidden_terms(self.state.fixture, self.state.turn):
            assert term.lower() not in segment.lower(), (
                f"isolation term {term!r} leaked into the prompt context segment"
            )

    def _assert_claim_hygiene(self, turn: dict, tier: str, present_refs: set[str]) -> None:
        # NOTE: fixture-forbidden claims MAY be present in the retrieved
        # claims pool (retrieval routinely surfaces off-topic claims, and
        # §b.4 carry-over reserves prior-turn citations as candidates).
        # The hard gate for them is citation-level, in the scorer
        # (forbidden_citations), plus context-segment isolation above.
        # Archived claims, by contrast, must NEVER reach the prompt
        # (read-time status re-check invariant).
        archived_refs = {
            self.state.ref_by_key[key]
            for key in self.state.archived_keys
            if key in self.state.ref_by_key
        }
        assert not (present_refs & archived_refs), "archived claim reached the prompt"
        if self.state.distractor_ref:
            assert self.state.distractor_ref not in present_refs, "distractor claim reached prompt"
        if tier == "meta":
            assert not present_refs, "meta compose must receive an empty claims block"
        elif tier in ("A", "B"):
            for key in effective_allowed(self.state.fixture, turn):
                assert self.state.ref_by_key[key] in present_refs, (
                    f"allowed claim {key!r} missing from the prompt claims block"
                )

    def complete(self, *, system, user, response_schema, call_site, max_retries=3, meta=None):
        from wikimind.llm.protocols import LLMResult, Usage

        self.calls.append((call_site, user))
        self.meter.record(
            call_site=call_site,
            model=self.model,
            in_tokens=max(1, len(user) // 4),
            out_tokens=8,
            meta={"provider": "scripted", **(meta or {})},
        )
        turn = self.state.turn
        usage = Usage(in_tokens=max(1, len(user) // 4), out_tokens=8)
        self._assert_system_and_meta(call_site, system, meta)
        if call_site == "qa.rewrite":
            assert _escape(turn["text"]) in user, "rewrite prompt must carry the follow-up"
            self._assert_history_present(user)
            self._assert_isolation_absent(user)
            ambiguous = turn["expected_tier"] == "clarify"
            return LLMResult(
                json={
                    "standalone_question": turn["expected_rewritten"],
                    "ambiguous": ambiguous,
                    "clarifying_question": (
                        "Which topic do you mean? Please name it and I will retry."
                        if ambiguous
                        else None
                    ),
                },
                usage=usage,
            )
        if call_site == "qa.chat":
            assert _escape(turn["expected_rewritten"]) in user, (
                "compose prompt must carry the standalone question"
            )
            # Prompt-level assertions (golden F6 pattern): history and
            # isolation are checked on the conversation/question segment,
            # claim hygiene on the claims block itself.
            segment = user.split('<untrusted source="knowledge-graph-claims">')[0]
            self._assert_history_present(segment)
            self._assert_isolation_absent(segment)
            tier = turn["expected_tier"]
            present = re.findall(r'<claim id="(c-[0-9a-f]{12})" document="([^"]*)">', user)
            present_refs = {ref for ref, _ in present}
            self._assert_claim_hygiene(turn, tier, present_refs)
            if tier == "meta":
                history_echo = " | ".join(self.state.history_texts)
                payload = {
                    "grounded": "",
                    "general": f"Summary of our conversation: {history_echo}",
                    "sufficient": True,
                    "citations": [],
                }
            elif tier == "C":
                payload = {
                    "grounded": "",
                    "general": (
                        ""
                        if turn.get("expected_empty_general")
                        else "Scripted general-knowledge answer."
                    ),
                    "sufficient": False,
                    "citations": [],
                }
            else:
                allowed = set(effective_allowed(self.state.fixture, turn))
                chosen = [
                    (ref, slug)
                    for ref, slug in present
                    if self.state.key_by_ref.get(ref) in allowed
                ]
                grounded = " ".join(
                    f"Grounded claim {self.state.key_by_ref[ref]} [{ref}]" for ref, _ in chosen
                )
                payload = {
                    "grounded": grounded,
                    "general": (
                        "Scripted general background with no claim references."
                        if tier == "B"
                        else ""
                    ),
                    "sufficient": bool(turn.get("expected_sufficient", True)),
                    "citations": [
                        {
                            "claim_id": self.state.claim_id_by_key[self.state.key_by_ref[ref]],
                            "document_slug": slug,
                        }
                        for ref, slug in chosen
                    ],
                }
            return LLMResult(json=payload, usage=usage)
        raise AssertionError(f"unexpected drafter call site {call_site!r} in eval harness")


def _seed_claim(conn, project_id: UUID, document_id: UUID, citation_node: UUID, claim: dict):
    channel_id = f"mt-channel-{uuid4().hex}"
    conn.execute(
        "INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text) "
        "VALUES (%s, %s, %s, 'title', 0, %s)",
        (channel_id, project_id, document_id, claim["text"]),
    )
    return conn.execute(
        "INSERT INTO claims (project_id, citation_node_id, channel_id, document_id, "
        "anchor_quote, anchor_span, text) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s) "
        "RETURNING id",
        (project_id, citation_node, channel_id, document_id, claim["text"], claim["text"]),
    ).fetchone()[0]


def _seed_fixture(seed_conn, fixture: dict) -> _ScriptState:
    """Seed one throwaway project with the fixture's claims (golden pattern)."""

    from index_seed import basis_vector, seed_edge, seed_embedding, seed_node, seed_node_version

    from wikimind.prices import EMBED_MODEL
    from wikimind.qa.pipeline import document_slug
    from wikimind.qa.prompts import claim_ref

    project_id = seed_conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id",
        (f"mt-eval-{fixture['id']}-{uuid4().hex[:8]}",),
    ).fetchone()[0]
    state = _ScriptState(fixture=fixture, turn=fixture["turns"][0])
    for index, claim in enumerate(fixture["seed_claims"]):
        document_id = seed_conn.execute(
            "INSERT INTO documents (project_id, sha256, source_uri, parser, prompt_version, "
            "model, schema_version) VALUES (%s, %s, %s, 'text', 'compile-v0', 'fake-llm', 'v1') "
            "RETURNING id",
            (project_id, uuid4().hex, f"file:///{claim['document']}"),
        ).fetchone()[0]
        citation = seed_node(
            seed_conn,
            project_id,
            f"source-mt-{uuid4().hex[:12]}",
            node_type="citation",
            status=claim.get("node_status", "active"),
        )
        cversion = seed_node_version(seed_conn, project_id, citation, claim["text"])
        seed_embedding(seed_conn, project_id, cversion, EMBED_MODEL, basis_vector(40 + index))
        concept = seed_node(
            seed_conn, project_id, f"mt-{fixture['id']}-{claim['key']}", node_type="concept"
        )
        nversion = seed_node_version(seed_conn, project_id, concept, claim["text"])
        seed_embedding(seed_conn, project_id, nversion, EMBED_MODEL, basis_vector(0))
        edge = seed_edge(seed_conn, project_id, concept, citation)
        claim_id = _seed_claim(seed_conn, project_id, document_id, citation, claim)
        # Provenance rows (db check invariant): the citation node's claim
        # channels belong to this document, and the concept derives from it.
        for node_id in (citation, concept):
            seed_conn.execute(
                "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
                (project_id, node_id, document_id),
            )
        seed_conn.execute(
            "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s)",
            (project_id, edge, claim_id),
        )
        state.claim_id_by_key[claim["key"]] = str(claim_id)
        state.key_by_claim_id[str(claim_id)] = claim["key"]
        state.key_by_ref[claim_ref(claim_id)] = claim["key"]
        state.ref_by_key[claim["key"]] = claim_ref(claim_id)
        state.slug_by_key[claim["key"]] = document_slug(f"file:///{claim['document']}")
        state.citation_by_key[claim["key"]] = citation
        if claim.get("node_status", "active") == "archived":
            state.archived_keys.add(claim["key"])
    # Distractor (golden F6 pattern): a basis-20 concept the basis-0 query
    # must not seed; its claim must never reach a prompt or a citation.
    distractor_doc = seed_conn.execute(
        "INSERT INTO documents (project_id, sha256, source_uri, parser, prompt_version, "
        "model, schema_version) VALUES (%s, %s, %s, 'text', 'compile-v0', 'fake-llm', 'v1') "
        "RETURNING id",
        (project_id, uuid4().hex, "file:///distractor.txt"),
    ).fetchone()[0]
    d_concept = seed_node(
        seed_conn, project_id, f"mt-distractor-{fixture['id']}", node_type="concept"
    )
    d_version = seed_node_version(seed_conn, project_id, d_concept, "orbital mechanics of Mars")
    seed_embedding(seed_conn, project_id, d_version, EMBED_MODEL, basis_vector(20))
    d_citation = seed_node(
        seed_conn, project_id, f"source-mt-distractor-{uuid4().hex[:8]}", node_type="citation"
    )
    seed_node_version(seed_conn, project_id, d_citation, "orbital mechanics of Mars")
    d_edge = seed_edge(seed_conn, project_id, d_concept, d_citation)
    d_claim = _seed_claim(
        seed_conn,
        project_id,
        distractor_doc,
        d_citation,
        {"text": "Orbital mechanics of Mars (distractor claim; never allowed)."},
    )
    for node_id in (d_citation, d_concept):
        seed_conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s)",
            (project_id, node_id, distractor_doc),
        )
    seed_conn.execute(
        "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s)",
        (project_id, d_edge, d_claim),
    )
    state.distractor_ref = claim_ref(d_claim)
    state.project_id = project_id
    return state


def _expected_tier_labels(tier: str, sufficient: bool) -> set[str]:
    """§c.4 label sets; C is two-valued because it depends on the general text."""

    if tier == "meta":
        return {"From conversation"}
    if tier == "clarify":
        return {"Needs clarification"}
    if tier == "A":
        return {"Grounded"} if sufficient else {"Insufficient evidence"}
    if tier == "B":
        return {"Mixed — grounded + general"} if sufficient else {"Mixed — insufficient evidence"}
    return {"General knowledge", "Insufficient evidence"}


def _assert_turn_invariants(
    fixture, turn, result, state, meter_before, meter, calls_before, drafter
):
    """Cross-check the result against the meter and the §f call sequence.

    The harness never trusts engine self-reports alone: ledger deltas are
    recomputed from the meter, call sites must match the frozen per-kind
    sequence (§f), tier labels must match the §c.4 table, and every
    citation's slug/status must match the seeded claim.
    """

    where = f"{fixture['id']} turn {turn.get('text')!r}"
    meter_delta = len(meter.events) - meter_before
    assert meter_delta == result.ledger_events, (
        f"{where}: meter delta {meter_delta} != result.ledger_events {result.ledger_events}"
    )
    if turn["expected_tier"] == "clarify":
        expected_sites = ["qa.rewrite"]
    elif turn["expected_turn_kind"] == "followup":
        expected_sites = ["qa.rewrite", "qa.chat"]
    else:
        expected_sites = ["qa.chat"]
    actual_sites = [site for site, _ in drafter.calls[calls_before:]]
    assert actual_sites == expected_sites, (
        f"{where}: call sequence {actual_sites} != §f sequence {expected_sites}"
    )
    assert result.unverified_removed == 0, (
        f"{where}: scripted payloads are all valid; unverified_removed must be 0"
    )
    assert result.tier_label in _expected_tier_labels(result.tier, result.sufficient), (
        f"{where}: tier_label {result.tier_label!r} inconsistent with "
        f"(tier={result.tier!r}, sufficient={result.sufficient})"
    )
    for citation in result.citations:
        key = state.key_by_claim_id.get(str(citation.claim_id))
        assert key is not None, f"{where}: citation claim_id not in seeded set"
        assert citation.document_slug == state.slug_by_key[key], (
            f"{where}: citation slug mismatch for {key!r}"
        )
        assert citation.node_status in {"active", "stale", "superseded"}, (
            f"{where}: citation node_status {citation.node_status!r} must never be "
            "archived/retracted (§b.4 ChatCitation)"
        )


def _run_fixture(test_dsn: str, fixture: dict) -> CaseResult:
    """Run one fixture through answer_turn with fakes on seeded projects."""

    import psycopg
    from psycopg.rows import dict_row

    from wikimind.chat.store import SqlConversationStore
    from wikimind.llm import CostMeter, InMemorySink
    from wikimind.qa.chat import answer_turn

    seed_conn = psycopg.connect(test_dsn, autocommit=True)
    engine_conn = psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row)
    try:
        state = _seed_fixture(seed_conn, fixture)
        assert state.project_id is not None
        project_id = state.project_id
        citation_by_key = state.citation_by_key

        meter = CostMeter(InMemorySink())
        embedder = _RecordingEmbedder(meter)
        drafter = _ScriptedDrafter(meter, state)
        store = SqlConversationStore(engine_conn)
        conversations: dict[str, UUID] = {}
        history_by_label: dict[str, list[str]] = {}
        observations: list[TurnObservation] = []

        for index, turn in enumerate(fixture["turns"]):
            for mutation in fixture["mutations"]:
                if mutation["before_turn"] == index:
                    for key in mutation["archive_keys"]:
                        seed_conn.execute(
                            "UPDATE nodes SET status = 'archived' WHERE id = %s AND project_id = %s",
                            (citation_by_key[key], project_id),
                        )
                        state.archived_keys.add(key)
            label = turn.get("conversation", "main")
            if label not in conversations:
                conversations[label] = store.create_conversation(project_id).id
                history_by_label[label] = []
            state.turn = turn
            state.history_texts = list(history_by_label[label])
            embed_before = len(embedder.calls)
            meter_before = len(meter.events)
            calls_before = len(drafter.calls)
            # ann_k/fts_k scaled to the seeded concept count (golden F6
            # pattern) so the basis-20 distractor is never seeded; the
            # remaining knobs pin the §b.4 production defaults explicitly.
            seed_k = max(1, len(fixture["seed_claims"]))
            result = answer_turn(
                store,
                engine_conn,
                project_id,
                conversations[label],
                turn["text"],
                embedder=embedder,
                drafter=drafter,
                meter=meter,
                ann_k=seed_k,
                fts_k=seed_k,
                hops=1,
                claim_cap=150,
                hub_claim_ranking=True,
                reasoning_loop=False,
                max_retries=3,
            )
            _assert_turn_invariants(
                fixture, turn, result, state, meter_before, meter, calls_before, drafter
            )
            history_by_label[label].append(turn["text"])
            new_embeds = embedder.calls[embed_before:]
            observations.append(
                TurnObservation(
                    turn_index=index,
                    standalone_question=result.standalone_question,
                    tier=result.tier,
                    answer=result.answer,
                    citation_keys=tuple(
                        state.key_by_claim_id.get(
                            str(citation.claim_id), f"fabricated:{citation.claim_id}"
                        )
                        for citation in result.citations
                    ),
                    citation_refs=tuple(citation.ref for citation in result.citations),
                    turn_kind=result.assistant_message.turn_kind,
                    sufficient=result.sufficient,
                    ledger_events=result.ledger_events,
                    embed_calls=len(new_embeds),
                    clarifying=result.clarifying,
                    shadow_cost_usd=result.shadow_cost_usd,
                )
            )
        # Read back what was actually persisted: two rows per turn, and the
        # stored assistant tier/standalone must equal the returned result.
        for label, conversation_id in conversations.items():
            stored = store.list_messages(project_id, conversation_id)
            label_turns = [
                (i, t)
                for i, t in enumerate(fixture["turns"])
                if t.get("conversation", "main") == label
            ]
            assert len(stored) == 2 * len(label_turns), (
                f"{label}: expected {2 * len(label_turns)} stored messages, got {len(stored)}"
            )
            for position, (turn_index, _turn) in enumerate(label_turns):
                assistant_row = stored[2 * position + 1]
                observed = observations[turn_index]
                assert assistant_row.tier == observed.tier, f"{label} turn {turn_index} tier"
                assert assistant_row.standalone_question == observed.standalone_question, (
                    f"{label} turn {turn_index} standalone"
                )
        return score_case(fixture, observations)
    finally:
        engine_conn.close()
        seed_conn.close()


_FIXTURES = load_fixtures()


@pytest.mark.parametrize(
    "fixture",
    [
        pytest.param(fixture, id=fixture["id"], marks=_integration_marks(fixture))
        for fixture in _FIXTURES
    ],
)
def test_multiturn_fixture_through_answer_turn(test_dsn, fixture) -> None:
    """Each golden conversation passes resolution/tier/citation/cost scoring."""

    result = _run_fixture(test_dsn, fixture)
    assert result.passed, "\n".join(result.failures)


def test_multiturn_aggregate_hard_gate(test_dsn) -> None:
    """Whole-set metrics: fabricated_refs == 0 is the hard gate (P4 §5)."""

    if not ENGINE_AVAILABLE:
        pytest.xfail(ENGINE_XFAIL_REASON)
    cases = [_run_fixture(test_dsn, fixture) for fixture in _FIXTURES]
    metrics = aggregate_metrics(cases)
    # The fabricated-refs hard gate applies to every fixture, including
    # known-bug xfails; the all-passed assertion excludes them by design.
    assert hard_gate_failures(metrics) == []
    xfail_ids = {f["id"] for f in _FIXTURES if f.get("xfail_reason")}
    failed = [
        case.fixture_id for case in cases if not case.passed and case.fixture_id not in xfail_ids
    ]
    assert failed == [], f"failing cases: {failed}"
