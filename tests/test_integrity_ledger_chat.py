"""P3: the ledger chain must stay verifiable with chat-written blocks.

``chat/promote.py`` inserts ledger blocks with ``gen_random_uuid()`` ids and
per-node positions restarting at 0; the canonical writer derives UUIDv8 ids in
one project-global chain.  The verifier treats the chat rows as *unmanaged*
(structurally checked, warned about) and keeps verifying the canonical chain
strictly.  These tests drive the real promotion path.
"""

from __future__ import annotations

from integrity_seed import (
    connect_db,
    seed_channel,
    seed_claim,
    seed_document,
    seed_node,
    seed_project,
)

from wikimind.chat.promote import decide_proposal, propose_synthesis
from wikimind.chat.store import SqlConversationStore, StoredCitation
from wikimind.db.locks import with_writer_lock
from wikimind.integrity.ledger import append_ledger_batch, verify_ledger


def _seed_canonical_claim(conn, project):  # type: ignore[no-untyped-def]
    """One claim with a canonical ledger batch; returns (claim, anchor)."""

    document = seed_document(conn, project)
    channel = seed_channel(conn, project, document, channel_id="ch-ledger-chat")
    anchor = seed_node(conn, project, "source:ledger-chat", node_type="citation")
    claim = seed_claim(conn, project, anchor, channel, document, text="Canonical claim.")
    with with_writer_lock(project, conn):
        append_ledger_batch(conn, project, anchor, [(anchor, claim)])
    return claim, anchor


def _promote_synthesis(conn, project, claim):  # type: ignore[no-untyped-def]
    """Run the real G2 proposal/apply path for one cited claim."""

    store = SqlConversationStore(conn)
    conversation = store.create_conversation(project)
    store.append_turn(
        project,
        conversation.id,
        user_content="what is known?",
        turn_kind="standalone",
        assistant_content="answer",
        standalone_question="what is known?",
        tier="A",
        sufficient=True,
        citations=(StoredCitation(claim_id=str(claim), document_slug="paper-a"),),
    )
    proposal = propose_synthesis(store, project, conversation.id, title="Findings")
    return decide_proposal(store, project, proposal.id, decision="applied")


def test_chat_promotion_after_a_canonical_chain_still_verifies(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, "ledger-chat-after")
        claim, _ = _seed_canonical_claim(conn, project)
        decided = _promote_synthesis(conn, project, claim)
        assert decided.status == "applied"

        report = verify_ledger(conn, project)
        assert report.ok is True, report.findings
        assert report.counts["canonical_blocks"] == 2
        assert report.counts["unmanaged_blocks"] == 1
        assert report.counts.get("broken_chains", 0) == 0
        assert any("outside the canonical chain writer" in warning for warning in report.warnings)
    finally:
        conn.close()


def test_canonical_chain_after_chat_blocks_still_verifies(test_dsn: str) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, "ledger-chat-first")
        document = seed_document(conn, project)
        channel = seed_channel(conn, project, document, channel_id="ch-chat-first")
        citation = seed_node(conn, project, "source:chat-first", node_type="citation")
        claim = seed_claim(conn, project, citation, channel, document)
        _promote_synthesis(conn, project, claim)

        # The canonical writer links to the chat-written tip (MAX(position)),
        # so the first canonical block has a version-4 predecessor.
        with with_writer_lock(project, conn):
            append_ledger_batch(conn, project, citation, [])

        report = verify_ledger(conn, project)
        assert report.ok is True, report.findings
        assert report.counts["canonical_blocks"] == 1
        assert report.counts["unmanaged_blocks"] == 1
        assert report.counts.get("broken_chains", 0) == 0
    finally:
        conn.close()


def test_tampered_canonical_block_is_still_detected_next_to_chat_blocks(
    test_dsn: str,
) -> None:
    conn = connect_db(test_dsn)
    try:
        project = seed_project(conn, "ledger-chat-tamper")
        claim, _ = _seed_canonical_claim(conn, project)
        _promote_synthesis(conn, project, claim)
        assert verify_ledger(conn, project).ok is True

        conn.execute(
            "UPDATE ledger_blocks SET position = position + 100 "
            "WHERE project_id = %s AND block_type = 'claim' AND id IN "
            "(SELECT id FROM ledger_blocks WHERE project_id = %s AND block_type = 'claim' "
            "AND claim_id = %s)",
            (str(project), str(project), str(claim)),
        )
        report = verify_ledger(conn, project)
        assert report.ok is False
        assert report.counts["broken_chains"] == 1
        assert any("broken at block" in finding for finding in report.findings)
    finally:
        conn.close()
