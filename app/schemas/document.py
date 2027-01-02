import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class DocumentVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    version_number: int
    version_label: str
    effective_date: date
    status: str
    is_current: bool
    original_filename: str
    content_type: str
    file_size_bytes: int
    sha256_checksum: str
    error_message: str | None
    uploaded_by_id: uuid.UUID | None
    processed_at: datetime | None
    created_at: datetime


class DocumentSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    category: str
    description: str | None
    current_version_id: uuid.UUID | None
    current_version: DocumentVersionResponse | None = None
    latest_version: DocumentVersionResponse | None = None
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    category: str
    description: str | None
    current_version_id: uuid.UUID | None
    current_version: DocumentVersionResponse | None = None
    versions: list[DocumentVersionResponse]
    created_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentSummaryResponse]
    total: int
    limit: int
    offset: int


class DocumentDeleteResponse(BaseModel):
    id: uuid.UUID
    deleted: bool
    removed_chunks: int
    removed_files: int


class DocumentIngestionResponse(BaseModel):
    document_id: uuid.UUID
    version_id: uuid.UUID
    status: str
    is_current: bool
    chunk_count: int
    embedding_model: str | None
    error_message: str | None = None
