import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.document import Document, DocumentChunk, DocumentVersion


class DocumentRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_active_by_id(self, document_id: uuid.UUID) -> Document | None:
        stmt = (
            select(Document)
            .where(Document.id == document_id, Document.is_deleted.is_(False))
            .options(
                selectinload(Document.versions),
                selectinload(Document.current_version),
            )
            .execution_options(populate_existing=True)
        )
        return self.db.scalar(stmt)

    def list_active(
        self,
        *,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Document], int]:
        filters = [Document.is_deleted.is_(False)]
        if category is not None:
            filters.append(func.lower(Document.category) == category.strip().lower())

        count_stmt = select(func.count()).select_from(Document).where(*filters)
        total = self.db.scalar(count_stmt) or 0

        items_stmt = (
            select(Document)
            .where(*filters)
            .options(
                selectinload(Document.versions),
                selectinload(Document.current_version),
            )
            .order_by(Document.updated_at.desc(), Document.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(items_stmt).all())
        return items, total

    def get_next_version_number(self, document_id: uuid.UUID) -> int:
        stmt = select(func.max(DocumentVersion.version_number)).where(
            DocumentVersion.document_id == document_id
        )
        current_max = self.db.scalar(stmt)
        return (current_max or 0) + 1

    def soft_delete_and_purge_chunks(self, document: Document) -> tuple[list[str], int]:
        """Soft-delete document metadata, clear active pointers, and delete chunk rows.

        Citations keep their historical snapshot columns because their foreign keys use
        ON DELETE SET NULL. Returns (storage_paths_to_remove, deleted_chunk_count).
        """
        storage_paths = [
            version.storage_path
            for version in document.versions
            if version.storage_path is not None
        ]

        chunk_result = self.db.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document.id)
        )
        removed_chunks = chunk_result.rowcount or 0

        document.current_version_id = None
        document.is_deleted = True
        document.deleted_at = datetime.now(timezone.utc)

        for version in document.versions:
            version.is_current = False
            version.storage_path = None

        self.db.commit()
        return storage_paths, removed_chunks
