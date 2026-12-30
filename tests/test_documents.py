import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.chat import Chat, Citation, Message
from app.models.document import Document, DocumentChunk, DocumentVersion
from app.models.enums import DocumentVersionStatus, MessageRole
from app.models.user import User

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
DOCX_BYTES = b"PK\x03\x04fake-docx-archive-bytes"
MD_BYTES = b"# Remote Work Policy\nEmployees may work remotely up to two days per week.\n"


def _upload_sample_document(
    client: TestClient,
    headers: dict[str, str],
    *,
    filename: str = "leave_policy.pdf",
    content: bytes = PDF_BYTES,
    content_type: str = "application/pdf",
    title: str = "Leave Policy",
    category: str = "HR",
    version_label: str = "1.0",
) -> dict:
    response = client.post(
        "/documents",
        headers=headers,
        data={
            "title": title,
            "category": category,
            "version_label": version_label,
            "effective_date": date.today().isoformat(),
            "description": "Company leave policy",
        },
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_can_upload_pdf_docx_and_markdown_as_pending(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    pdf_doc = _upload_sample_document(
        client,
        admin_headers,
        filename="policy.pdf",
        content=PDF_BYTES,
        content_type="application/pdf",
        title="PDF Policy",
    )
    docx_doc = _upload_sample_document(
        client,
        admin_headers,
        filename="policy.docx",
        content=DOCX_BYTES,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        title="DOCX Policy",
    )
    md_doc = _upload_sample_document(
        client,
        admin_headers,
        filename="policy.md",
        content=MD_BYTES,
        content_type="text/markdown",
        title="Markdown Policy",
    )

    for doc in (pdf_doc, docx_doc, md_doc):
        # Module 1 boundary: uploaded documents MUST stay pending until Module 2 ingests them.
        assert doc["current_version_id"] is None
        assert doc["current_version"] is None
        assert len(doc["versions"]) == 1
        assert doc["versions"][0]["status"] == DocumentVersionStatus.PENDING.value
        assert doc["versions"][0]["is_current"] is False


def test_rbac_employee_and_anonymous_cannot_manage_documents(
    client: TestClient,
    admin_headers: dict[str, str],
    employee_headers: dict[str, str],
) -> None:
    created = _upload_sample_document(client, admin_headers)
    doc_id = created["id"]

    # Unauthenticated requests -> 401
    assert client.get("/documents").status_code == 401
    assert client.get(f"/documents/{doc_id}").status_code == 401
    assert (
        client.post(
            "/documents",
            data={
                "title": "Blocked",
                "category": "HR",
                "version_label": "1.0",
                "effective_date": date.today().isoformat(),
            },
            files={"file": ("policy.pdf", PDF_BYTES, "application/pdf")},
        ).status_code
        == 401
    )

    # Employee cannot upload, update, or delete -> 403
    assert (
        client.post(
            "/documents",
            headers=employee_headers,
            data={
                "title": "Blocked",
                "category": "HR",
                "version_label": "1.0",
                "effective_date": date.today().isoformat(),
            },
            files={"file": ("policy.pdf", PDF_BYTES, "application/pdf")},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/documents/{doc_id}",
            headers=employee_headers,
            data={"title": "Hacked Title"},
        ).status_code
        == 403
    )
    assert client.delete(f"/documents/{doc_id}", headers=employee_headers).status_code == 403

    # Employee CAN list and view details -> 200
    list_resp = client.get("/documents", headers=employee_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    detail_resp = client.get(f"/documents/{doc_id}", headers=employee_headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["id"] == doc_id


def test_invalid_file_type_and_bad_content_rejected(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    exe_resp = client.post(
        "/documents",
        headers=admin_headers,
        data={
            "title": "Bad File",
            "category": "IT",
            "version_label": "1.0",
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("malware.exe", b"MZfakebinary", "application/octet-stream")},
    )
    assert exe_resp.status_code == 400

    fake_pdf = client.post(
        "/documents",
        headers=admin_headers,
        data={
            "title": "Fake PDF",
            "category": "IT",
            "version_label": "1.0",
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("spoofed.pdf", b"not actually a pdf", "application/pdf")},
    )
    assert fake_pdf.status_code == 400

    empty_md = client.post(
        "/documents",
        headers=admin_headers,
        data={
            "title": "Empty MD",
            "category": "HR",
            "version_label": "1.0",
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("empty.md", b"", "text/markdown")},
    )
    assert empty_md.status_code == 400


def test_oversized_file_rejected(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    max_size = get_settings().max_upload_size_bytes
    oversized = b"%PDF-1.4\n" + (b"a" * max_size)

    response = client.post(
        "/documents",
        headers=admin_headers,
        data={
            "title": "Too Big",
            "category": "HR",
            "version_label": "1.0",
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("huge.pdf", oversized, "application/pdf")},
    )
    assert response.status_code == 413


def test_update_with_new_file_preserves_existing_ready_version(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    created = _upload_sample_document(client, admin_headers, version_label="1.0")
    doc_id = uuid.UUID(created["id"])
    v1_id = uuid.UUID(created["versions"][0]["id"])

    # Simulate Module 2 having marked v1 as ready and current.
    doc = db_session.get(Document, doc_id)
    v1 = db_session.get(DocumentVersion, v1_id)
    assert doc is not None and v1 is not None
    v1.status = DocumentVersionStatus.READY.value
    v1.is_current = True
    v1.processed_at = datetime.now(timezone.utc)
    doc.current_version_id = v1.id
    db_session.commit()

    # Upload a new version via PATCH /documents/{id}.
    patch_resp = client.patch(
        f"/documents/{doc_id}",
        headers=admin_headers,
        data={"title": "Leave Policy Updated", "version_label": "2.0"},
        files={"file": ("leave_v2.md", MD_BYTES, "text/markdown")},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()

    assert updated["title"] == "Leave Policy Updated"
    assert updated["current_version_id"] == str(v1_id)
    assert len(updated["versions"]) == 2

    versions_by_num = {v["version_number"]: v for v in updated["versions"]}
    assert versions_by_num[1]["status"] == DocumentVersionStatus.READY.value
    assert versions_by_num[1]["is_current"] is True
    assert versions_by_num[2]["status"] == DocumentVersionStatus.PENDING.value
    assert versions_by_num[2]["is_current"] is False


def test_soft_delete_cleans_chunks_and_files_while_preserving_citation_history(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    employee_user: User,
    upload_dir: Path,
) -> None:
    created = _upload_sample_document(client, admin_headers, title="Travel Policy")
    doc_id = uuid.UUID(created["id"])
    version_id = uuid.UUID(created["versions"][0]["id"])

    version = db_session.get(DocumentVersion, version_id)
    assert version is not None and version.storage_path is not None
    stored_file = upload_dir / version.storage_path
    assert stored_file.is_file()

    # Seed a chunk and a historical citation referencing that document/version/chunk.
    chunk = DocumentChunk(
        document_id=doc_id,
        document_version_id=version_id,
        chunk_index=0,
        content="Travel reimbursement limit is $200 per day.",
        token_count=9,
        page_number=2,
        section_title="Expenses",
    )
    chat = Chat(user_id=employee_user.id, title="Travel question")
    db_session.add_all([chunk, chat])
    db_session.flush()

    message = Message(chat_id=chat.id, role=MessageRole.ASSISTANT.value, content="Limit is $200/day.")
    db_session.add(message)
    db_session.flush()

    citation = Citation(
        message_id=message.id,
        document_id=doc_id,
        document_version_id=version_id,
        chunk_id=chunk.id,
        document_title_snapshot="Travel Policy",
        version_label_snapshot="1.0",
        category_snapshot="HR",
        excerpt_snapshot="Travel reimbursement limit is $200 per day.",
        page_number_snapshot=2,
        section_title_snapshot="Expenses",
        score=0.92,
    )
    db_session.add(citation)
    db_session.commit()

    # Soft delete the document via API.
    del_resp = client.delete(f"/documents/{doc_id}", headers=admin_headers)
    assert del_resp.status_code == 200
    assert del_resp.json() == {
        "id": str(doc_id),
        "deleted": True,
        "removed_chunks": 1,
        "removed_files": 1,
    }

    # Document is hidden from API, chunks are purged, stored file is removed.
    assert client.get(f"/documents/{doc_id}", headers=admin_headers).status_code == 404
    assert client.get("/documents", headers=admin_headers).json()["total"] == 0
    assert not stored_file.exists()

    remaining_chunks = db_session.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == doc_id)
    ).all()
    assert remaining_chunks == []

    # Document metadata remains soft-deleted in DB and citation snapshot survives intact.
    db_session.expire_all()
    deleted_doc = db_session.get(Document, doc_id)
    assert deleted_doc is not None and deleted_doc.is_deleted is True
    assert deleted_doc.deleted_at is not None

    saved_citation = db_session.get(Citation, citation.id)
    assert saved_citation is not None
    assert saved_citation.chunk_id is None
    assert saved_citation.document_title_snapshot == "Travel Policy"
    assert saved_citation.excerpt_snapshot == "Travel reimbursement limit is $200 per day."
