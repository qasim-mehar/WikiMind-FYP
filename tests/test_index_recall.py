"""Offline recall@k check: union vs RRF vs max-normalized seed scores.

Corpus: every ``seed_claims`` text in ``tests/golden/qa_questions.json`` becomes
one concept node in a single shared project, embedded with the deterministic
``FakeEmbedder`` (hash-derived vectors - no model download, no network). Each
golden question then queries that project and its target set is the concept
nodes seeded from its own claims. Because all questions share one corpus, the
other questions' pages are real distractors, which is what makes recall@k
comparable across policies at all.

The lexical stream is the question with its terms OR-joined (websearch syntax),
since plain question text is an AND of many terms and would match nothing.
This is a directional offline check on tiny data, not a benchmark: the ANN
stream is a hash embedder, so only the *relative* behaviour of the three
combination policies is meaningful. One observed run::

    mean recall@k over 15 golden questions
    union    k=1 0.0000  k=3 0.1333  k=5 0.2667  k=10 0.6167
    rrf      k=1 0.3333  k=3 0.62-0.68  k=5 0.75-0.77  k=10 0.97-0.98
    maxnorm  k=1 0.9500  k=3 0.9667  k=5 0.9667  k=10 0.9667

RRF values are ranges over observed runs (union and maxnorm were stable) because
equal-rank FTS ties break on random node version ids; the RRF-over-union gap was
stable across runs and is the only comparison asserted. The table is also recorded in
``docs/index/fusion.md``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from index_seed import seed_embedding, seed_node, seed_node_version, seed_project

from wikimind.index import ann_search, fulltext_search, rrf_fuse
from wikimind.llm import FakeEmbedder
from wikimind.prices import FAKE_EMBED_MODEL

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "qa_questions.json"
STREAM_K = 10
KS = (1, 3, 5, 10)


@pytest.fixture
def index_conn(test_dsn: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(test_dsn, autocommit=True) as conn:
        yield conn


def _load() -> dict:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def _seed_corpus(conn: psycopg.Connection) -> tuple[UUID, dict[str, set[UUID]], FakeEmbedder]:
    project_id = seed_project(conn, f"recall-{uuid4().hex[:8]}")
    embedder = FakeEmbedder()
    targets: dict[str, set[UUID]] = {}
    for entry in _load()["questions"]:
        targets[entry["id"]] = set()
        for position, seed in enumerate(entry["seed_claims"]):
            node_id = seed_node(conn, project_id, f"recall-{entry['id']}-{position}")
            version_id = seed_node_version(conn, project_id, node_id, seed["text"])
            vector = embedder.embed([seed["text"]])[0]
            seed_embedding(conn, project_id, version_id, FAKE_EMBED_MODEL, vector)
            targets[entry["id"]].add(node_id)
    # A disconnected distractor, as in the golden QA acceptance seed.
    distractor = seed_node(conn, project_id, "recall-distractor")
    dversion = seed_node_version(conn, project_id, distractor, "orbital mechanics of Mars")
    seed_embedding(
        conn,
        project_id,
        dversion,
        FAKE_EMBED_MODEL,
        embedder.embed(["orbital mechanics of Mars"])[0],
    )
    return project_id, targets, embedder


def _rankings(
    conn: psycopg.Connection,
    project_id: UUID,
    question: str,
    embedder: FakeEmbedder,
) -> dict[str, list[UUID]]:
    vector = embedder.embed([question])[0]
    ann = ann_search(conn, project_id, vector, k=STREAM_K, model=FAKE_EMBED_MODEL)
    terms = list(dict.fromkeys(question.replace("?", " ").split()))
    fts = fulltext_search(conn, project_id, " OR ".join(terms), k=STREAM_K)

    union: list[UUID] = []
    for hit in (*ann, *fts):
        if hit.node_id not in union:
            union.append(hit.node_id)

    # Max-normalized scores, exactly as the QA seed path combines them today:
    # cosine affine-mapped to [0, 1], ts_rank divided by its own maximum, the
    # stronger score kept per node, then ranked by score.
    fts_max = max((hit.rank for hit in fts), default=0.0)
    scores: dict[UUID, float] = {}
    for hit in ann:
        scores.setdefault(hit.node_id, max(0.0, min(1.0, (hit.similarity + 1.0) / 2.0)))
    for hit in fts:
        value = max(0.0, min(1.0, hit.rank / fts_max)) if fts_max > 0 else 0.0
        scores[hit.node_id] = max(scores.get(hit.node_id, 0.0), value)
    first_seen = {node_id: position for position, node_id in enumerate(union)}
    maxnorm = sorted(scores, key=lambda node_id: (-scores[node_id], first_seen[node_id]))

    return {
        "union": union,
        "rrf": [hit.node_id for hit in rrf_fuse({"ann": ann, "fts": fts})],
        "maxnorm": maxnorm,
    }


def test_recall_comparison_is_recorded(index_conn) -> None:
    project_id, targets_by_question, embedder = _seed_corpus(index_conn)
    assert all(targets_by_question.values())

    totals = {policy: dict.fromkeys(KS, 0.0) for policy in ("union", "rrf", "maxnorm")}
    for entry in _load()["questions"]:
        targets = targets_by_question[entry["id"]]
        rankings = _rankings(index_conn, project_id, entry["question"], embedder)
        for policy, ranked in rankings.items():
            for k in KS:
                totals[policy][k] += len(set(ranked[:k]) & targets) / len(targets)

    count = len(_load()["questions"])
    table = {
        policy: {k: round(value / count, 4) for k, value in per_k.items()}
        for policy, per_k in totals.items()
    }
    print("\nmean recall@k over", count, "golden questions:")
    for policy, per_k in table.items():
        print(policy, per_k)

    for policy, per_k in table.items():
        values = [per_k[k] for k in KS]
        assert all(0.0 <= value <= 1.0 for value in values), policy
        assert values == sorted(values), policy  # recall never decreases with k
    # The data supports exactly one claim: RRF beats the unranked union.
    assert sum(table["rrf"].values()) > sum(table["union"].values())
