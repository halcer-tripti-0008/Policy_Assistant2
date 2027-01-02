import re

from app.ingestion.schemas import ChunkDraft, ExtractedSegment

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """Normalize extracted text while keeping meaningful paragraph breaks."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = "\n".join(_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n"))
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def estimate_token_count(text: str) -> int:
    """Approximate token count without requiring a model-specific tokenizer package."""
    words = len(text.split())
    return max(1, int(round(words * 1.3))) if words else 0


def _split_with_overlap(text: str, chunk_size: int, overlap: int) -> list[tuple[str, int, int]]:
    """Split normalized text into overlapping slices preferring paragraph/sentence boundaries."""
    length = len(text)
    if length <= chunk_size:
        return [(text, 0, length)]

    spans: list[tuple[str, int, int]] = []
    start = 0

    while start < length:
        target_end = min(start + chunk_size, length)
        end = target_end

        if end < length:
            # Prefer breaking on paragraph, newline, sentence, or space in the last 30% of the window.
            search_floor = start + int(chunk_size * 0.7)
            for separator in ("\n\n", "\n", ". ", " "):
                pos = text.rfind(separator, search_floor, target_end)
                if pos != -1:
                    end = pos + (1 if separator == ". " else 0)
                    break

        piece = text[start:end].strip()
        if piece:
            spans.append((piece, start, end))

        if end >= length:
            break

        next_start = max(end - overlap, start + 1)
        start = next_start

    return spans


def chunk_segments(
    segments: list[ExtractedSegment],
    *,
    chunk_size_chars: int = 1000,
    chunk_overlap_chars: int = 150,
) -> list[ChunkDraft]:
    """Convert extracted segments into overlapping ChunkDraft objects with preserved metadata."""
    if chunk_size_chars < 50:
        raise ValueError("chunk_size_chars must be at least 50")
    if chunk_overlap_chars < 0 or chunk_overlap_chars >= chunk_size_chars:
        raise ValueError("chunk_overlap_chars must satisfy 0 <= overlap < chunk_size_chars")

    chunks: list[ChunkDraft] = []
    chunk_index = 0

    for segment_idx, segment in enumerate(segments):
        normalized = normalize_text(segment.text)
        if not normalized:
            continue

        for content, char_start, char_end in _split_with_overlap(
            normalized,
            chunk_size=chunk_size_chars,
            overlap=chunk_overlap_chars,
        ):
            chunks.append(
                ChunkDraft(
                    chunk_index=chunk_index,
                    content=content,
                    token_count=estimate_token_count(content),
                    page_number=segment.page_number,
                    section_title=segment.section_title,
                    metadata_json={
                        "source_type": segment.source_type,
                        "segment_index": segment_idx,
                        "char_start": char_start,
                        "char_end": char_end,
                        "page_number": segment.page_number,
                        "section_title": segment.section_title,
                    },
                )
            )
            chunk_index += 1

    return chunks
