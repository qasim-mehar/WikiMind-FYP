"""Compile-hardening tests: run lifecycle, channel reconciliation, provenance.

Every case runs against the real migrated Postgres from the conftest template
protocol; LLM calls are scripted keyless fakes.  See the P5 master prompt.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from typer.testing import CliRunner

from wikimind.cli import app as root_app
from wikimind.compile import COMPILE_PROMPT_VERSION, compile_project, register_document
from wikimind.compile import cli as compile_cli
from wikimind.compile import graph as graph_module
from wikimind.compile.blocks import (
    DEFAULT_CANDIDATE_BUDGET,
    TRUNCATION_MARKER,
    candidate_block,
    claim_block,
    neighborhood_block,
)
from wikimind.compile.errors import (
    ChannelDriftError,
    CompileError,
    CompileRunInProgressError,
)
from wikimind.compile.graph import NeighborhoodClaim, create_project, locate_span
from wikimind.compile.models import AnalyzedClaim, ProposedEntity
from wikimind.compile.runstate import (
    STALE_RUN_MINUTES,
    RunHeartbeat,
    compile_run_guard,
)
from wikimind.db.locks import with_writer_lock, writer_lock_held
from wikimind.llm import LLMResult, Usage
from wikimind.parse.models import ChannelBuilder, make_document

runner = CliRunner(env={"COLUMNS": "200"})

PASSAGE = (
    "Alpha joined Beta Labs in 2017. Alpha previously worked at Gamma. Alpha leads the Delta team."
)


def _connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, row_factory=dict_row, autocommit=True)


@dataclass
class ScriptedLLM:
    """Routes scripted responses by call site; records every call."""

    responses: dict[str, list[Any]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def queue(self, call_site: str, *items: Any) -> None:
        self.responses.setdefault(call_site, []).extend(items)

    def complete(
        self,
        *,
        system: str,
        user: str,
        response_schema: Any,
        call_site: str,
        max_retries: int = 3,
        meta: dict[str, Any] | None = None,
    ) -> LLMResult:
        self.calls.append({"call_site": call_site, "user": user, "meta": dict(meta or {})})
        queue = deque(self.responses.setdefault(call_site, []))
        if not queue:
            raise AssertionError(f"no scripted response queued for {call_site}")
        item = queue.popleft()
        self.responses[call_site] = list(queue)
        if isinstance(item, BaseException):
            raise item
        return LLMResult(json=item, usage=Usage(17, 9))


def _create_project(conn: psycopg.Connection):
    return create_project(conn, f"p5-{uuid4().hex[:12]}")


def _register(
    conn: psycopg.Connection,
    project_id: UUID,
    filename: str,
    text: str,
    *,
    channels: list[tuple[str, str]] | None = None,
) -> UUID:
    builder = ChannelBuilder()
    for kind, chunk in channels or [("section", text)]:
        builder.add(kind, chunk)
    parsed = make_document(
        parser="text",
        source_filename=filename,
        data=text.encode("utf-8"),
        channels=builder.finish(),
    )
    document_id, _ = register_document(conn, project_id, parsed, source_uri=f"memo://{filename}")
    return document_id


def _one(
    text: str,
    quote: str,
    entities: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "claims": [
            {
                "claim_id_hint": "c1",
                "text": text,
                "support_quote": quote,
                "entities": entities,
                "relations": [],
                "confidence": "high",
                "notes": "",
            }
        ]
    }


def _write(
    text: str,
    entities: list[dict[str, str]],
    disposition: str = "new",
    relations: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "disposition": disposition,
        "target_claim_id": None,
        "text": text,
        "entities": entities,
        "relations": relations or [],
        "notes": "",
    }


def _judge(entailed: bool = True, score: int = 5) -> dict[str, Any]:
    return {"entailed": entailed, "score": score, "reason": "quoted passage."}


def _compile(
    conn: psycopg.Connection,
    project: Any,
    *,
    analyze: list[Any],
    write: list[Any] = (),
    judge: list[Any] = (),
) -> tuple[Any, ScriptedLLM, ScriptedLLM]:
    drafter = ScriptedLLM()
    drafter.queue("compile.analyze", *analyze)
    if write:
        drafter.queue("compile.write", *write)
    judge_client = ScriptedLLM()
    if judge:
        judge_client.queue("compile.judge", *judge)
    result = compile_project(conn, project=project, drafter=drafter, judge=judge_client)
    return result, drafter, judge_client


def _claim_count(conn: psycopg.Connection, project_id: UUID) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM claims WHERE project_id = %s", (project_id,)
    ).fetchone()["n"]


# ---------------------------------------------------------------------------
# 1. Run exclusion
# ---------------------------------------------------------------------------


def test_second_run_refuses_while_guard_is_held(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    other = _connect(test_dsn)
    project = _create_project(conn)
    try:
        with compile_run_guard(other, project.id):
            drafter, judge = ScriptedLLM(), ScriptedLLM()
            with pytest.raises(CompileRunInProgressError, match="already in progress"):
                compile_project(conn, project=project, drafter=drafter, judge=judge)
            # The refusal happens before any LLM call or run row.
            assert drafter.calls == []
            assert judge.calls == []
        runs = conn.execute(
            "SELECT count(*) AS n FROM compile_runs WHERE project_id = %s", (project.id,)
        ).fetchone()["n"]
        assert runs == 0
    finally:
        other.close()
        conn.close()


def test_guard_is_released_after_the_run(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    other = _connect(test_dsn)
    project = _create_project(conn)
    _compile(conn, project, analyze=[])
    # The first connection stays open: a leaked session guard would make the
    # second run fail (a second run on the SAME connection would silently
    # re-enter the advisory lock and prove nothing).
    second, _, _ = _compile(other, project, analyze=[])
    assert second.status == "done"
    other.close()
    conn.close()


def test_failed_run_releases_the_guard(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    other = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc.txt", PASSAGE)
    drafter = ScriptedLLM()
    drafter.queue("compile.analyze", RuntimeError("provider exploded"))
    with pytest.raises(RuntimeError, match="provider exploded"):
        compile_project(conn, project=project, drafter=drafter, judge=ScriptedLLM())
    run = conn.execute(
        "SELECT status FROM compile_runs WHERE project_id = %s", (project.id,)
    ).fetchone()
    assert run["status"] == "failed"
    second, _, _ = _compile(other, project, analyze=[{"claims": []}])
    assert second.status == "done"
    other.close()
    conn.close()


def test_second_run_refuses_during_a_real_llm_call(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc.txt", PASSAGE)
    started = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    class BlockingLLM:
        def complete(
            self,
            *,
            system: str,
            user: str,
            response_schema: Any,
            call_site: str,
            max_retries: int = 3,
            meta: dict[str, Any] | None = None,
        ) -> LLMResult:
            started.set()
            if not release.wait(timeout=15):
                raise AssertionError("test never released the blocking LLM")
            return LLMResult(json={"claims": []}, usage=Usage(1, 1))

    def run() -> None:
        run_conn = _connect(test_dsn)
        try:
            compile_project(run_conn, project=project, drafter=BlockingLLM(), judge=ScriptedLLM())
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertions below
            errors.append(exc)
        finally:
            run_conn.close()

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert started.wait(timeout=15)
        second = _connect(test_dsn)
        try:
            with pytest.raises(CompileRunInProgressError):
                compile_project(second, project=project, drafter=ScriptedLLM(), judge=ScriptedLLM())
        finally:
            second.close()
    finally:
        release.set()
        thread.join(timeout=30)
    assert not thread.is_alive()
    assert errors == []
    conn.close()


def test_run_guard_and_writer_lock_never_collide(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    other = _connect(test_dsn)
    project = _create_project(conn)
    conn.execute("SET lock_timeout = '500ms'")
    other.execute("SET lock_timeout = '500ms'")

    def objsubids(c: psycopg.Connection) -> set[int]:
        rows = c.execute(
            "SELECT objsubid FROM pg_locks "
            "WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted"
        ).fetchall()
        return {row["objsubid"] for row in rows}

    try:
        # Guard held -> the writer lock still succeeds on another connection.
        with compile_run_guard(conn, project.id):
            assert not writer_lock_held(conn, project.id)
            assert objsubids(conn) == {2}  # two-int4 form
            with with_writer_lock(project.id, other):
                other.execute("SELECT 1")
                assert objsubids(other) == {1}  # single-bigint form
        # Writer lock held -> the run guard still succeeds on another connection.
        with with_writer_lock(project.id, other), compile_run_guard(conn, project.id):
            conn.execute("SELECT 1")
    finally:
        other.close()
        conn.close()


def test_non_autocommit_connection_and_held_lock_are_refused(test_dsn: str) -> None:
    plain = psycopg.connect(test_dsn, row_factory=dict_row)  # autocommit=False
    try:
        project = _create_project(plain)
        with pytest.raises(CompileError, match="autocommit"):
            compile_project(plain, project=project, drafter=ScriptedLLM(), judge=ScriptedLLM())
    finally:
        plain.close()

    conn = _connect(test_dsn)
    try:
        project = _create_project(conn)
        with with_writer_lock(project.id, conn), pytest.raises(CompileError, match="writer lock"):
            compile_project(conn, project=project, drafter=ScriptedLLM(), judge=ScriptedLLM())
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Crash recovery
# ---------------------------------------------------------------------------


def test_stale_run_is_terminalized_at_startup(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    old = f"{STALE_RUN_MINUTES * 2} minutes"
    stale_run = conn.execute(
        "INSERT INTO compile_runs (project_id, started_at) "
        "VALUES (%s, now() - %s::interval) RETURNING id",
        (project.id, old),
    ).fetchone()["id"]
    stale_job = conn.execute(
        "INSERT INTO jobs (project_id, kind, state, payload, heartbeat_at, created_at) "
        "VALUES (%s, 'compile', 'running', %s, now() - %s::interval, now() - %s::interval) "
        "RETURNING id",
        (project.id, Jsonb({"run_id": str(stale_run)}), old, old),
    ).fetchone()["id"]
    # A run killed before its job row existed: stale purely by age.
    jobless_run = conn.execute(
        "INSERT INTO compile_runs (project_id, started_at) "
        "VALUES (%s, now() - %s::interval) RETURNING id",
        (project.id, old),
    ).fetchone()["id"]

    # A long run with a fresh heartbeat must survive recovery.
    live_run = conn.execute(
        "INSERT INTO compile_runs (project_id, started_at) "
        "VALUES (%s, now() - %s::interval) RETURNING id",
        (project.id, old),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO jobs (project_id, kind, state, payload, heartbeat_at) "
        "VALUES (%s, 'compile', 'running', %s, now())",
        (project.id, Jsonb({"run_id": str(live_run)})),
    )

    result, _, _ = _compile(conn, project, analyze=[])
    assert result.status == "done"
    assert result.stats.recovered_runs == 2
    assert result.stats.recovered_jobs == 1

    recovered = conn.execute(
        "SELECT status, finished_at, stats FROM compile_runs WHERE id = %s", (stale_run,)
    ).fetchone()
    assert recovered["status"] == "failed"
    assert recovered["finished_at"] is not None
    assert "stale run" in recovered["stats"]["reason"]

    job = conn.execute("SELECT state, payload FROM jobs WHERE id = %s", (stale_job,)).fetchone()
    assert job["state"] == "crashed"
    assert "stale run" in job["payload"]["reason"]

    jobless = conn.execute(
        "SELECT status, stats FROM compile_runs WHERE id = %s", (jobless_run,)
    ).fetchone()
    assert jobless["status"] == "failed"
    assert "stale run" in jobless["stats"]["reason"]

    live = conn.execute("SELECT status FROM compile_runs WHERE id = %s", (live_run,)).fetchone()
    assert live["status"] == "running"

    # The audit trail is closed for recovered runs: a RUN_FINISHED event with
    # the recovered flag follows the orphaned RUN_STARTED (if any).
    finishes = conn.execute(
        "SELECT data FROM events WHERE project_id = %s AND kind = 'compile.run_finished' "
        "ORDER BY id",
        (project.id,),
    ).fetchall()
    recovered_ids = {row["data"]["run_id"] for row in finishes if row["data"].get("recovered")}
    assert {str(stale_run), str(jobless_run)} <= recovered_ids
    conn.close()


def test_heartbeat_refreshes_the_job_row(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    job = conn.execute(
        "INSERT INTO jobs (project_id, kind, state, payload, heartbeat_at) "
        "VALUES (%s, 'compile', 'running', '{}'::jsonb, now() - interval '1 hour') "
        "RETURNING id",
        (project.id,),
    ).fetchone()["id"]
    clock = iter([0.0, 0.0, 5.0, 31.0, 32.0, 62.0])
    heartbeat = RunHeartbeat(conn, project.id, job, interval=30.0, clock=lambda: next(clock))
    assert heartbeat.beat() is False  # not due yet
    assert heartbeat.beat() is False  # 5s < 30s
    assert heartbeat.beat() is True  # 31s: due
    assert heartbeat.beat() is False  # the interval restarts after a beat
    assert heartbeat.beat() is True  # 62s: due again
    fresh = conn.execute(
        "SELECT heartbeat_at > now() - interval '1 minute' AS fresh FROM jobs WHERE id = %s",
        (job,),
    ).fetchone()["fresh"]
    assert fresh
    conn.close()


# ---------------------------------------------------------------------------
# 3. Channel reconciliation
# ---------------------------------------------------------------------------


def test_pipeline_beats_the_job_heartbeat(test_dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from wikimind.compile import pipeline as pipeline_module

    conn = _connect(test_dsn)
    project = _create_project(conn)
    first = "Alpha joined Beta Labs in 2017."
    _register(conn, project.id, "doc.txt", first)

    beats: list[bool] = []
    real = pipeline_module.RunHeartbeat.beat

    def spy(self: RunHeartbeat, *, force: bool = False) -> bool:
        outcome = real(self, force=True)  # force: prove the row really updates
        beats.append(outcome)
        return outcome

    monkeypatch.setattr(pipeline_module.RunHeartbeat, "beat", spy)
    _compile(
        conn,
        project,
        analyze=[_one(first, first, [{"name": "Alpha", "type": "person"}])],
        write=[_write(first, [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )
    # Unit start, one candidate, and after-unit: every beat updated the row.
    assert len(beats) >= 3
    assert all(beats)
    assert (
        conn.execute(
            "SELECT heartbeat_at FROM jobs WHERE project_id = %s AND kind = 'compile'",
            (project.id,),
        ).fetchone()["heartbeat_at"]
        is not None
    )
    conn.close()


def test_channel_drift_with_claims_is_refused(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc.txt", PASSAGE)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[_write("Alpha joined Beta Labs in 2017.", [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )
    assert _claim_count(conn, project.id) == 1
    before = conn.execute(
        "SELECT id FROM channels WHERE document_id = "
        "(SELECT id FROM documents WHERE project_id = %s) ORDER BY id",
        (project.id,),
    ).fetchall()

    with pytest.raises(ChannelDriftError, match="different channels"):
        _register(
            conn,
            project.id,
            "doc.txt",
            PASSAGE,
            channels=[("section", PASSAGE), ("section", "An added passage.")],
        )

    after = conn.execute(
        "SELECT id FROM channels WHERE document_id = "
        "(SELECT id FROM documents WHERE project_id = %s) ORDER BY id",
        (project.id,),
    ).fetchall()
    assert after == before
    assert _claim_count(conn, project.id) == 1
    conn.close()


def test_channel_drift_without_claims_replaces_transactionally(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    document_id = _register(conn, project.id, "doc.txt", PASSAGE)
    old_channel = conn.execute(
        "SELECT id FROM channels WHERE document_id = %s", (document_id,)
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO compile_units (project_id, document_id, channel_id, compile_version) "
        "VALUES (%s, %s, %s, %s)",
        (project.id, document_id, old_channel, COMPILE_PROMPT_VERSION),
    )
    changed = [("section", "A completely different passage."), ("section", "An added passage.")]

    # Destructive replacement requires the canonical writer lock.
    with pytest.raises(RuntimeError, match="writer lock"):
        _register(conn, project.id, "doc.txt", PASSAGE, channels=changed)

    # ... and it refuses while a compile run holds the run guard.
    holder = _connect(test_dsn)
    try:
        with (
            compile_run_guard(holder, project.id),
            with_writer_lock(project.id, conn),
            pytest.raises(CompileRunInProgressError),
        ):
            _register(conn, project.id, "doc.txt", PASSAGE, channels=changed)
    finally:
        holder.close()

    with with_writer_lock(project.id, conn):
        _register(conn, project.id, "doc.txt", PASSAGE, channels=changed)

    channels = conn.execute(
        "SELECT id, raw_text FROM channels WHERE document_id = %s ORDER BY ordinal",
        (document_id,),
    ).fetchall()
    assert [row["raw_text"] for row in channels] == [text for _, text in changed]
    assert old_channel not in {row["id"] for row in channels}
    # compile_units markers are deliberately preserved: deleting one while its
    # UNIT_COMMITTED event survives would let a later recompile skip its
    # ledger batch (events are append-only and never deleted).
    markers = conn.execute(
        "SELECT channel_id FROM compile_units WHERE document_id = %s", (document_id,)
    ).fetchall()
    assert [row["channel_id"] for row in markers] == [old_channel]
    conn.close()


def test_duplicate_channel_ids_do_not_look_like_drift(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    # Same kind and normalized text at two ordinals: one channel id, and the
    # database keeps the first occurrence.  Re-registering the identical parse
    # must stay a no-op instead of deleting/recreating channels forever.
    duplicate_parse = [("section", PASSAGE), ("section", PASSAGE)]
    _register(conn, project.id, "doc.txt", PASSAGE, channels=duplicate_parse)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[_write("Alpha joined Beta Labs in 2017.", [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )
    # With claims present, a false drift would raise ChannelDriftError.
    _register(conn, project.id, "doc.txt", PASSAGE, channels=duplicate_parse)
    assert (
        conn.execute(
            "SELECT count(*) AS n FROM channels WHERE document_id = "
            "(SELECT id FROM documents WHERE project_id = %s)",
            (project.id,),
        ).fetchone()["n"]
        == 1
    )
    conn.close()


# ---------------------------------------------------------------------------
# 4. Provenance
# ---------------------------------------------------------------------------


def test_claims_and_edges_record_created_by_job(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc.txt", PASSAGE)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[
            _write(
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}, {"name": "Beta Labs", "type": "org"}],
                relations=[{"subject": "Alpha", "predicate": "part_of", "object": "Beta Labs"}],
            )
        ],
        judge=[_judge()],
    )
    job_id = conn.execute(
        "SELECT id FROM jobs WHERE project_id = %s AND kind = 'compile' "
        "ORDER BY created_at DESC LIMIT 1",
        (project.id,),
    ).fetchone()["id"]
    claims = conn.execute(
        "SELECT created_by_job FROM claims WHERE project_id = %s", (project.id,)
    ).fetchall()
    assert claims and all(row["created_by_job"] == job_id for row in claims)
    edges = conn.execute(
        "SELECT created_by_job FROM edges WHERE project_id = %s", (project.id,)
    ).fetchall()
    assert edges and all(row["created_by_job"] == job_id for row in edges)
    conn.close()


# ---------------------------------------------------------------------------
# 5. Anchor span
# ---------------------------------------------------------------------------


def test_escaped_support_quote_stores_a_real_span(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    passage = "Alpha uses <tool> & Beta in 2017."
    _register(conn, project.id, "doc.txt", passage)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha uses a tool and Beta in 2017.",
                "Alpha uses &lt;tool&gt; &amp; Beta in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[
            _write("Alpha uses a tool and Beta in 2017.", [{"name": "Alpha", "type": "person"}])
        ],
        judge=[_judge()],
    )
    span = conn.execute(
        "SELECT anchor_span FROM claims WHERE project_id = %s", (project.id,)
    ).fetchone()["anchor_span"]
    assert span["basis"] == "raw"
    assert span["start"] == 0
    assert span["end"] == len(passage)

    # The helper is consistent too: escaped and raw forms locate identically.
    assert locate_span(passage, "&lt;tool&gt; &amp; Beta")["basis"] == "raw"
    conn.close()


def test_final_written_text_is_deduplicated_before_judge(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc1.txt", PASSAGE)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[_write("Alpha joined Beta Labs in 2017.", [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )

    _register(conn, project.id, "doc2.txt", "Alpha was at Beta Labs in 2017.")
    drafter = ScriptedLLM()
    drafter.queue(
        "compile.analyze",
        _one(
            "Alpha was at Beta Labs in 2017.",
            "Alpha was at Beta Labs in 2017.",
            [{"name": "Alpha", "type": "person"}],
        ),
    )
    # The writer restates an already-committed claim: the final text, not the
    # candidate, is the duplicate, and no judge call should be paid for it.
    drafter.queue(
        "compile.write",
        _write("Alpha joined Beta Labs in 2017.", [{"name": "Alpha", "type": "person"}]),
    )
    judge = ScriptedLLM()
    result = compile_project(conn, project=project, drafter=drafter, judge=judge)

    assert result.stats.dedup_filtered == 1
    assert result.stats.judge_accepted == 0
    assert judge.calls == []
    assert _claim_count(conn, project.id) == 1
    conn.close()


def test_overlong_write_claim_is_rejected_not_judged(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc.txt", PASSAGE)
    result, _, judge = _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[_write("x" * 3_000, [{"name": "Alpha", "type": "person"}])],
    )
    # The claim block would be truncated, so the claim is never judged on a
    # prefix (no judge response is queued: a call would raise).
    assert result.stats.schema_rejects == 1
    assert judge.calls == []
    assert _claim_count(conn, project.id) == 0
    conn.close()


# ---------------------------------------------------------------------------
# 6. Prompt budgets
# ---------------------------------------------------------------------------


def test_block_budgets_truncate_deterministically() -> None:
    huge = "x" * 10_000
    candidate = AnalyzedClaim(
        claim_id_hint="c1",
        text=huge,
        support_quote=huge,
        entities=[ProposedEntity(name="Alpha", type="person")],
    )
    block = candidate_block(candidate, char_budget=200)
    body = block.removeprefix("<untrusted_candidate>\n").removesuffix("\n</untrusted_candidate>")
    assert len(body) <= 200
    assert body.endswith(TRUNCATION_MARKER)
    assert candidate_block(candidate, char_budget=200) == block

    claims = [NeighborhoodClaim(id=uuid4(), text=huge, entities=("alpha",)) for _ in range(5)]
    neighborhood = neighborhood_block(claims, char_budget=300)
    body = neighborhood.removeprefix("<untrusted_neighborhood>\n").removesuffix(
        "\n</untrusted_neighborhood>"
    )
    assert len(body) <= 300
    assert body.endswith(TRUNCATION_MARKER)

    claim = claim_block(huge, char_budget=100)
    body = claim.removeprefix("<untrusted_claim>\n").removesuffix("\n</untrusted_claim>")
    assert len(body) <= 100
    assert body.endswith(TRUNCATION_MARKER)

    # Small inputs are untouched, and the default budget is explicit.
    assert claim_block("short") == "<untrusted_claim>\nshort\n</untrusted_claim>"
    assert DEFAULT_CANDIDATE_BUDGET == 4_000
    # A non-positive budget is an empty body, not the full text.
    assert claim_block("short", char_budget=0) == "<untrusted_claim>\n\n</untrusted_claim>"
    # Even below the marker length, the cut never splits an XML entity.
    tiny = claim_block("aa <x>", char_budget=4)
    tiny_body = tiny.removeprefix("<untrusted_claim>\n").removesuffix("\n</untrusted_claim>")
    assert tiny_body == "aa "


# ---------------------------------------------------------------------------
# 7. Render cost
# ---------------------------------------------------------------------------


def test_render_runs_only_for_nodes_changed_per_unit(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    first = "Alpha joined Beta Labs in 2017."
    _register(
        conn,
        project.id,
        "doc.txt",
        first + " Nothing factual here.",
        channels=[("section", first), ("section", "Nothing factual here.")],
    )

    calls: list[UUID] = []
    real = graph_module.materialize_version

    def counting(conn_: psycopg.Connection, project_id: UUID, node_id: UUID) -> str:
        calls.append(node_id)
        return real(conn_, project_id, node_id)

    monkeypatch.setattr(graph_module, "materialize_version", counting)
    result, _, _ = _compile(
        conn,
        project,
        analyze=[
            _one(first, first, [{"name": "Alpha", "type": "person"}]),
            {"claims": []},
        ],
        write=[_write(first, [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )

    # Unit 1: citation + Alpha.  Unit 2 commits nothing, so re-rendering the
    # citation node would be pure waste -- it is not materialized again.
    assert result.stats.claims_committed == 1
    assert result.stats.node_versions == 2
    assert len(calls) == 2
    conn.close()


# ---------------------------------------------------------------------------
# 8/9. Node lifecycle
# ---------------------------------------------------------------------------


def test_archived_node_refuses_new_claims(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc1.txt", PASSAGE)
    _compile(
        conn,
        project,
        analyze=[
            _one(
                "Alpha joined Beta Labs in 2017.",
                "Alpha joined Beta Labs in 2017.",
                [{"name": "Alpha", "type": "person"}],
            )
        ],
        write=[_write("Alpha joined Beta Labs in 2017.", [{"name": "Alpha", "type": "person"}])],
        judge=[_judge()],
    )
    claims_before = _claim_count(conn, project.id)
    conn.execute(
        "UPDATE nodes SET status = 'archived' WHERE project_id = %s AND slug = 'alpha'",
        (project.id,),
    )

    _register(conn, project.id, "doc2.txt", "Alpha later left Beta Labs.")
    with pytest.raises(CompileError, match="archived"):
        _compile(
            conn,
            project,
            analyze=[
                _one(
                    "Alpha later left Beta Labs.",
                    "Alpha later left Beta Labs.",
                    [{"name": "Alpha", "type": "person"}],
                )
            ],
            write=[_write("Alpha later left Beta Labs.", [{"name": "Alpha", "type": "person"}])],
            judge=[_judge()],
        )
    assert _claim_count(conn, project.id) == claims_before
    conn.close()


def test_entity_node_type_upgrades_to_concept(test_dsn: str) -> None:
    conn = _connect(test_dsn)
    project = _create_project(conn)
    _register(conn, project.id, "doc1.txt", "Zeta is a thing.")
    _compile(
        conn,
        project,
        analyze=[_one("Zeta is a thing.", "Zeta is a thing.", [{"name": "Zeta", "type": "other"}])],
        write=[_write("Zeta is a thing.", [{"name": "Zeta", "type": "other"}])],
        judge=[_judge()],
    )
    assert (
        conn.execute(
            "SELECT node_type FROM nodes WHERE project_id = %s AND slug = 'zeta'",
            (project.id,),
        ).fetchone()["node_type"]
        == "entity"
    )

    _register(conn, project.id, "doc2.txt", "Zeta is a concept.")
    _compile(
        conn,
        project,
        analyze=[
            _one("Zeta is a concept.", "Zeta is a concept.", [{"name": "Zeta", "type": "concept"}])
        ],
        write=[_write("Zeta is a concept.", [{"name": "Zeta", "type": "concept"}])],
        judge=[_judge()],
    )
    assert (
        conn.execute(
            "SELECT node_type FROM nodes WHERE project_id = %s AND slug = 'zeta'",
            (project.id,),
        ).fetchone()["node_type"]
        == "concept"
    )
    # The upgrade changes the rendered text, so a second version was appended.
    versions = conn.execute(
        "SELECT count(*) AS n FROM node_versions v JOIN nodes n ON n.id = v.node_id "
        "WHERE n.project_id = %s AND n.slug = 'zeta'",
        (project.id,),
    ).fetchone()["n"]
    assert versions == 2
    conn.close()


# ---------------------------------------------------------------------------
# 10. CLI
# ---------------------------------------------------------------------------


def test_document_add_registers_under_the_writer_lock(
    test_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = runner.invoke(root_app, ["project", "create", "p5-cli-lock", "--dsn", test_dsn])
    assert project.exit_code == 0, project.output

    seen: dict[str, bool] = {}
    real = compile_cli.register_document

    def spy(conn, project_id, parsed, source_uri):
        seen["locked"] = writer_lock_held(conn, project_id)
        return real(conn, project_id, parsed, source_uri)

    monkeypatch.setattr(compile_cli, "register_document", spy)
    source = tmp_path / "note.txt"
    source.write_text("Alpha joined Beta Labs in 2017.\n", encoding="utf-8")
    added = runner.invoke(
        root_app, ["document", "add", "p5-cli-lock", str(source), "--dsn", test_dsn]
    )
    assert added.exit_code == 0, added.output
    assert seen == {"locked": True}


def test_compile_no_dsn_prints_a_single_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # keep the worktree .env out of get_settings()
    monkeypatch.setenv("WIKIMIND_LIVE", "1")
    monkeypatch.setenv("WIKIMIND_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("WIKIMIND_DB", raising=False)

    result = runner.invoke(root_app, ["compile", "whatever"])
    assert result.exit_code == 2
    errors = [line for line in result.output.splitlines() if line.startswith("error:")]
    assert len(errors) == 1
    assert "no database DSN" in errors[0]


def test_document_add_no_dsn_prints_a_single_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WIKIMIND_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("WIKIMIND_DB", raising=False)
    source = tmp_path / "note.txt"
    source.write_text("text", encoding="utf-8")

    result = runner.invoke(root_app, ["document", "add", "whatever", str(source)])
    assert result.exit_code == 2
    errors = [line for line in result.output.splitlines() if line.startswith("error:")]
    assert len(errors) == 1
    assert "no database DSN" in errors[0]
