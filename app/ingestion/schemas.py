from dataclasses import dataclass, field
from typing import Any


class ExtractionError(Exception):
    """Raised when a policy file cannot be safely parsed into text."""


@dataclass(frozen=True)
class ExtractedSegment:
    """A coherent unit of extracted text along with real source provenance.

    Note: page_number is populated ONLY for paginated formats like PDF.
    DOCX and Markdown MUST leave page_number as None rather than inventing page numbers.
    """

    text: str
    page_number: int | None
    section_title: str | None
    source_type: str


@dataclass(frozen=True)
class ChunkDraft:
    """Chunk ready for embedding and insertion into document_chunks."""

    chunk_index: int
    content: str
    token_count: int
    page_number: int | None
    section_title: str | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
