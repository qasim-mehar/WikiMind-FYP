"""CRM-1 P2 conversational turn engine tests — keyless fakes throughout.

Retrieval substrates are monkeypatched at the ``qa.chat`` reuse surface and
the store is a fake implementing the P1 ``ConversationStore`` protocol
shape, so no DB, keys, or network are needed. One DB-backed carry-over
fetch test skips cleanly without ``WIKIMIND_DB`` like the rest of the suite.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from wikimind.llm import (
    CostMeter,
    FakeLLM,
    InMemorySink,
    RetryExhaustedError,
    Usage,
)
from wikimind.prices import EMBED_MODEL, FAKE_LLM_MODEL
from wikimind.qa import chat, entail
from wikimind.qa.chat import (
    INSUFFICIENT_ANSWER,
    Message,
    StoredCitation,
    answer_turn,
    classify_turn,
    rewrite_followup,
    tier_label_for,
)
from wikimind.qa.entail import ClaimEvidence
from wikimind.qa.errors import AnswerGenerationError
from wikimind.qa.pipeline import ClaimRecord
from wikimind.qa.prompts import CALL_SITE_EMBED, claim_ref

PROJECT_ID = UUID("11111111-1111-1111-1111-111111111111")
CONVERSATION_ID = UUID("22222222-2222-2222-2222-222222222222")


def _msg(
    seq: int,
    role: str,
    content: str,
    *,
    citations: tuple[StoredCitation, ...] = (),
    tier: str | None = None,
    sufficient: bool | None = None,
) -> Message:
    return Message(
        id=uuid4(),
        project_id=PROJECT_ID,
        conversation_id=CONVERSATION_ID,
        seq=seq,
        role=role,
        content=content,
        turn_kind=None,
        standalone_question=None,
        tier=tier,
        sufficient=sufficient,
        citations=citations,
        created_at=datetime.now(UTC),
    )


def _record(
    text: str = "Attention uses soft alignment.",
    slug: str = "attention-paper",
    *,
    claim_id: UUID | None = None,
    status: str = "active",
) -> ClaimRecord:
    cid = claim_id or uuid4()
    return ClaimRecord(
        ref=claim_ref(cid), claim_id=cid, text=text, document_slug=slug, node_status=status
    )


def _chat_payload(
    grounded: str = "",
    general: str = "",
    *,
    sufficient: bool = True,
    citations: tuple[dict, ...] = (),
) -> dict:
    return {
        "grounded": grounded,
        "general": general,
        "sufficient": sufficient,
        "citations": list(citations),
    }


def _citation(claim_id: str, slug: str) -> dict:
    return {"claim_id": claim_id, "document_slug": slug}


class FakeStore:
    """Minimal ConversationStore fake (P1 protocol shape) recording turns."""

    def __init__(self, context=None, *, load_error: Exception | None = None) -> None:
        self._context = context
        self._load_error = load_error
        self.load_calls: list[dict] = []
        self.append_calls: list[dict] = []
        seqs = [m.seq for m in context.messages] if context is not None else []
        self._next_seq = (max(seqs) + 1) if seqs else 1

    def load_context(self, project_id, conversation_id, *, max_turns=12):
        self.load_calls.append(
            {"project_id": project_id, "conversation_id": conversation_id, "max_turns": max_turns}
        )
        if self._load_error is not None:
            raise self._load_error
        return self._context

    def append_turn(
        self,
        project_id,
        conversation_id,
        *,
        user_content,
        turn_kind,
        assistant_content,
        standalone_question,
        tier,
        sufficient,
        citations=(),
    ):
        call = {
            "project_id": project_id,
            "conversation_id": conversation_id,
            "user_content": user_content,
            "turn_kind": turn_kind,
            "assistant_content": assistant_content,
            "standalone_question": standalone_question,
            "tier": tier,
            "sufficient": sufficient,
            "citations": tuple(citations),
        }
        self.append_calls.append(call)
        user_seq = self._next_seq
        assistant_seq = self._next_seq + 1
        self._next_seq += 2
        user_message = _msg(user_seq, "user", user_content)
        assistant_message = _msg(
            assistant_seq,
            "assistant",
            assistant_content,
            citations=tuple(citations),
            tier=tier,
            sufficient=sufficient,
        )
        return user_message, assistant_message

    def list_proposals(self, project_id, conversation_id, *, status=None):
        return []


class RecordingEmbedder:
    def __init__(self, meter: CostMeter | None = None) -> None:
        self.meter = meter
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.meter is not None:
            self.meter.record(
                call_site=CALL_SITE_EMBED,
                model=EMBED_MODEL,
                in_tokens=sum(max(1, len(t) // 4) for t in texts),
            )
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


def _patch_retrieval(monkeypatch, records, gather_calls: list | None = None) -> UUID:
    seed_id = uuid4()

    def fake_seeds(conn, project_id, vector, text, *, ann_k, fts_k):
        return [(seed_id, 1.0)]

    def fake_hops(conn, project_id, seeds, *, hops):
        return []

    def fake_gather(conn, project_id, depths, *, cap, **kwargs):
        if gather_calls is not None:
            gather_calls.append({"cap": cap, **kwargs})
        return list(records), False

    monkeypatch.setattr(chat, "seed_node_ids_with_scores", fake_seeds)
    monkeypatch.setattr(chat, "k_hop_expansion", fake_hops)
    monkeypatch.setattr(chat, "_gather_claims_page", fake_gather)
    monkeypatch.setattr(chat, "citation_hub_scores", lambda *a, **k: {})
    monkeypatch.setattr(chat, "hub_attached_claim_texts", lambda *a, **k: {})
    return seed_id


def _run_turn(
    monkeypatch,
    *,
    responses,
    retrieved=(),
    messages=(),
    summary=None,
    user_text="Tell me about attention",
    carry_over=(),
    preseed_meter: bool = False,
    support_policy: str = "off",
):
    meter = CostMeter(InMemorySink())
    before_cost = 0.0
    before_events = 0
    if preseed_meter:
        meter.record(call_site="qa.chat", model=FAKE_LLM_MODEL, in_tokens=100)
        before_cost = meter.total_shadow_cost_usd
        before_events = len(meter.events)
    fake_llm = FakeLLM(responses, meter=meter, usage=Usage(10, 5))
    embedder = RecordingEmbedder(meter)
    gather_calls: list[dict] = []
    _patch_retrieval(monkeypatch, list(retrieved), gather_calls)
    monkeypatch.setattr(
        chat,
        "_fetch_carry_over_claims",
        lambda conn, pid, msgs, cap: list(carry_over),
    )
    context = SimpleNamespace(summary=summary, messages=tuple(messages))
    store = FakeStore(context)
    result = answer_turn(
        store,
        object(),  # retrieval/carry-over are patched; conn is untouched
        PROJECT_ID,
        CONVERSATION_ID,
        user_text,
        embedder=embedder,
        drafter=fake_llm,
        meter=meter,
        support_policy=support_policy,
    )
    return SimpleNamespace(
        result=result,
        store=store,
        fake_llm=fake_llm,
        embedder=embedder,
        meter=meter,
        gather_calls=gather_calls,
        before_cost=before_cost,
        before_events=before_events,
    )


def _history() -> tuple[Message, ...]:
    return (
        _msg(1, "user", "What is Attention Is All You Need?"),
        _msg(2, "assistant", "It is the Transformer paper (arXiv:1706.03762)."),
    )


# --- classify_turn (§c.5 table) ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What are its limitations?", "standalone"),  # empty history gate
        ("Summarise above", "standalone"),  # empty history gate beats meta
    ],
)
def test_classify_empty_history_always_standalone(text, expected) -> None:
    assert classify_turn(text, ()) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Summarise above", "meta"),
        ("Please summarize what we discussed", "meta"),
        ("Repeat what we said earlier", "meta"),
        ("What have we covered?", "meta"),
        ("What have I asked?", "meta"),
        ("List the questions", "meta"),
        ("List topics", "meta"),
        ("What are its limitations?", "followup"),
        ("How does that scale?", "followup"),
        ("and in 2024?", "followup"),
        ("Also, what about cost?", "followup"),
        ("in 2024?", "followup"),
        ("Limitations?", "followup"),
        ("compare those two", "followup"),
        ("comparison of both methods", "followup"),
        ("Explain self-attention in Transformers", "standalone"),
        ("How does multi-head attention work?", "standalone"),
        ("Summarise the paper", "followup"),  # <=4 words, no referent: ellipsis
    ],
)
def test_classify_table_with_history(text, expected) -> None:
    assert classify_turn(text, _history()) == expected


def test_classify_summary_marker_counts_as_history() -> None:
    assert classify_turn("What are its limitations?", (chat._summary_marker(),)) == "followup"


# --- rewrite_followup ----------------------------------------------------------


def test_rewrite_resolves_followup_and_records_metered_call() -> None:
    meter = CostMeter(InMemorySink())
    fake = FakeLLM(
        [
            {
                "standalone_question": (
                    "What are the limitations of Attention Is All You Need (arXiv:1706.03762)?"
                ),
                "ambiguous": False,
                "clarifying_question": "should be cleared",
            }
        ],
        meter=meter,
    )
    result = rewrite_followup(
        history=_history(),
        summary=None,
        text="What are its limitations?",
        drafter=fake,
        meter=meter,
    )
    assert result == chat.RewriteResult(
        standalone_question=(
            "What are the limitations of Attention Is All You Need (arXiv:1706.03762)?"
        ),
        ambiguous=False,
        clarifying_question=None,
    )
    call = fake.calls[0]
    assert call.call_site == "qa.rewrite"
    assert call.system == chat.REWRITE_PROMPT
    assert call.response_schema is chat.RewritePayload
    assert call.meta == {"arm": "chat", "prompt_version": "qa-rewrite-v1"}
    assert [event.call_site for event in meter.events] == ["qa.rewrite"]


def test_rewrite_ambiguous_clamps_to_trimmed_raw_and_fallback_question() -> None:
    fake = FakeLLM(
        [{"standalone_question": "ignored", "ambiguous": True, "clarifying_question": None}]
    )
    result = rewrite_followup(
        history=_history(),
        summary=None,
        text="  What about it?  ",
        drafter=fake,
        meter=CostMeter(InMemorySink()),
    )
    assert result.ambiguous is True
    assert result.standalone_question == "What about it?"
    assert result.clarifying_question == "Which topic do you mean? Please name it and I will retry."


def test_rewrite_retries_once_on_validation_failure() -> None:
    fake = FakeLLM(
        [
            {"nope": 1},
            {"standalone_question": "Q?", "ambiguous": False, "clarifying_question": None},
        ]
    )
    result = rewrite_followup(
        history=_history(),
        summary=None,
        text="and then?",
        drafter=fake,
        meter=CostMeter(InMemorySink()),
    )
    assert result.standalone_question == "Q?"
    assert len(fake.calls) == 2
    assert "did not match the required JSON shape" in fake.calls[1].user


# --- answer_turn: followup / bearer cases ---------------------------------------


def test_followup_turn_retrieves_on_rewritten_standalone(monkeypatch) -> None:
    record = _record()
    standalone = "What are the limitations of Attention Is All You Need (arXiv:1706.03762)?"
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="What are its limitations?",
        retrieved=[record],
        responses=[
            {"standalone_question": standalone, "ambiguous": False, "clarifying_question": None},
            _chat_payload(
                f"Limitations exist [{record.ref}].",
                citations=(_citation(record.ref, record.document_slug),),
            ),
        ],
    )
    result = run.result
    assert run.embedder.calls == [[standalone]]  # question embedded exactly once
    assert result.standalone_question == standalone
    assert result.tier == "A"
    assert result.tier_label == "Grounded"
    assert result.sufficient is True
    assert [c.claim_id for c in result.citations] == [str(record.claim_id)]
    assert result.citations[0].ref == record.ref
    assert result.clarifying is False
    append = run.store.append_calls[0]
    assert append["user_content"] == "What are its limitations?"
    assert append["turn_kind"] == "followup"
    assert append["standalone_question"] == standalone
    assert append["tier"] == "A"
    compose_user = run.fake_llm.calls[1].user
    assert f"<question>\n{standalone}\n</question>" in compose_user
    assert "What is Attention Is All You Need?" in compose_user  # conversation block
    assert run.fake_llm.calls[1].call_site == "qa.chat"
    assert run.fake_llm.calls[1].meta == {"arm": "chat", "prompt_version": "qa-v1"}
    # Per-turn deltas equal the fresh meter totals.
    assert result.ledger_events == len(run.meter.events)
    assert result.shadow_cost_usd == run.meter.total_shadow_cost_usd
    assert [e.call_site for e in run.meter.events] == ["qa.rewrite", "embed.query", "qa.chat"]


def test_compare_turn_pulls_both_prior_topics(monkeypatch) -> None:
    record = _record()
    standalone = "Compare Attention Is All You Need (arXiv:1706.03762) and BERT (arXiv:1810.04805)"
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="compare those two",
        retrieved=[record],
        responses=[
            {"standalone_question": standalone, "ambiguous": False, "clarifying_question": None},
            _chat_payload(
                f"They differ [{record.ref}].",
                citations=(_citation(record.ref, record.document_slug),),
            ),
        ],
    )
    assert run.embedder.calls == [[standalone]]
    assert run.result.standalone_question == standalone
    assert run.fake_llm.calls[0].call_site == "qa.rewrite"


def test_ambiguous_followup_is_clarify_turn_without_retrieval(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        messages=(),
        summary="Discussed Attention Is All You Need.",
        user_text="What are its limitations?",
        retrieved=[_record()],
        responses=[{"standalone_question": "echo", "ambiguous": True, "clarifying_question": None}],
    )
    result = run.result
    assert result.tier == "clarify"
    assert result.tier_label == "Needs clarification"
    assert result.sufficient is False
    assert result.clarifying is True
    assert result.citations == ()
    assert result.answer == "Which topic do you mean? Please name it and I will retry."
    assert result.standalone_question == "What are its limitations?"
    assert run.embedder.calls == []  # clarify bills no embeddings
    assert run.gather_calls == []
    assert len(run.fake_llm.calls) == 1  # rewrite only, no compose
    assert run.store.append_calls[0]["tier"] == "clarify"


def test_pronoun_with_empty_history_and_no_summary_retrieves_raw(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        messages=(),
        summary=None,
        user_text="What are its limitations?",
        retrieved=[],
        responses=[_chat_payload(sufficient=True)],
    )
    assert run.embedder.calls == [["What are its limitations?"]]
    assert run.result.tier == "C"
    assert run.result.answer == INSUFFICIENT_ANSWER


# --- carry-over ------------------------------------------------------------------


def test_carry_over_active_claim_reserved_ahead_of_retrieved(monkeypatch) -> None:
    prior = _record(text="Prior finding.", slug="prior-doc")
    retrieved = _record(text="Retrieved finding.", slug="retrieved-doc")
    messages = (
        _msg(1, "user", "Earlier question"),
        _msg(
            2,
            "assistant",
            "Earlier answer",
            citations=(StoredCitation(str(prior.claim_id), "prior-doc"),),
        ),
    )
    run = _run_turn(
        monkeypatch,
        messages=messages,
        user_text="Tell me more about attention",
        retrieved=[retrieved],
        carry_over=[prior],
        responses=[
            _chat_payload(
                f"Prior finding [{prior.ref}] and retrieved [{retrieved.ref}].",
                citations=(
                    _citation(prior.ref, "prior-doc"),
                    _citation(retrieved.ref, "retrieved-doc"),
                ),
            )
        ],
    )
    compose_user = run.fake_llm.calls[0].user
    assert compose_user.index(f'<claim id="{prior.ref}"') < compose_user.index(
        f'<claim id="{retrieved.ref}"'
    )
    # Retrieved fetch asks for a full cap; dedup + slicing to claim_cap
    # happens after carry-over reservation, so duplicates never waste slots.
    assert run.gather_calls[0]["cap"] == 150
    assert {c.claim_id for c in run.result.citations} == {
        str(prior.claim_id),
        str(retrieved.claim_id),
    }


def test_carry_over_deduped_against_retrieved(monkeypatch) -> None:
    prior = _record()
    run = _run_turn(
        monkeypatch,
        messages=(
            _msg(1, "user", "q"),
            _msg(
                2,
                "assistant",
                "a",
                citations=(StoredCitation(str(prior.claim_id), prior.document_slug),),
            ),
        ),
        user_text="Tell me more about attention",
        retrieved=[prior],
        carry_over=[prior],
        responses=[
            _chat_payload(
                f"Fact [{prior.ref}].",
                citations=(_citation(prior.ref, prior.document_slug),),
            )
        ],
    )
    compose_user = run.fake_llm.calls[0].user
    assert compose_user.count(f'<claim id="{prior.ref}"') == 1
    assert len(run.result.citations) == 1


def test_carry_over_candidate_ids_newest_first_deduped() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    messages = (
        _msg(
            1,
            "assistant",
            "old",
            citations=(StoredCitation(str(a), "a"), StoredCitation(str(b), "b")),
        ),
        _msg(
            3,
            "assistant",
            "new",
            citations=(
                StoredCitation(str(c), "c"),
                StoredCitation(str(a), "a"),
                StoredCitation("not-a-uuid", "bad"),
            ),
        ),
    )
    # Newest message first (its citations reversed), duplicates/bad ids dropped.
    assert chat._carry_over_candidate_ids(messages) == [a, c, b]


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, rows):
        self._rows = rows
        self.calls: list[tuple] = []

    def execute(self, query, params=()):
        self.calls.append((query, params))
        return _FakeResult(self._rows)


def test_fetch_carry_over_claims_maps_rows_and_preserves_order() -> None:
    active_id, other_id = uuid4(), uuid4()
    messages = (
        _msg(
            1,
            "assistant",
            "old",
            citations=(
                StoredCitation(str(other_id), "other"),
                StoredCitation(str(active_id), "attn"),
            ),
        ),
    )
    # The real query filters archived/retracted out; the fake conn returns
    # only the active row, simulating that read-time status re-check.
    conn = _FakeConn([(active_id, "Active text.", "papers/attention.pdf", "active")])
    records = chat._fetch_carry_over_claims(conn, PROJECT_ID, messages, cap=20)
    assert [r.claim_id for r in records] == [active_id]
    assert records[0].document_slug == "attention"
    assert records[0].ref == claim_ref(active_id)
    assert records[0].node_status == "active"
    assert conn.calls[0][1][0] == PROJECT_ID
    assert conn.calls[0][1][1] == [active_id, other_id]
    # The status re-check is enforced in SQL, not by the fake's omission.
    assert "cn.status <> ALL" in conn.calls[0][0]
    assert conn.calls[0][1][2] == ["archived", "retracted"]


def test_fetch_carry_over_claims_rechecks_node_status_db(db_conn) -> None:
    from index_seed import seed_node

    project_id = db_conn.execute(
        "INSERT INTO projects (name) VALUES (%s) RETURNING id", (f"carry-{uuid4().hex[:8]}",)
    ).fetchone()[0]
    document_id = db_conn.execute(
        """
        INSERT INTO documents
            (project_id, sha256, source_uri, parser, prompt_version, model, schema_version)
        VALUES (%s, %s, %s, 'text', 'compile-v0', 'fake-llm', 'v1')
        RETURNING id
        """,
        (project_id, uuid4().hex, "file:///fixtures/carry.pdf"),
    ).fetchone()[0]
    node_id = seed_node(db_conn, project_id, f"source:{uuid4().hex[:8]}", node_type="citation")
    channel_id = f"carry-channel-{uuid4().hex}"
    db_conn.execute(
        "INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text) "
        "VALUES (%s, %s, %s, 'title', 0, %s)",
        (channel_id, project_id, document_id, "Carried claim"),
    )
    claim_id = db_conn.execute(
        "INSERT INTO claims (project_id, citation_node_id, channel_id, document_id, "
        "anchor_quote, anchor_span, text) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s) "
        "RETURNING id",
        (project_id, node_id, channel_id, document_id, "Carried claim", "Carried claim"),
    ).fetchone()[0]
    messages = (_msg(1, "assistant", "a", citations=(StoredCitation(str(claim_id), "carry"),)),)

    records = chat._fetch_carry_over_claims(db_conn, project_id, messages, cap=20)
    assert [r.claim_id for r in records] == [claim_id]
    assert records[0].document_slug == "carry"

    db_conn.execute("UPDATE nodes SET status = 'archived' WHERE id = %s", (node_id,))
    assert chat._fetch_carry_over_claims(db_conn, project_id, messages, cap=20) == []


# --- tiers (§c.4) -----------------------------------------------------------------


def test_tier_c_general_zero_citations_no_refs(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        retrieved=[_record()],
        responses=[_chat_payload(general="Gravity pulls objects together.", sufficient=True)],
    )
    result = run.result
    assert result.tier == "C"
    assert result.tier_label == "General knowledge"
    assert result.sufficient is False  # forced, model said True
    assert result.citations == ()
    assert result.answer == "Gravity pulls objects together."
    assert "c-" not in result.answer
    assert run.store.append_calls[0]["citations"] == ()


def test_tier_c_insufficient_exact_text(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        retrieved=[],
        responses=[_chat_payload(sufficient=True)],
    )
    assert run.result.tier == "C"
    assert run.result.tier_label == "Insufficient evidence"
    assert run.result.answer == INSUFFICIENT_ANSWER
    assert run.result.citations == ()


def test_tier_a_insufficient_evidence_label(monkeypatch) -> None:
    record = _record()
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        responses=[
            _chat_payload(
                f"Partial fact [{record.ref}].",
                sufficient=False,
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.tier == "A"
    assert run.result.tier_label == "Insufficient evidence"
    assert run.result.sufficient is False
    assert len(run.result.citations) == 1


def test_tier_b_mixed_and_invented_refs_stripped_and_counted(monkeypatch) -> None:
    record = _record()
    fake_ref = "c-deadbeef"
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        responses=[
            _chat_payload(
                f"Real fact [{record.ref}] and invented [{fake_ref}].",
                general="Background note [c-1234abcd].",
                citations=(
                    _citation(record.ref, record.document_slug),
                    _citation(fake_ref, "made-up-source"),
                ),
            )
        ],
    )
    result = run.result
    assert result.tier == "B"
    assert result.tier_label == "Mixed — grounded + general"
    assert result.unverified_removed == 2  # one grounded fabrication + one general ref
    assert fake_ref not in result.answer
    assert "c-1234abcd" not in result.answer
    assert f"[{record.ref}]" in result.answer
    assert "Background note." in result.answer
    assert result.answer.index("Real fact") < result.answer.index("Background note.")


def test_meta_turn_answers_from_conversation_with_no_retrieval(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="Summarise above",
        retrieved=[_record()],
        responses=[
            _chat_payload(
                grounded="Discarded fact [c-deadbeef].",
                general="You asked about the Transformer paper.",
                sufficient=False,
            )
        ],
    )
    result = run.result
    assert result.tier == "meta"
    assert result.tier_label == "From conversation"
    assert result.sufficient is True  # classify gate guarantees context
    assert result.answer == "You asked about the Transformer paper."
    assert result.citations == ()
    assert result.unverified_removed == 1  # discarded grounded ref counted
    assert run.embedder.calls == []  # meta bills no embeddings
    assert run.gather_calls == []
    assert result.standalone_question == "Summarise above"
    assert run.fake_llm.calls[0].call_site == "qa.chat"


def test_clarify_answer_strips_smuggled_refs(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="What about it?",
        retrieved=[_record()],
        responses=[
            {
                "standalone_question": "echo",
                "ambiguous": True,
                "clarifying_question": "Which [c-deadbeef] topic do you mean?",
            }
        ],
    )
    assert run.result.tier == "clarify"
    assert run.result.answer == "Which topic do you mean?"
    assert run.result.unverified_removed == 1
    assert "c-deadbeef" not in run.store.append_calls[0]["assistant_content"]


def test_meta_general_strips_ref_adjacent_text(monkeypatch) -> None:
    # "[c-…]more" escapes the frozen verify stripper (lookahead); the chat
    # post-strip must still guarantee zero refs in a meta answer.
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="Summarise above",
        responses=[_chat_payload(general="Summary [c-1234abcd]more here.", sufficient=True)],
    )
    assert run.result.tier == "meta"
    assert "c-1234abcd" not in run.result.answer
    assert "more here" in run.result.answer
    assert run.result.unverified_removed == 1


def test_meta_empty_general_falls_back_without_empty_persist(monkeypatch) -> None:
    run = _run_turn(
        monkeypatch,
        messages=_history(),
        user_text="Summarise above",
        responses=[_chat_payload(general="[c-deadbeef]", sufficient=True)],
    )
    assert run.result.tier == "meta"
    assert (
        run.result.answer
        == "The conversation above does not contain enough context to answer that."
    )
    assert run.store.append_calls[0]["assistant_content"] == run.result.answer


def test_tier_b_insufficient_evidence_turn_level(monkeypatch) -> None:
    record = _record()
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        responses=[
            _chat_payload(
                f"Partial fact [{record.ref}].",
                general="Some background.",
                sufficient=False,
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.tier == "B"
    assert run.result.tier_label == "Mixed — insufficient evidence"
    assert run.result.sufficient is False
    assert len(run.result.citations) == 1


def test_reasoning_loop_second_pass_replaces_only_when_at_least_as_good(monkeypatch) -> None:
    record = _record()
    meter = CostMeter(InMemorySink())
    fake = FakeLLM(
        [
            _chat_payload("Bare answer.", sufficient=True),  # first pass: no citations
            _chat_payload(
                f"Counted answer [{record.ref}].",
                sufficient=True,
                citations=(_citation(record.ref, record.document_slug),),
            ),
        ],
        meter=meter,
    )
    _patch_retrieval(monkeypatch, [record])
    monkeypatch.setattr(chat, "_fetch_carry_over_claims", lambda *a, **k: [])
    store = FakeStore(SimpleNamespace(summary=None, messages=()))
    result = answer_turn(
        store,
        object(),
        PROJECT_ID,
        CONVERSATION_ID,
        "How many papers use attention in total?",
        embedder=RecordingEmbedder(meter),
        drafter=fake,
        meter=meter,
        reasoning_loop=True,
    )
    assert [c.call_site for c in fake.calls] == ["qa.chat", "qa.chat"]
    assert "work through the evidence explicitly" in fake.calls[1].user
    assert result.tier == "A"
    assert "Counted answer" in result.answer


def test_nothing_persisted_on_rewrite_failure(monkeypatch) -> None:
    meter = CostMeter(InMemorySink())
    fake = FakeLLM([RetryExhaustedError("provider down")], meter=meter)
    embedder = RecordingEmbedder(meter)
    _patch_retrieval(monkeypatch, [_record()])
    monkeypatch.setattr(chat, "_fetch_carry_over_claims", lambda *a, **k: [])
    store = FakeStore(SimpleNamespace(summary=None, messages=_history()))
    with pytest.raises(AnswerGenerationError, match="cause:"):
        answer_turn(
            store,
            object(),
            PROJECT_ID,
            CONVERSATION_ID,
            "What are its limitations?",
            embedder=embedder,
            drafter=fake,
            meter=meter,
        )
    assert store.append_calls == []
    assert embedder.calls == []  # rewrite fails before any retrieval embed


def test_tier_label_for_table() -> None:
    assert tier_label_for("A", True) == "Grounded"
    assert tier_label_for("A", False) == "Insufficient evidence"
    assert tier_label_for("B", True) == "Mixed — grounded + general"
    assert tier_label_for("B", False) == "Mixed — insufficient evidence"
    assert tier_label_for("C", False, "some general text") == "General knowledge"
    assert tier_label_for("C", False, INSUFFICIENT_ANSWER) == "Insufficient evidence"
    assert tier_label_for("meta", True) == "From conversation"
    assert tier_label_for("clarify", False) == "Needs clarification"


# --- failure atomicity + meter deltas --------------------------------------------


def test_nothing_persisted_on_compose_failure(monkeypatch) -> None:
    meter = CostMeter(InMemorySink())
    fake = FakeLLM([RetryExhaustedError("provider down")], meter=meter)
    _patch_retrieval(monkeypatch, [_record()])
    monkeypatch.setattr(chat, "_fetch_carry_over_claims", lambda *a, **k: [])
    store = FakeStore(SimpleNamespace(summary=None, messages=()))
    with pytest.raises(AnswerGenerationError, match="cause:"):
        answer_turn(
            store,
            object(),
            PROJECT_ID,
            CONVERSATION_ID,
            "Tell me about attention",
            embedder=RecordingEmbedder(meter),
            drafter=fake,
            meter=meter,
        )
    assert store.append_calls == []


def test_nothing_persisted_or_billed_on_load_failure(monkeypatch) -> None:
    meter = CostMeter(InMemorySink())
    fake = FakeLLM([_chat_payload()], meter=meter)
    store = FakeStore(load_error=RuntimeError("conversation not found"))
    with pytest.raises(RuntimeError, match="not found"):
        answer_turn(
            store,
            object(),
            PROJECT_ID,
            CONVERSATION_ID,
            "Tell me about attention",
            embedder=RecordingEmbedder(meter),
            drafter=fake,
            meter=meter,
        )
    assert store.append_calls == []
    assert fake.calls == []


def test_per_turn_meter_delta_excludes_preseeded_events(monkeypatch) -> None:
    record = _record()
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        preseed_meter=True,
        responses=[
            _chat_payload(
                f"Fact [{record.ref}].",
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.ledger_events == len(run.meter.events) - run.before_events
    assert run.result.shadow_cost_usd == round(
        run.meter.total_shadow_cost_usd - run.before_cost, 12
    )
    assert run.result.ledger_events == 2  # embed.query + qa.chat this turn


# --- P2 answer-time support ------------------------------------------------


def test_tier_a_never_labels_insufficient_answer_as_grounded(monkeypatch) -> None:
    """The §c.4 tier-A edge: array-only citation, empty grounded section."""

    record = _record()
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        responses=[
            _chat_payload(
                "",
                sufficient=True,
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.tier == "A"
    assert run.result.answer == INSUFFICIENT_ANSWER
    assert run.result.sufficient is False
    assert run.result.tier_label == "Insufficient evidence"


def test_support_policy_strips_unverifiable_citations_and_forces_tier_c(monkeypatch) -> None:
    record = _record()
    monkeypatch.setattr(entail, "load_claim_evidence", lambda conn, pid, ids: {})
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        support_policy="anchor",
        responses=[
            _chat_payload(
                f"Fact [{record.ref}].",
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.tier == "C"
    assert run.result.tier_label == "Insufficient evidence"
    assert run.result.sufficient is False
    assert run.result.citations == ()
    assert run.result.support_stripped == 1
    assert run.result.support_unverifiable == 1
    assert "[c-" not in run.result.answer


def test_support_policy_keeps_supported_citation(monkeypatch) -> None:
    record = _record(text="Attention uses soft alignment.")
    claim_uuid = record.claim_id
    monkeypatch.setattr(
        entail,
        "load_claim_evidence",
        lambda conn, pid, ids: {
            claim_uuid: ClaimEvidence(
                claim_id=claim_uuid,
                anchor_quote="Attention uses soft alignment.",
                channel_text="Attention uses soft alignment.",
            )
        },
    )
    run = _run_turn(
        monkeypatch,
        retrieved=[record],
        support_policy="anchor",
        responses=[
            _chat_payload(
                f"Attention uses soft alignment [{record.ref}].",
                citations=(_citation(record.ref, record.document_slug),),
            )
        ],
    )
    assert run.result.tier == "A"
    assert run.result.tier_label == "Grounded"
    assert run.result.sufficient is True
    assert len(run.result.citations) == 1
    assert run.result.support_stripped == 0
    assert run.result.supported_citations == 1
