import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.db.session import get_db
from app.models.user import User
from app.schemas.document import (
    DocumentDeleteResponse,
    DocumentDetailResponse,
    DocumentIngestionResponse,
    DocumentListResponse,
)
from app.rag.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.document_service import DocumentService
from app.services.ingestion_service import IngestionService
from app.services.storage_service import StorageService

router = APIRouter(prefix="/documents", tags=["documents"])


def get_storage_service() -> StorageService:
    """Dependency hook so tests can easily swap in a temporary upload directory."""
    return StorageService()


def get_embedding_provider_dep() -> EmbeddingProvider:
    """Dependency hook so tests can inject a mock embedding provider."""
    return get_embedding_provider()


@router.post("", response_model=DocumentDetailResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    title: Annotated[str, Form(min_length=1, max_length=255)],
    category: Annotated[str, Form(min_length=1, max_length=100)],
    version_label: Annotated[str, Form(min_length=1, max_length=50)],
    effective_date: Annotated[date, Form()],
    file: Annotated[UploadFile, File()],
    current_admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage_service)],
    description: Annotated[str | None, Form(max_length=2000)] = None,
) -> DocumentDetailResponse:
    """Admin-only: upload a new policy document (stored as PENDING until Module 2 ingests it)."""
    service = DocumentService(db=db, storage=storage)
    return await service.create_document(
        title=title,
        category=category,
        version_label=version_label,
        effective_date=effective_date,
        description=description,
        file=file,
        actor=current_admin,
    )


@router.get("", response_model=DocumentListResponse, status_code=status.HTTP_200_OK)
def list_documents(
    _current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    category: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentListResponse:
    """Authenticated users: list active (non-deleted) policy documents."""
    return DocumentService(db=db).list_documents(category=category, limit=limit, offset=offset)


@router.get("/{document_id}", response_model=DocumentDetailResponse, status_code=status.HTTP_200_OK)
def get_document(
    document_id: uuid.UUID,
    _current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DocumentDetailResponse:
    """Authenticated users: inspect one active document and its version history."""
    return DocumentService(db=db).get_document(document_id)


@router.patch("/{document_id}", response_model=DocumentDetailResponse, status_code=status.HTTP_200_OK)
async def update_document(
    document_id: uuid.UUID,
    current_admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage_service)],
    title: Annotated[str | None, Form(max_length=255)] = None,
    category: Annotated[str | None, Form(max_length=100)] = None,
    description: Annotated[str | None, Form(max_length=2000)] = None,
    version_label: Annotated[str | None, Form(max_length=50)] = None,
    effective_date: Annotated[date | None, Form()] = None,
    file: Annotated[UploadFile | None, File()] = None,
) -> DocumentDetailResponse:
    """Admin-only: update metadata and/or upload a new PENDING document version.

    Existing READY/current versions stay active until Module 2 promotes the new version.
    """
    service = DocumentService(db=db, storage=storage)
    return await service.update_document(
        document_id=document_id,
        title=title,
        category=category,
        description=description,
        version_label=version_label,
        effective_date=effective_date,
        file=file,
        actor=current_admin,
    )


@router.delete("/{document_id}", response_model=DocumentDeleteResponse, status_code=status.HTTP_200_OK)
def delete_document(
    document_id: uuid.UUID,
    current_admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage_service)],
) -> DocumentDeleteResponse:
    """Admin-only: soft-delete document metadata and remove associated chunks and stored files."""
    service = DocumentService(db=db, storage=storage)
    return service.delete_document(document_id=document_id, actor=current_admin)


@router.post(
    "/{document_id}/versions/{version_id}/ingest",
    response_model=DocumentIngestionResponse,
    status_code=status.HTTP_200_OK,
)
def ingest_document_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    _current_admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage_service)],
    embedding_provider: Annotated[EmbeddingProvider, Depends(get_embedding_provider_dep)],
) -> DocumentIngestionResponse:
    """Admin-only: parse, chunk, embed, and promote a pending policy document version."""
    result = IngestionService(
        db=db,
        storage=storage,
        embedding_provider=embedding_provider,
    ).process_version(
        document_id=document_id,
        version_id=version_id,
    )
    return DocumentIngestionResponse(
        document_id=result.document_id,
        version_id=result.version_id,
        status=result.status,
        is_current=result.is_current,
        chunk_count=result.chunk_count,
        embedding_model=result.embedding_model,
        error_message=result.error_message,
    )
