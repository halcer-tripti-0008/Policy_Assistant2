import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.document import (
    DEFAULT_EMBEDDING_DIMENSION,
    Document,
    DocumentChunk,
    DocumentVersion,
)
from app.models.enums import DocumentVersionStatus
from app.rag.embeddings import (
    EmbeddingProvider,
    get_embedding_provider,
    validate_embedding_vector,
)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    document_title: str
    category: str
    version_label: str
    version_number: int
    content: str
    page_number: int | None
    section_title: str | None
    similarity: float


class PgVectorRetriever:
    """Retrieves top-k policy chunks strictly from active, current, READY policy versions."""

    def __init__(self, embedding_provider: EmbeddingProvider | None = None) -> None:
        self.embedding_provider = (
            embedding_provider if embedding_provider is not None else get_embedding_provider()
        )

    def retrieve(
        self,
        db: Session,
        query_text: str,
        *,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> list[RetrievedChunk]:
        settings = get_settings()
        limit = top_k if top_k is not None else settings.rag_top_k
        threshold = (
            similarity_threshold
            if similarity_threshold is not None
            else settings.rag_similarity_threshold
        )

        cleaned_query = query_text.strip()
        if not cleaned_query or limit <= 0:
            return []

        raw_vector = self.embedding_provider.embed_query(cleaned_query)
        query_vector = validate_embedding_vector(raw_vector, DEFAULT_EMBEDDING_DIMENSION)

        # pgvector cosine_distance returns (1 - cosine_similarity) in [0, 2].
        distance_expr = DocumentChunk.embedding.cosine_distance(query_vector)
        similarity_expr = (1.0 - distance_expr).label("similarity")

        stmt = (
            select(
                DocumentChunk.id,
                Document.id,
                DocumentVersion.id,
                Document.title,
                Document.category,
                DocumentVersion.version_label,
                DocumentVersion.version_number,
                DocumentChunk.content,
                DocumentChunk.page_number,
                DocumentChunk.section_title,
                similarity_expr,
            )
            .join(DocumentVersion, DocumentChunk.document_version_id == DocumentVersion.id)
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(
                Document.is_deleted.is_(False),
                Document.current_version_id == DocumentVersion.id,
                DocumentVersion.is_current.is_(True),
                DocumentVersion.status == DocumentVersionStatus.READY.value,
                DocumentChunk.is_active.is_(True),
                DocumentChunk.embedding.is_not(None),
                (1.0 - distance_expr) >= threshold,
            )
            .order_by(distance_expr.asc())
            .limit(limit)
        )

        rows = db.execute(stmt).all()
        return [
            RetrievedChunk(
                chunk_id=row[0],
                document_id=row[1],
                document_version_id=row[2],
                document_title=row[3],
                category=row[4],
                version_label=row[5],
                version_number=row[6],
                content=row[7],
                page_number=row[8],
                section_title=row[9],
                similarity=round(float(row[10]), 4),
            )
            for row in rows
        ]
