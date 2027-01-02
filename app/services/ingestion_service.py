import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.ingestion.chunker import chunk_segments
from app.ingestion.extractors import extract_file
from app.ingestion.schemas import ExtractionError
from app.models.document import (
    DEFAULT_EMBEDDING_DIMENSION,
    Document,
    DocumentChunk,
    DocumentVersion,
)
from app.models.enums import DocumentVersionStatus
from app.rag.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    get_embedding_provider,
    validate_embedding_vector,
)
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestionResult:
    document_id: uuid.UUID
    version_id: uuid.UUID
    status: str
    is_current: bool
    chunk_count: int
    embedding_model: str | None
    error_message: str | None = None


def _safe_error_message(exc: Exception) -> str:
    """Return a concise, secret-free error message safe to store in document_versions."""
    if isinstance(exc, (ExtractionError, EmbeddingError)):
        return str(exc)[:500]
    return "Document processing failed unexpectedly"


class IngestionService:
    """Processes pending document versions into searchable pgvector chunks.

    Locking invariant: always lock `documents` BEFORE `document_versions` to prevent
    deadlocks and ensure concurrent DELETE cannot race with version promotion.
    """

    def __init__(
        self,
        db: Session,
        *,
        storage: StorageService | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self.db = db
        self.settings = get_settings()
        self.storage = storage if storage is not None else StorageService()
        self.embedding_provider = (
            embedding_provider if embedding_provider is not None else get_embedding_provider()
        )

    def _resolve_safe_file_path(self, relative_storage_path: str | None) -> Path:
        if not relative_storage_path:
            raise ExtractionError("Document version has no stored file available")

        base_dir = self.storage.base_dir.resolve()
        candidate = (base_dir / relative_storage_path).resolve()
        if not candidate.is_relative_to(base_dir):
            raise ExtractionError("Stored file path is outside the allowed upload directory")
        if not candidate.is_file():
            raise ExtractionError("Stored policy file could not be found")
        return candidate

    def _mark_failed(self, document_id: uuid.UUID, version_id: uuid.UUID, message: str) -> IngestionResult:
        """Record failure status and remove any partial chunks without touching the active version."""
        self.db.rollback()

        doc = self.db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        version = self.db.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.id == version_id, DocumentVersion.document_id == document_id)
            .with_for_update()
        )
        if version is None or (doc is not None and doc.is_deleted):
            self.db.rollback()
            raise ConflictError("Document was deleted while processing")

        self.db.execute(delete(DocumentChunk).where(DocumentChunk.document_version_id == version.id))
        version.status = DocumentVersionStatus.FAILED.value
        version.is_current = False
        version.error_message = message
        version.processed_at = datetime.now(timezone.utc)
        self.db.commit()

        logger.warning(
            "Document version ingestion failed",
            extra={
                "document_id": str(document_id),
                "version_id": str(version_id),
                "reason": message,
            },
        )
        return IngestionResult(
            document_id=document_id,
            version_id=version_id,
            status=version.status,
            is_current=False,
            chunk_count=0,
            embedding_model=self.embedding_provider.model_name,
            error_message=message,
        )

    def process_version(
        self,
        *,
        document_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> IngestionResult:
        """Parse, chunk, embed, and atomically promote a pending document version."""
        # Phase 1: Validate state and capture immutable file info before doing slow extraction/embedding work.
        doc = self.db.scalar(select(Document).where(Document.id == document_id))
        if doc is None or doc.is_deleted:
            raise NotFoundError("Document not found")

        version = self.db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.id == version_id,
                DocumentVersion.document_id == document_id,
            )
        )
        if version is None:
            raise NotFoundError("Document version not found")

        if version.status != DocumentVersionStatus.PENDING.value:
            raise ConflictError(
                f"Only 'pending' versions can be ingested (current status: '{version.status}')"
            )

        storage_path = version.storage_path
        original_filename = version.original_filename
        ext = Path(original_filename).suffix.lower()

        # Phase 2: Extract, chunk, and embed outside row locks.
        try:
            file_path = self._resolve_safe_file_path(storage_path)
            segments = extract_file(file_path, extension=ext)
            chunk_drafts = chunk_segments(
                segments,
                chunk_size_chars=self.settings.chunk_size_chars,
                chunk_overlap_chars=self.settings.chunk_overlap_chars,
            )
            if not chunk_drafts:
                raise ExtractionError("No text chunks were produced from the document")

            vectors = self.embedding_provider.embed_texts([chunk.content for chunk in chunk_drafts])
            if len(vectors) != len(chunk_drafts):
                raise EmbeddingError("Embedding count does not match chunk count")

            validated_vectors = [
                validate_embedding_vector(vec, DEFAULT_EMBEDDING_DIMENSION) for vec in vectors
            ]
        except Exception as exc:
            return self._mark_failed(document_id, version_id, _safe_error_message(exc))

        # Phase 3: Atomically re-check deletion, persist chunks, deactivate previous current version, promote new.
        try:
            locked_doc = self.db.scalar(
                select(Document).where(Document.id == document_id).with_for_update()
            )
            locked_version = self.db.scalar(
                select(DocumentVersion)
                .where(
                    DocumentVersion.id == version_id,
                    DocumentVersion.document_id == document_id,
                )
                .with_for_update()
            )
            if locked_doc is None or locked_doc.is_deleted or locked_version is None:
                self.db.rollback()
                raise ConflictError("Document was deleted before ingestion could complete")

            if locked_version.status != DocumentVersionStatus.PENDING.value:
                self.db.rollback()
                raise ConflictError(
                    f"Version status changed during processing (now '{locked_version.status}')"
                )

            # Remove any stale partial rows for this version before inserting fresh chunks.
            self.db.execute(
                delete(DocumentChunk).where(DocumentChunk.document_version_id == locked_version.id)
            )

            # Deactivate previous active chunks and previous current version FIRST so the
            # PostgreSQL partial unique index uq_document_versions_one_current is never violated.
            self.db.execute(
                update(DocumentChunk)
                .where(
                    DocumentChunk.document_id == locked_doc.id,
                    DocumentChunk.document_version_id != locked_version.id,
                    DocumentChunk.is_active.is_(True),
                )
                .values(is_active=False)
            )
            self.db.execute(
                update(DocumentVersion)
                .where(
                    DocumentVersion.document_id == locked_doc.id,
                    DocumentVersion.id != locked_version.id,
                    DocumentVersion.is_current.is_(True),
                )
                .values(is_current=False)
            )
            self.db.flush()

            new_chunks = [
                DocumentChunk(
                    document_id=locked_doc.id,
                    document_version_id=locked_version.id,
                    chunk_index=draft.chunk_index,
                    content=draft.content,
                    token_count=draft.token_count,
                    page_number=draft.page_number,
                    section_title=draft.section_title,
                    embedding=vec,
                    metadata_json={
                        **draft.metadata_json,
                        "embedding_model": self.embedding_provider.model_name,
                        "embedding_dimension": DEFAULT_EMBEDDING_DIMENSION,
                    },
                    is_active=True,
                )
                for draft, vec in zip(chunk_drafts, validated_vectors, strict=True)
            ]
            self.db.add_all(new_chunks)

            locked_version.status = DocumentVersionStatus.READY.value
            locked_version.is_current = True
            locked_version.error_message = None
            locked_version.processed_at = datetime.now(timezone.utc)
            locked_doc.current_version_id = locked_version.id

            self.db.commit()
        except ConflictError:
            raise
        except Exception as exc:
            return self._mark_failed(document_id, version_id, _safe_error_message(exc))

        logger.info(
            "Document version ingested and promoted",
            extra={
                "document_id": str(document_id),
                "version_id": str(version_id),
                "chunk_count": len(chunk_drafts),
                "embedding_model": self.embedding_provider.model_name,
            },
        )
        return IngestionResult(
            document_id=document_id,
            version_id=version_id,
            status=DocumentVersionStatus.READY.value,
            is_current=True,
            chunk_count=len(chunk_drafts),
            embedding_model=self.embedding_provider.model_name,
            error_message=None,
        )
