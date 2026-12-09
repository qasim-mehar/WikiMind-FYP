"""Paragraph-aware chunking for the RAG baseline arm (evaluation only).

The product engine never chunks: this module lives only inside
``src/wikimind/eval/``. A chunk is an addressable span of one stored channel
(the raw layer), identified by a deterministic, content-derived id.

Determinism contract: the same channel text, document slug and channel id
always produce the same chunk ids and offsets. No timestamps, randomness or
environment values enter the output.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

TARGET_CHARS = 1000
MIN_CHARS = 800
MAX_CHARS = 1200
OVERLAP_RATIO = 0.12

_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")
_NON_SPACE = re.compile(r"\S")
_SPACE = re.compile(r"\s")


@dataclass(frozen=True, slots=True)
class ChannelText:
    """The minimal view of a stored channel the chunker needs."""

    channel_id: str
    kind: str
    text: str


@dataclass(frozen=True, slots=True)
class Chunk:
    """One addressable span of a channel, with exact character offsets."""

    chunk_id: str
    document_id: str
    document_slug: str
    channel_id: str
    channel_kind: str
    ordinal: int
    start: int
    end: int
    text: str

    @property
    def ref(self) -> str:
        """The citation form shown to the answer model: ``doc:<slug>#<chunk_id>``."""

        return f"doc:{self.document_slug}#{self.chunk_id}"

    def to_dict(self) -> dict[str, object]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_slug": self.document_slug,
            "channel_id": self.channel_id,
            "channel_kind": self.channel_kind,
            "ordinal": self.ordinal,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }

    @classmethod
    def from_dict(cls, row: dict[str, object]) -> Chunk:
        return cls(
            chunk_id=str(row["chunk_id"]),
            document_id=str(row["document_id"]),
            document_slug=str(row["document_slug"]),
            channel_id=str(row["channel_id"]),
            channel_kind=str(row["channel_kind"]),
            ordinal=int(row["ordinal"]),  # type: ignore[arg-type]
            start=int(row["start"]),  # type: ignore[arg-type]
            end=int(row["end"]),  # type: ignore[arg-type]
            text=str(row["text"]),
        )


def _nfc(text: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFC", text)


def make_chunk_id(
    document_id: str, document_slug: str, channel_id: str, start: int, end: int
) -> str:
    """Deterministic 16-hex chunk id from the span's identity.

    The channel id is already a content hash of the channel text, so the span
    identity is (document id, document slug, channel, start, end). The
    ``\\x1f`` separator is the repository's content-hash convention. Document id
    is included because two documents may share a slug and channel id.
    """

    payload = "\x1f".join(
        (_nfc(document_id), _nfc(document_slug), _nfc(channel_id), str(start), str(end))
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _snap_forward(text: str, position: int, limit: int) -> int:
    """First word start at or after ``position`` (never inside a token)."""

    space = _SPACE.search(text, position, limit)
    if space is None:
        return limit
    match = _NON_SPACE.search(text, space.end(), limit)
    return match.start() if match else limit


def _last_space(text: str, low: int, high: int) -> int | None:
    for match in reversed(list(_SPACE.finditer(text, low, high))):
        return match.start()
    return None


def _paragraph_end(text: str, start: int, hard_end: int, min_chars: int) -> int | None:
    """The last paragraph boundary inside the preferred window, if any."""

    low = min(start + min_chars, hard_end)
    if low >= hard_end:
        return None
    found: int | None = None
    for match in _PARAGRAPH_BREAK.finditer(text, low, hard_end):
        found = match.start()
    return found


def window_spans(
    text: str,
    *,
    min_chars: int = MIN_CHARS,
    max_chars: int = MAX_CHARS,
    overlap_ratio: float = OVERLAP_RATIO,
) -> list[tuple[int, int]]:
    """Split ``text`` into overlapping windows bounded by ``max_chars``.

    Paragraph boundaries are preferred as window ends; a window never exceeds
    ``max_chars``. Consecutive windows overlap by roughly ``overlap_ratio`` of
    the previous window (snapped forward to a word boundary), except when the
    text is shorter than one window.
    """

    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    if min_chars < 0 or min_chars > max_chars:
        raise ValueError("min_chars must be within 0..max_chars")
    if not 0.0 <= overlap_ratio < 1.0:
        raise ValueError("overlap_ratio must be in [0, 1)")

    length = len(text)
    if length == 0:
        return []

    spans: list[tuple[int, int]] = []
    start = 0
    while start < length:
        hard_end = min(start + max_chars, length)
        if hard_end >= length:
            end = length
        else:
            end = _paragraph_end(text, start, hard_end, min_chars)
            if end is None:
                space = _last_space(text, min(start + min_chars, hard_end), hard_end)
                end = space if space is not None and space > start else hard_end
        # Never emit trailing whitespace in the span.
        while end > start and text[end - 1].isspace():
            end -= 1
        if end <= start:
            end = hard_end
        spans.append((start, end))
        # Stop when the remainder is empty or whitespace-only: trimming the
        # window end must not make the loop re-emit the same tail as new chunks.
        if end >= length or not text[end:].strip():
            break
        overlap = int((end - start) * overlap_ratio)
        next_start = _snap_forward(text, end - overlap, end) if overlap else end
        if next_start <= start:
            next_start = start + 1
        start = next_start
    return spans


def chunk_channel(
    channel: ChannelText,
    *,
    document_id: str,
    document_slug: str,
    ordinal_start: int = 0,
    min_chars: int = MIN_CHARS,
    max_chars: int = MAX_CHARS,
    overlap_ratio: float = OVERLAP_RATIO,
) -> list[Chunk]:
    """Chunk one channel; ``ordinal`` is contiguous from ``ordinal_start``."""

    chunks: list[Chunk] = []
    ordinal = ordinal_start
    for start, end in window_spans(
        channel.text,
        min_chars=min_chars,
        max_chars=max_chars,
        overlap_ratio=overlap_ratio,
    ):
        body = channel.text[start:end]
        if not body.strip():
            continue
        chunks.append(
            Chunk(
                chunk_id=make_chunk_id(
                    str(document_id), document_slug, channel.channel_id, start, end
                ),
                document_id=str(document_id),
                document_slug=document_slug,
                channel_id=channel.channel_id,
                channel_kind=channel.kind,
                ordinal=ordinal,
                start=start,
                end=end,
                text=body,
            )
        )
        ordinal += 1
    return chunks


def chunk_channels(
    channels: Sequence[ChannelText],
    *,
    document_id: str,
    document_slug: str,
    min_chars: int = MIN_CHARS,
    max_chars: int = MAX_CHARS,
    overlap_ratio: float = OVERLAP_RATIO,
) -> list[Chunk]:
    """Chunk every channel of one document in emission order."""

    chunks: list[Chunk] = []
    for channel in channels:
        chunks.extend(
            chunk_channel(
                channel,
                document_id=document_id,
                document_slug=document_slug,
                ordinal_start=len(chunks),
                min_chars=min_chars,
                max_chars=max_chars,
                overlap_ratio=overlap_ratio,
            )
        )
    return chunks
