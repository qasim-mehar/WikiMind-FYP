"""Baseline retrieval: BM25, RRF tie-breaking, MMR, context budget, hybrid."""

from __future__ import annotations

from wikimind.eval.baseline_retrieve import (
    BM25Index,
    EmbeddingCache,
    MMRReranker,
    assemble_context,
    dense_search,
    embed_chunks,
    reciprocal_rank_fusion,
    retrieve,
)
from wikimind.eval.chunking import Chunk


def _chunk(chunk_id: str, text: str, *, slug: str = "doc", ordinal: int = 0) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        document_id="doc-id",
        document_slug=slug,
        channel_id="chan",
        channel_kind="section",
        ordinal=ordinal,
        start=0,
        end=len(text),
        text=text,
    )


class ConstantEmbedder:
    """Every text gets the same vector: dense ranking degenerates to tie-breaks."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


class CountingEmbedder(ConstantEmbedder):
    def __init__(self) -> None:
        self.calls = 0
        self.texts = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.texts += len(texts)
        return super().embed(texts)


def test_tokenize_is_lowercase_alphanumeric() -> None:
    from wikimind.eval.baseline_retrieve import tokenize

    assert tokenize("The Transformer-3 uses Self Attention!") == [
        "the",
        "transformer",
        "3",
        "uses",
        "self",
        "attention",
    ]


def test_bm25_ranks_the_exact_term_first() -> None:
    chunks = [
        _chunk("a", "attention mechanisms in neural networks", ordinal=0),
        _chunk("b", "the zebra crossing is a pedestrian path", ordinal=1),
        _chunk("c", "more attention and softmax details", ordinal=2),
    ]
    hits = BM25Index(chunks).search("zebra")
    assert hits[0].chunk.chunk_id == "b"
    assert all(hit.chunk.chunk_id != "a" for hit in hits)


def test_bm25_ties_break_by_slug_then_ordinal() -> None:
    chunks = [
        _chunk("z", "identical text", slug="z", ordinal=0),
        _chunk("a", "identical text", slug="a", ordinal=1),
        _chunk("m", "identical text", slug="a", ordinal=0),
    ]
    hits = BM25Index(chunks).search("identical")
    assert [hit.chunk.chunk_id for hit in hits] == ["m", "a", "z"]


def test_bm25_empty_corpus_and_empty_query() -> None:
    assert BM25Index([]).search("anything") == []
    assert BM25Index([_chunk("a", "text")]).search("") == []


def test_rrf_tie_breaks_by_first_seen() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "a"]])
    assert [item for item, _ in fused] == ["a", "b"]
    fused = reciprocal_rank_fusion([["b", "a"], ["a", "b"]])
    assert [item for item, _ in fused] == ["b", "a"]


def test_rrf_prefers_items_ranked_by_both():
    fused = dict(reciprocal_rank_fusion([["a", "b", "c"], ["b", "c", "a"]]))
    assert fused["b"] > fused["a"]
    assert fused["b"] > fused["c"]


def test_dense_search_cosine_and_tie_break() -> None:
    chunks = [_chunk("a", "x", slug="a"), _chunk("b", "y", slug="b"), _chunk("c", "z", slug="c")]
    vectors = {"a": [1.0, 0.0], "b": [1.0, 0.0], "c": [0.0, 1.0]}
    hits = dense_search(chunks, vectors, [1.0, 0.0], k=2)
    assert [hit.chunk.chunk_id for hit in hits] == ["a", "b"]
    assert hits[0].score == 1.0
    assert hits[1].score == 1.0


def test_embed_chunks_batches_and_covers_everything() -> None:
    chunks = [_chunk(str(index), f"text {index}", slug=f"d{index}") for index in range(5)]
    embedder = CountingEmbedder()
    vectors = embed_chunks(chunks, embedder, batch_size=2)
    assert set(vectors) == {chunk.chunk_id for chunk in chunks}
    assert embedder.calls == 3
    assert embedder.texts == 5
    assert embed_chunks([], embedder) == {}


def test_embedding_cache_round_trip(tmp_path) -> None:
    path = tmp_path / "cache" / "embeddings.jsonl"
    cache = EmbeddingCache(path, model="m", dim=2)
    cache.put("b", [0.0, 1.0])
    cache.put("a", [1.0, 0.0])
    cache.save()
    loaded = EmbeddingCache(path, model="m", dim=2)
    assert loaded.get("a") == [1.0, 0.0]
    assert loaded.get("b") == [0.0, 1.0]
    assert loaded.get("missing") is None
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith('{"cache_version"')
    assert lines[1].startswith('{"chunk_id": "a"')


def test_embedding_cache_invalidates_on_model_or_dimension(tmp_path) -> None:
    path = tmp_path / "embeddings.jsonl"
    cache = EmbeddingCache(path, model="m1", dim=2)
    cache.put("a", [1.0, 0.0])
    cache.save()
    assert EmbeddingCache(path, model="m2", dim=2).get("a") is None
    assert EmbeddingCache(path, model="m1", dim=3).get("a") is None
    assert EmbeddingCache(path, model="m1", dim=2).get("a") == [1.0, 0.0]


def test_embedding_cache_retain_prunes_other_corpora(tmp_path) -> None:
    path = tmp_path / "embeddings.jsonl"
    cache = EmbeddingCache(path, model="m", dim=2)
    cache.put("a", [1.0, 0.0])
    cache.put("b", [0.0, 1.0])
    cache.retain(["a"])
    cache.save()
    loaded = EmbeddingCache(path, model="m", dim=2)
    assert loaded.get("a") == [1.0, 0.0]
    assert loaded.get("b") is None


def test_context_budget_is_respected_and_truncates():
    chunks = [_chunk(f"c{index}", f"short text number {index}") for index in range(5)]
    context = assemble_context(chunks, char_budget=120)
    assert len(context.text) <= 120
    assert context.chunks
    assert context.chunks[0].chunk_id == "c0"
    assert context.truncated


def test_context_zero_budget_is_empty():
    context = assemble_context([_chunk("a", "text")], char_budget=0)
    assert context.text == ""
    assert context.chunks == ()
    assert context.truncated
    empty = assemble_context([], char_budget=0)
    assert not empty.truncated


def test_mmr_is_deterministic_and_diversifies() -> None:
    chunks = [
        _chunk("dup1", "alpha beta gamma delta", slug="a"),
        _chunk("dup2", "alpha beta gamma delta", slug="b"),
        _chunk("other", "zeta eta theta iota", slug="c"),
    ]
    vectors = {"dup1": [1.0, 0.0], "dup2": [1.0, 0.0], "other": [0.0, 1.0]}
    candidates = [
        type("R", (), {"chunk": chunks[0], "score": 1.0})(),
        type("R", (), {"chunk": chunks[1], "score": 0.99})(),
        type("R", (), {"chunk": chunks[2], "score": 0.5})(),
    ]
    reranker = MMRReranker(lambda_=0.5)
    first = reranker.rerank("q", candidates, k=2, vectors=vectors)
    second = MMRReranker(lambda_=0.5).rerank("q", candidates, k=2, vectors=vectors)
    assert [item.chunk.chunk_id for item in first] == [item.chunk.chunk_id for item in second]
    assert [item.chunk.chunk_id for item in first] == ["dup1", "other"]


def test_retrieve_on_empty_corpus():
    result = retrieve("q", [], embedder=ConstantEmbedder())
    assert result.chunks == ()
    assert result.context.text == ""
    assert result.stats["lexical_hits"] == 0


def test_hybrid_beats_naive_dense_only_on_a_rare_term():
    chunks = [
        _chunk("a", "common words only", slug="a", ordinal=0),
        _chunk("b", "common words again", slug="b", ordinal=1),
        _chunk("z", "the zebra appears exactly here", slug="z", ordinal=2),
    ]
    embedder = ConstantEmbedder()
    vectors = embed_chunks(chunks, embedder)

    dense_only = dense_search(chunks, vectors, embedder.embed(["zebra"])[0], k=1)
    assert dense_only[0].chunk.chunk_id == "a"  # dense cannot distinguish: tie-break wins

    hybrid = retrieve("zebra", chunks, embedder=embedder, vectors=vectors, k_each=3, final_k=1)
    assert [chunk.chunk_id for chunk in hybrid.chunks] == ["z"]
