"""Chunking contract: exact offsets, bounded windows, overlap, determinism."""

from __future__ import annotations

import itertools
import re

from wikimind.eval.chunking import (
    ChannelText,
    chunk_channels,
    make_chunk_id,
    window_spans,
)


def _paragraphs(count: int, words: int = 50) -> str:
    return "\n\n".join(
        f"Paragraph {index}. " + " ".join(f"w{index}x{word}" for word in range(words))
        for index in range(count)
    )


def test_offsets_are_exact_and_windows_bounded() -> None:
    text = _paragraphs(14)
    chunks = chunk_channels(
        [ChannelText(channel_id="chan", kind="section", text=text)],
        document_id="doc",
        document_slug="slug",
    )
    assert len(chunks) > 1
    for chunk in chunks:
        assert text[chunk.start : chunk.end] == chunk.text
        assert len(chunk.text) <= 1200
        assert chunk.channel_id == "chan"
        assert chunk.document_slug == "slug"
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))


def test_consecutive_windows_overlap() -> None:
    text = _paragraphs(20)
    chunks = chunk_channels(
        [ChannelText(channel_id="chan", kind="section", text=text)],
        document_id="doc",
        document_slug="slug",
    )
    overlaps = [
        (left.end - right.start, len(left.text))
        for left, right in itertools.pairwise(chunks)
        if right.start < left.end
    ]
    assert overlaps, "expected overlapping windows"
    for overlap, left_len in overlaps:
        ratio = overlap / left_len
        assert 0.05 <= ratio <= 0.20, ratio


def test_ids_are_deterministic_and_content_addressed() -> None:
    text = _paragraphs(6)
    first = chunk_channels(
        [ChannelText(channel_id="chan", kind="section", text=text)],
        document_id="doc",
        document_slug="slug",
    )
    second = chunk_channels(
        [ChannelText(channel_id="chan", kind="section", text=text)],
        document_id="doc",
        document_slug="slug",
    )
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert all(re.fullmatch(r"[0-9a-f]{16}", chunk.chunk_id) for chunk in first)
    assert len({chunk.chunk_id for chunk in first}) == len(first)
    assert first[0].chunk_id == make_chunk_id("doc", "slug", "chan", first[0].start, first[0].end)


def test_different_span_identity_gives_different_id() -> None:
    assert make_chunk_id("d", "a", "chan", 0, 10) != make_chunk_id("d", "b", "chan", 0, 10)
    assert make_chunk_id("d", "a", "chan", 0, 10) != make_chunk_id("d", "a", "chan", 0, 11)
    assert make_chunk_id("d1", "a", "chan", 0, 10) != make_chunk_id("d2", "a", "chan", 0, 10)


def test_empty_and_whitespace_texts_emit_nothing() -> None:
    assert chunk_channels([], document_id="d", document_slug="s") == []
    assert (
        chunk_channels(
            [ChannelText(channel_id="c", kind="section", text="   \n\n \t ")],
            document_id="d",
            document_slug="s",
        )
        == []
    )


def test_short_text_is_one_chunk() -> None:
    chunks = chunk_channels(
        [ChannelText(channel_id="c", kind="section", text="A short note about attention.")],
        document_id="d",
        document_slug="s",
    )
    assert len(chunks) == 1
    assert chunks[0].text == "A short note about attention."


def test_long_paragraph_is_split_at_word_boundaries() -> None:
    text = " ".join(f"token{index}" for index in range(400))
    spans = window_spans(text, min_chars=300, max_chars=500, overlap_ratio=0.1)
    assert len(spans) > 1
    for start, end in spans:
        assert end - start <= 500
        assert text[start:end] == text[start:end].rstrip()
    # Every window starts and ends on a token boundary of this space-joined text.
    for start, _ in spans:
        assert start == 0 or text[start - 1] == " "


def test_trailing_whitespace_does_not_duplicate_the_tail() -> None:
    text = ("word " * 300).strip() + "\n"
    spans = window_spans(text)
    assert all(text[start:end].strip() for start, end in spans)
    starts = [start for start, _ in spans]
    assert starts == sorted(set(starts))
    assert spans[-1][1] == len(text) - 1  # the trailing newline is trimmed
    short = "a short sentence ending in a newline\n"
    chunks = chunk_channels(
        [ChannelText(channel_id="c", kind="section", text=short)],
        document_id="d",
        document_slug="s",
    )
    assert len(chunks) == 1


def test_unicode_offsets_are_character_based() -> None:
    text = "Café naïve résumé. " * 120
    chunks = chunk_channels(
        [ChannelText(channel_id="c", kind="section", text=text)],
        document_id="d",
        document_slug="s",
    )
    assert chunks
    for chunk in chunks:
        assert text[chunk.start : chunk.end] == chunk.text


def test_channels_are_chunked_in_order_with_contiguous_ordinals() -> None:
    channels = [
        ChannelText(channel_id="a", kind="title", text="Title text"),
        ChannelText(channel_id="b", kind="section", text=_paragraphs(5)),
    ]
    chunks = chunk_channels(channels, document_id="d", document_slug="s")
    assert chunks[0].channel_id == "a"
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
