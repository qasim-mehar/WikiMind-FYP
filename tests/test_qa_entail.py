"""P2 answer-time claim-support tests: deterministic anchor + metered judge.

No keys or network: the judge is ``FakeLLM`` and the one DB-backed test uses
the standard ``db_conn`` fixture (skips cleanly without ``WIKIMIND_DB``).
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from integrity_seed import (
    connect_db,
    seed_channel,
    seed_claim,
    seed_document,
    seed_node,
    seed_project,
)

from wikimind.llm import CostMeter, FakeLLM, InMemorySink, RetryExhaustedError
from wikimind.qa.entail import (
    DEFAULT_SUPPORT_MAX_CLAIMS,
    LEXICAL_OVERLAP_THRESHOLD,
    ClaimEvidence,
    SupportChecker,
    SupportPolicy,
    SupportStatus,
    SupportTarget,
    anchor_contained,
    check_support,
    content_tokens,
    lexical_overlap,
    load_claim_evidence,
    resolve_policy,
    sentence_overlap,
    sentences_for_ref,
    split_sentences,
)
from wikimind.qa.prompts import CALL_SITE_ENTAIL


def _target(
    text: str = "The Transformer uses attention.",
    *,
    ref: str | None = None,
    claim_id: UUID | None = None,
) -> SupportTarget:
    cid = claim_id or uuid4()
    return SupportTarget(ref=ref or f"c-{cid.hex[:12]}", claim_id=str(cid), text=text)


def _evidence(
    target: SupportTarget,
    *,
    channel_text: str | None = None,
    anchor_quote: str | None = None,
) -> dict[UUID, ClaimEvidence]:
    claim_uuid = UUID(target.claim_id)
    return {
        claim_uuid: ClaimEvidence(
            claim_id=claim_uuid,
            anchor_quote=anchor_quote if anchor_quote is not None else target.text,
            channel_text=channel_text if channel_text is not None else target.text,
        )
    }


# --- deterministic helpers ----------------------------------------------------


def test_content_tokens_drops_stopwords_and_short_tokens() -> None:
    assert content_tokens("The Transformer is a model") == {"transformer", "model"}


def test_lexical_overlap_bounds() -> None:
    assert (
        lexical_overlap("The Transformer uses attention.", "Attention uses the Transformer.") == 1.0
    )
    assert lexical_overlap("Quantum entanglement", "The Transformer uses attention.") == 0.0
    assert lexical_overlap("!!!", "anything") == 1.0  # no content tokens: no downgrade


def test_split_sentences_and_pairing() -> None:
    answer = "First fact [c-aaaa1111]. Second fact [c-bbbb2222, c-aaaa1111]."
    assert split_sentences(answer) == (
        "First fact [c-aaaa1111].",
        "Second fact [c-bbbb2222, c-aaaa1111].",
    )
    assert sentences_for_ref(answer, "c-aaaa1111") == (
        "First fact [c-aaaa1111].",
        "Second fact [c-bbbb2222, c-aaaa1111].",
    )
    # unique-prefix citation form matches the full ref
    assert sentences_for_ref(answer, "c-aaaa11111111") == (
        "First fact [c-aaaa1111].",
        "Second fact [c-bbbb2222, c-aaaa1111].",
    )
    assert sentences_for_ref(answer, "c-cccc3333") == ()


def test_citation_only_sentence_has_no_checkable_content() -> None:
    target = _target()
    report = check_support(
        [target],
        answer=f"[{target.ref}]",
        evidence=_evidence(target),
        policy=SupportPolicy.ANCHOR,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNVERIFIABLE]
    assert "no checkable content" in report.verdicts[0].reason


def test_sentence_overlap_ignores_citation_refs() -> None:
    sentence = "The Transformer uses attention [c-1234abcd]."
    assert sentence_overlap(sentence, "The Transformer uses attention.") == 1.0
    # Without stripping, the hex ref would count as an uncovered content token.
    assert lexical_overlap(sentence, "The Transformer uses attention.") < 1.0


def test_anchor_contained_uses_parse_normalization() -> None:
    channel = "We propose the Transformer.\n It is based solely on attention."
    assert anchor_contained("Transformer. It is based", channel)
    assert anchor_contained("  We   propose the Transformer.  ", channel)
    assert not anchor_contained("", channel)
    assert not anchor_contained("recurrence", channel)


def test_resolve_policy() -> None:
    assert resolve_policy(None) is SupportPolicy.OFF
    assert resolve_policy("anchor") is SupportPolicy.ANCHOR
    assert resolve_policy(SupportPolicy.JUDGE) is SupportPolicy.JUDGE
    with pytest.raises(ValueError, match="support policy"):
        resolve_policy("bogus")


# --- anchor layer -------------------------------------------------------------


def test_anchor_policy_supported_when_anchor_valid_and_lexically_connected() -> None:
    target = _target()
    report = check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence=_evidence(target),
        policy=SupportPolicy.ANCHOR,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.SUPPORTED]
    assert report.stripped_refs == ()
    assert report.judge_calls == 0


def test_anchor_policy_unsupported_when_anchor_missing_from_channel() -> None:
    target = _target()
    report = check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence=_evidence(target, channel_text="unrelated source text"),
        policy=SupportPolicy.ANCHOR,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNSUPPORTED]
    assert report.stripped_refs == (target.ref,)


def test_anchor_policy_unverifiable_without_evidence() -> None:
    target = _target()
    report = check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence={},
        policy=SupportPolicy.ANCHOR,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNVERIFIABLE]


def test_lexical_guard_downgrades_to_unverifiable() -> None:
    target = _target("The Transformer uses attention.")
    report = check_support(
        [target],
        answer=f"Quantum entanglement is spooky [{target.ref}].",
        evidence=_evidence(target),
        policy=SupportPolicy.ANCHOR,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNVERIFIABLE]
    assert "lexical overlap" in report.verdicts[0].reason


def test_worst_sentence_wins_for_one_citation() -> None:
    target = _target()
    answer = (
        f"The Transformer uses attention [{target.ref}]. "
        f"Quantum entanglement is spooky [{target.ref}]."
    )
    report = check_support(
        [target], answer=answer, evidence=_evidence(target), policy=SupportPolicy.ANCHOR
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNVERIFIABLE]


# --- judge layer --------------------------------------------------------------


def test_off_policy_does_nothing() -> None:
    target = _target()
    report = check_support(
        [target],
        answer=f"x [{target.ref}]",
        evidence=_evidence(target),
        policy=SupportPolicy.OFF,
    )
    assert report.verdicts == () and report.judge_calls == 0


def test_judge_policy_requires_a_judge() -> None:
    target = _target()
    with pytest.raises(ValueError, match="judge"):
        check_support(
            [target],
            answer=f"x [{target.ref}]",
            evidence=_evidence(target),
            policy=SupportPolicy.JUDGE,
        )


def test_judge_policy_supported_and_unsupported() -> None:
    yes, no = _target(), _target()
    judge = FakeLLM(
        [
            {"supported": True, "reason": "entailed"},
            {"supported": False, "reason": "different number"},
        ]
    )
    report = check_support(
        [yes, no],
        answer=f"The Transformer uses attention [{yes.ref}]. The Transformer uses attention [{no.ref}].",
        evidence={**_evidence(yes), **_evidence(no)},
        policy=SupportPolicy.JUDGE,
        judge=judge,
    )
    assert [v.status for v in report.verdicts] == [
        SupportStatus.SUPPORTED,
        SupportStatus.UNSUPPORTED,
    ]
    assert report.judge_calls == 2
    assert [call.call_site for call in judge.calls] == [CALL_SITE_ENTAIL, CALL_SITE_ENTAIL]


def test_judge_failure_is_unverifiable_and_never_upgrades() -> None:
    target = _target()
    judge = FakeLLM([RetryExhaustedError("OpenRouter judge call failed: HTTP 429")])
    report = check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence=_evidence(target),
        policy=SupportPolicy.JUDGE,
        judge=judge,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNVERIFIABLE]
    assert "judge unavailable" in report.verdicts[0].reason


def test_judge_is_not_called_when_anchor_fails() -> None:
    target = _target()
    judge = FakeLLM([{"supported": True, "reason": "would upgrade if allowed"}])
    report = check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence=_evidence(target, channel_text="unrelated source text"),
        policy=SupportPolicy.JUDGE,
        judge=judge,
    )
    assert [v.status for v in report.verdicts] == [SupportStatus.UNSUPPORTED]
    assert judge.calls == []  # support can only remove/downgrade, never upgrade


def test_judge_calls_are_capped_and_capped_claims_are_unverifiable() -> None:
    first, second = _target(), _target()
    judge = FakeLLM([{"supported": True, "reason": "ok"}])
    report = check_support(
        [first, second],
        answer=f"The Transformer uses attention [{first.ref}]. The Transformer uses attention [{second.ref}].",
        evidence={**_evidence(first), **_evidence(second)},
        policy=SupportPolicy.JUDGE,
        judge=judge,
        max_claims=1,
    )
    assert report.judge_calls == 1
    assert report.verdicts[0].status is SupportStatus.SUPPORTED
    assert report.verdicts[1].status is SupportStatus.UNVERIFIABLE
    assert "cap" in report.verdicts[1].reason


def test_judge_call_is_metered_at_qa_entail() -> None:
    target = _target()
    meter = CostMeter(InMemorySink())
    judge = FakeLLM([{"supported": True, "reason": "ok"}], meter=meter)
    check_support(
        [target],
        answer=f"The Transformer uses attention [{target.ref}].",
        evidence=_evidence(target),
        policy=SupportPolicy.JUDGE,
        judge=judge,
    )
    assert [event.call_site for event in meter.events] == [CALL_SITE_ENTAIL]
    assert meter.total_shadow_cost_usd >= 0.0


def test_report_counts() -> None:
    supported, unsupported = _target(), _target()
    judge = FakeLLM([{"supported": True, "reason": "ok"}, {"supported": False, "reason": "no"}])
    report = check_support(
        [supported, unsupported],
        answer=f"The Transformer uses attention [{supported.ref}]. The Transformer uses attention [{unsupported.ref}].",
        evidence={**_evidence(supported), **_evidence(unsupported)},
        policy=SupportPolicy.JUDGE,
        judge=judge,
    )
    counts = report.counts()
    assert counts["verified"] == 2
    assert counts["supported"] == 1
    assert counts["unsupported"] == 1
    assert counts["stripped"] == 1
    assert counts["judge_calls"] == 2


def test_defaults_are_documented_constants() -> None:
    assert DEFAULT_SUPPORT_MAX_CLAIMS == 8
    assert 0.0 < LEXICAL_OVERLAP_THRESHOLD < 1.0


# --- DB-backed evidence loading ----------------------------------------------


def test_support_checker_reads_anchor_evidence_from_db(test_dsn) -> None:
    conn = connect_db(test_dsn)
    try:
        project_id = seed_project(conn)
        document_id = seed_document(conn, project_id)
        channel_text = "We propose the Transformer, based solely on attention mechanisms."
        channel_id = seed_channel(conn, project_id, document_id, text=channel_text)
        citation = seed_node(conn, project_id, "source:anchor", node_type="citation")
        claim_id = seed_claim(
            conn,
            project_id,
            citation,
            channel_id,
            document_id,
            text="based solely on attention mechanisms",
        )
        target = SupportTarget(
            ref=f"c-{claim_id.hex[:12]}",
            claim_id=str(claim_id),
            text="based solely on attention mechanisms",
        )

        evidence = load_claim_evidence(conn, project_id, [claim_id])
        assert evidence[claim_id].anchor_quote == target.text
        assert evidence[claim_id].channel_text == channel_text

        report = SupportChecker(
            conn=conn, project_id=project_id, policy=SupportPolicy.ANCHOR
        ).check(
            answer=f"The Transformer is based solely on attention mechanisms [{target.ref}].",
            targets=[target],
        )
        assert [v.status for v in report.verdicts] == [SupportStatus.SUPPORTED]

        # Break the anchor in the channel text: support must disappear.
        conn.execute("UPDATE channels SET raw_text = 'something else' WHERE id = %s", (channel_id,))
        report = SupportChecker(
            conn=conn, project_id=project_id, policy=SupportPolicy.ANCHOR
        ).check(
            answer=f"The Transformer is based solely on attention mechanisms [{target.ref}].",
            targets=[target],
        )
        assert [v.status for v in report.verdicts] == [SupportStatus.UNSUPPORTED]
    finally:
        conn.close()
