from datetime import date, datetime, timezone

import pytest
from sqlalchemy.orm import Session

from app.models.document import DEFAULT_EMBEDDING_DIMENSION, Document, DocumentChunk, DocumentVersion
from app.models.enums import DocumentVersionStatus
from app.rag.embeddings import (
    DeterministicEmbeddingProvider,
    EmbeddingDimensionError,
    validate_embedding_vector,
)
from app.rag.retrieval import PgVectorRetriever


def test_validate_embedding_vector_strict_dimension_and_values() -> None:
    good = [0.0] * DEFAULT_EMBEDDING_DIMENSION
    good[0] = 1.0
    assert len(validate_embedding_vector(good)) == DEFAULT_EMBEDDING_DIMENSION

    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector([0.1] * 384)

    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector([0.1] * (DEFAULT_EMBEDDING_DIMENSION + 1))

    with_nan = [0.0] * DEFAULT_EMBEDDING_DIMENSION
    with_nan[5] = float("nan")
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector(with_nan)

    with_inf = [0.0] * DEFAULT_EMBEDDING_DIMENSION
    with_inf[5] = float("inf")
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector(with_inf)

    with_bool = [0.0] * DEFAULT_EMBEDDING_DIMENSION
    with_bool[0] = True  # type: ignore[list-item]
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector(with_bool)


def _seed_doc_with_chunk(
    db: Session,
    embedder: DeterministicEmbeddingProvider,
    *,
    title: str,
    version_label: str,
    status: str,
    is_current: bool,
    is_deleted: bool,
    chunk_active: bool,
    content: str,
    page_number: int | None = None,
    section_title: str | None = "General",
) -> tuple[Document, DocumentVersion, DocumentChunk]:
    doc = Document(title=title, category="HR", is_deleted=is_deleted)
    db.add(doc)
    db.flush()

    ver = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        version_label=version_label,
        effective_date=date.today(),
        status=status,
        is_current=is_current,
        original_filename="test.md",
        content_type="text/markdown",
        storage_path="test/v1.md",
        file_size_bytes=len(content.encode("utf-8")),
        sha256_checksum="a" * 64,
        processed_at=datetime.now(timezone.utc) if status == DocumentVersionStatus.READY.value else None,
    )
    db.add(ver)
    db.flush()

    if is_current and not is_deleted:
        doc.current_version_id = ver.id

    chunk = DocumentChunk(
        document_id=doc.id,
        document_version_id=ver.id,
        chunk_index=0,
        content=content,
        token_count=len(content.split()),
        page_number=page_number,
        section_title=section_title,
        embedding=embedder.embed_query(content),
        is_active=chunk_active,
    )
    db.add(chunk)
    db.commit()
    return doc, ver, chunk


def test_retrieval_strictly_filters_deleted_pending_failed_superseded_and_inactive(
    db_session: Session,
) -> None:
    embedder = DeterministicEmbeddingProvider()
    text = "Full-time employees receive 22 days of paid annual leave per calendar year."

    # Only this chunk is eligible for retrieval.
    valid_doc, _, valid_chunk = _seed_doc_with_chunk(
        db_session,
        embedder,
        title="Valid Leave Policy",
        version_label="2.0",
        status=DocumentVersionStatus.READY.value,
        is_current=True,
        is_deleted=False,
        chunk_active=True,
        content=text,
        page_number=1,
        section_title="Annual Leave",
    )
    # Ineligible variants:
    _seed_doc_with_chunk(
        db_session, embedder, title="Deleted Policy", version_label="1.0",
        status=DocumentVersionStatus.READY.value, is_current=True, is_deleted=True,
        chunk_active=True, content=text,
    )
    _seed_doc_with_chunk(
        db_session, embedder, title="Pending Policy", version_label="1.0",
        status=DocumentVersionStatus.PENDING.value, is_current=False, is_deleted=False,
        chunk_active=True, content=text,
    )
    _seed_doc_with_chunk(
        db_session, embedder, title="Failed Policy", version_label="1.0",
        status=DocumentVersionStatus.FAILED.value, is_current=False, is_deleted=False,
        chunk_active=True, content=text,
    )
    _seed_doc_with_chunk(
        db_session, embedder, title="Superseded Policy", version_label="1.0",
        status=DocumentVersionStatus.READY.value, is_current=False, is_deleted=False,
        chunk_active=True, content=text,
    )
    _seed_doc_with_chunk(
        db_session, embedder, title="Inactive Chunk Policy", version_label="1.0",
        status=DocumentVersionStatus.READY.value, is_current=True, is_deleted=False,
        chunk_active=False, content=text,
    )

    retriever = PgVectorRetriever(embedding_provider=embedder)
    results = retriever.retrieve(
        db_session,
        "How many days of annual leave do employees receive?",
        top_k=10,
        similarity_threshold=0.1,
    )

    assert len(results) == 1
    assert results[0].chunk_id == valid_chunk.id
    assert results[0].document_id == valid_doc.id
    assert results[0].page_number == 1

    # Very high threshold filters out low-match results.
    none_found = retriever.retrieve(
        db_session,
        "completely unrelated quantum astrophysics spacecraft",
        top_k=5,
        similarity_threshold=0.5,
    )
    assert none_found == []
