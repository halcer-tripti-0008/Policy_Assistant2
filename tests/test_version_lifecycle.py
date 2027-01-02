import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.models.document import Document, DocumentChunk, DocumentVersion
from app.models.enums import DocumentVersionStatus
from app.rag.embeddings import DeterministicEmbeddingProvider
from app.services.ingestion_service import IngestionService
from app.services.storage_service import StorageService

V1_MD = b"# Annual Leave Policy\n\nFull-time employees receive 18 days of annual leave.\n"
V2_MD = b"# Annual Leave Policy\n\nFull-time employees receive 22 days of annual leave.\n"


def _upload_doc(client: TestClient, headers: dict[str, str], content: bytes = V1_MD, label: str = "1.0") -> dict:
    resp = client.post(
        "/documents",
        headers=headers,
        data={
            "title": "Annual Leave Policy",
            "category": "Leave",
            "version_label": label,
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("leave.md", content, "text/markdown")},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_version_promotion_deactivates_previous_version_and_chunks(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    employee_headers: dict[str, str],
    storage_service: StorageService,
) -> None:
    created = _upload_doc(client, admin_headers, V1_MD, "1.0")
    doc_id = uuid.UUID(created["id"])
    v1_id = uuid.UUID(created["versions"][0]["id"])

    # Employee cannot trigger ingestion -> 403
    assert client.post(f"/documents/{doc_id}/versions/{v1_id}/ingest", headers=employee_headers).status_code == 403
    # Anonymous cannot trigger ingestion -> 401
    assert client.post(f"/documents/{doc_id}/versions/{v1_id}/ingest").status_code == 401

    # Admin ingests v1 via HTTP endpoint
    ingest_v1 = client.post(f"/documents/{doc_id}/versions/{v1_id}/ingest", headers=admin_headers)
    assert ingest_v1.status_code == 200
    assert ingest_v1.json()["status"] == DocumentVersionStatus.READY.value
    assert ingest_v1.json()["is_current"] is True
    assert ingest_v1.json()["chunk_count"] >= 1

    # Upload v2 (must stay pending while v1 remains active)
    patch_resp = client.patch(
        f"/documents/{doc_id}",
        headers=admin_headers,
        data={"version_label": "2.0"},
        files={"file": ("leave_v2.md", V2_MD, "text/markdown")},
    )
    assert patch_resp.status_code == 200
    v2_id = uuid.UUID(patch_resp.json()["versions"][0]["id"])
    assert patch_resp.json()["current_version_id"] == str(v1_id)

    # Ingest v2 -> atomically promotes v2 and deactivates v1 + v1 chunks
    result_v2 = IngestionService(
        db=db_session,
        storage=storage_service,
        embedding_provider=DeterministicEmbeddingProvider(),
    ).process_version(document_id=doc_id, version_id=v2_id)
    assert result_v2.status == DocumentVersionStatus.READY.value
    assert result_v2.is_current is True

    db_session.expire_all()
    doc = db_session.get(Document, doc_id)
    v1 = db_session.get(DocumentVersion, v1_id)
    v2 = db_session.get(DocumentVersion, v2_id)
    assert doc is not None and doc.current_version_id == v2_id
    assert v1 is not None and v1.is_current is False and v1.status == DocumentVersionStatus.READY.value
    assert v2 is not None and v2.is_current is True and v2.status == DocumentVersionStatus.READY.value

    v1_chunks = db_session.scalars(select(DocumentChunk).where(DocumentChunk.document_version_id == v1_id)).all()
    v2_chunks = db_session.scalars(select(DocumentChunk).where(DocumentChunk.document_version_id == v2_id)).all()
    assert v1_chunks and all(not c.is_active for c in v1_chunks)
    assert v2_chunks and all(c.is_active for c in v2_chunks)


def test_failed_v2_ingestion_preserves_ready_v1_and_leaves_no_partial_chunks(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    storage_service: StorageService,
    upload_dir: Path,
) -> None:
    created = _upload_doc(client, admin_headers, V1_MD, "1.0")
    doc_id = uuid.UUID(created["id"])
    v1_id = uuid.UUID(created["versions"][0]["id"])

    service = IngestionService(
        db=db_session,
        storage=storage_service,
        embedding_provider=DeterministicEmbeddingProvider(),
    )
    service.process_version(document_id=doc_id, version_id=v1_id)

    # Upload a v2 file, then corrupt it on disk before ingestion runs.
    patch_resp = client.patch(
        f"/documents/{doc_id}",
        headers=admin_headers,
        data={"version_label": "2.0"},
        files={"file": ("leave_v2.md", V2_MD, "text/markdown")},
    )
    v2_id = uuid.UUID(patch_resp.json()["versions"][0]["id"])
    v2_row = db_session.get(DocumentVersion, v2_id)
    assert v2_row is not None and v2_row.storage_path is not None
    (upload_dir / v2_row.storage_path).write_bytes(b"\x00\xff\xfeinvalid-utf8")

    result_v2 = service.process_version(document_id=doc_id, version_id=v2_id)
    assert result_v2.status == DocumentVersionStatus.FAILED.value
    assert result_v2.is_current is False
    assert result_v2.chunk_count == 0
    assert result_v2.error_message is not None

    db_session.expire_all()
    doc = db_session.get(Document, doc_id)
    v1 = db_session.get(DocumentVersion, v1_id)
    v2 = db_session.get(DocumentVersion, v2_id)
    assert doc is not None and doc.current_version_id == v1_id
    assert v1 is not None and v1.is_current is True and v1.status == DocumentVersionStatus.READY.value
    assert v2 is not None and v2.is_current is False and v2.status == DocumentVersionStatus.FAILED.value

    v2_chunks = db_session.scalars(select(DocumentChunk).where(DocumentChunk.document_version_id == v2_id)).all()
    assert v2_chunks == []


def test_wrong_embedding_dimension_marks_version_failed(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    storage_service: StorageService,
) -> None:
    class BadDimEmbedder:
        dimension = 1536
        model_name = "bad-dim-mock"

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.1] * 384 for _ in texts]

        def embed_query(self, text: str) -> list[float]:
            return [0.1] * 384

    created = _upload_doc(client, admin_headers, V1_MD, "1.0")
    doc_id = uuid.UUID(created["id"])
    v1_id = uuid.UUID(created["versions"][0]["id"])

    result = IngestionService(
        db=db_session,
        storage=storage_service,
        embedding_provider=BadDimEmbedder(),
    ).process_version(document_id=doc_id, version_id=v1_id)

    assert result.status == DocumentVersionStatus.FAILED.value
    assert "dimension" in (result.error_message or "").lower()
    assert result.is_current is False


def test_deleted_document_cannot_be_promoted_during_ingestion(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    storage_service: StorageService,
) -> None:
    created = _upload_doc(client, admin_headers, V1_MD, "1.0")
    doc_id = uuid.UUID(created["id"])
    v1_id = uuid.UUID(created["versions"][0]["id"])

    class DeleteDuringEmbed:
        dimension = 1536
        model_name = "race-mock"

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            # Simulate concurrent soft-delete completing before Phase 3 locks commit.
            client.delete(f"/documents/{doc_id}", headers=admin_headers)
            return DeterministicEmbeddingProvider().embed_texts(texts)

        def embed_query(self, text: str) -> list[float]:
            return DeterministicEmbeddingProvider().embed_query(text)

    with pytest.raises(ConflictError):
        IngestionService(
            db=db_session,
            storage=storage_service,
            embedding_provider=DeleteDuringEmbed(),
        ).process_version(document_id=doc_id, version_id=v1_id)

    db_session.expire_all()
    chunks = db_session.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc_id)).all()
    assert chunks == []
