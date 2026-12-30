import logging
import uuid
from datetime import date

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.models.document import Document, DocumentVersion
from app.models.enums import DocumentVersionStatus
from app.models.user import User
from app.repositories.document_repository import DocumentRepository
from app.schemas.document import (
    DocumentDeleteResponse,
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentSummaryResponse,
    DocumentVersionResponse,
)
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)


def _to_summary(doc: Document) -> DocumentSummaryResponse:
    latest = doc.versions[0] if doc.versions else None
    return DocumentSummaryResponse(
        id=doc.id,
        title=doc.title,
        category=doc.category,
        description=doc.description,
        current_version_id=doc.current_version_id,
        current_version=(
            DocumentVersionResponse.model_validate(doc.current_version)
            if doc.current_version is not None
            else None
        ),
        latest_version=DocumentVersionResponse.model_validate(latest) if latest is not None else None,
        created_by_id=doc.created_by_id,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _to_detail(doc: Document) -> DocumentDetailResponse:
    return DocumentDetailResponse(
        id=doc.id,
        title=doc.title,
        category=doc.category,
        description=doc.description,
        current_version_id=doc.current_version_id,
        current_version=(
            DocumentVersionResponse.model_validate(doc.current_version)
            if doc.current_version is not None
            else None
        ),
        versions=[DocumentVersionResponse.model_validate(v) for v in doc.versions],
        created_by_id=doc.created_by_id,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


class DocumentService:
    def __init__(self, db: Session, storage: StorageService | None = None) -> None:
        self.db = db
        self.documents = DocumentRepository(db)
        self.storage = storage if storage is not None else StorageService()

    async def create_document(
        self,
        *,
        title: str,
        category: str,
        version_label: str,
        effective_date: date,
        description: str | None,
        file: UploadFile,
        actor: User,
    ) -> DocumentDetailResponse:
        """Create a document and store its initial file as a PENDING version.

        Module 1 boundary: ingestion (parsing, chunking, embeddings) belongs to Module 2,
        so new versions are never marked READY or current here.
        """
        cleaned_title = title.strip()
        cleaned_category = category.strip()
        cleaned_version_label = version_label.strip()
        if not cleaned_title:
            raise BadRequestError("Document title cannot be empty")
        if not cleaned_category:
            raise BadRequestError("Document category cannot be empty")
        if not cleaned_version_label:
            raise BadRequestError("Version label cannot be empty")

        document_id = uuid.uuid4()
        stored = await self.storage.save_upload(
            upload=file,
            document_id=document_id,
            version_number=1,
        )

        document = Document(
            id=document_id,
            title=cleaned_title,
            category=cleaned_category,
            description=description.strip() if description and description.strip() else None,
            current_version_id=None,
            is_deleted=False,
            created_by_id=actor.id,
        )
        version = DocumentVersion(
            document_id=document_id,
            version_number=1,
            version_label=cleaned_version_label,
            effective_date=effective_date,
            status=DocumentVersionStatus.PENDING.value,
            is_current=False,
            original_filename=stored.original_filename,
            content_type=stored.content_type,
            storage_path=stored.relative_storage_path,
            file_size_bytes=stored.file_size_bytes,
            sha256_checksum=stored.sha256_checksum,
            uploaded_by_id=actor.id,
        )

        try:
            self.db.add(document)
            self.db.add(version)
            self.db.commit()
        except Exception:
            self.db.rollback()
            self.storage.remove_file(stored.relative_storage_path)
            raise

        logger.info(
            "Created policy document with pending version",
            extra={
                "document_id": str(document_id),
                "version_number": 1,
                "status": DocumentVersionStatus.PENDING.value,
                "actor_id": str(actor.id),
            },
        )
        loaded = self.documents.get_active_by_id(document_id)
        assert loaded is not None
        return _to_detail(loaded)

    def list_documents(
        self,
        *,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> DocumentListResponse:
        items, total = self.documents.list_active(category=category, limit=limit, offset=offset)
        return DocumentListResponse(
            items=[_to_summary(doc) for doc in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_document(self, document_id: uuid.UUID) -> DocumentDetailResponse:
        document = self.documents.get_active_by_id(document_id)
        if document is None:
            raise NotFoundError("Document not found")
        return _to_detail(document)

    async def update_document(
        self,
        *,
        document_id: uuid.UUID,
        title: str | None,
        category: str | None,
        description: str | None,
        version_label: str | None,
        effective_date: date | None,
        file: UploadFile | None,
        actor: User,
    ) -> DocumentDetailResponse:
        """Update document metadata and/or upload a new PENDING version.

        Any existing READY/current version stays untouched until Module 2 finishes ingesting
        the new pending version and atomically promotes it.
        """
        document = self.documents.get_active_by_id(document_id)
        if document is None:
            raise NotFoundError("Document not found")

        has_metadata_change = any(
            value is not None for value in (title, category, description)
        )
        if not has_metadata_change and file is None:
            raise BadRequestError("Provide at least one metadata field or a new file to update")

        if title is not None:
            cleaned = title.strip()
            if not cleaned:
                raise BadRequestError("Document title cannot be empty")
            document.title = cleaned

        if category is not None:
            cleaned = category.strip()
            if not cleaned:
                raise BadRequestError("Document category cannot be empty")
            document.category = cleaned

        if description is not None:
            document.description = description.strip() or None

        stored_path_to_cleanup: str | None = None
        if file is not None:
            next_version_number = self.documents.get_next_version_number(document.id)
            effective_label = (
                version_label.strip()
                if version_label and version_label.strip()
                else f"{next_version_number}.0"
            )
            effective_dt = effective_date if effective_date is not None else date.today()

            stored = await self.storage.save_upload(
                upload=file,
                document_id=document.id,
                version_number=next_version_number,
            )
            stored_path_to_cleanup = stored.relative_storage_path

            new_version = DocumentVersion(
                document_id=document.id,
                version_number=next_version_number,
                version_label=effective_label,
                effective_date=effective_dt,
                status=DocumentVersionStatus.PENDING.value,
                is_current=False,
                original_filename=stored.original_filename,
                content_type=stored.content_type,
                storage_path=stored.relative_storage_path,
                file_size_bytes=stored.file_size_bytes,
                sha256_checksum=stored.sha256_checksum,
                uploaded_by_id=actor.id,
            )
            self.db.add(new_version)

        try:
            self.db.commit()
        except Exception:
            self.db.rollback()
            self.storage.remove_file(stored_path_to_cleanup)
            raise

        logger.info(
            "Updated policy document",
            extra={
                "document_id": str(document.id),
                "new_file_uploaded": file is not None,
                "actor_id": str(actor.id),
            },
        )
        loaded = self.documents.get_active_by_id(document.id)
        assert loaded is not None
        return _to_detail(loaded)

    def delete_document(self, *, document_id: uuid.UUID, actor: User) -> DocumentDeleteResponse:
        """Soft-delete document metadata and safely remove associated chunks and raw files."""
        document = self.documents.get_active_by_id(document_id)
        if document is None:
            raise NotFoundError("Document not found")

        storage_paths, removed_chunks = self.documents.soft_delete_and_purge_chunks(document)
        removed_files = sum(1 for path in storage_paths if self.storage.remove_file(path))

        logger.info(
            "Soft-deleted policy document",
            extra={
                "document_id": str(document_id),
                "removed_chunks": removed_chunks,
                "removed_files": removed_files,
                "actor_id": str(actor.id),
            },
        )
        return DocumentDeleteResponse(
            id=document_id,
            deleted=True,
            removed_chunks=removed_chunks,
            removed_files=removed_files,
        )
