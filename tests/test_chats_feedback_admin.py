import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.rag.embeddings import DeterministicEmbeddingProvider
from app.services.ingestion_service import IngestionService
from app.services.storage_service import StorageService

LEAVE_V1 = b"# Annual Leave Policy\n\nFull-time employees receive 18 days of paid annual leave per year.\n"
LEAVE_V2 = b"# Annual Leave Policy\n\nFull-time employees receive 22 days of paid annual leave per year.\n"


def _ingest_leave_v1_then_v2(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    storage_service: StorageService,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    upload = client.post(
        "/documents",
        headers=admin_headers,
        data={
            "title": "Annual Leave Policy",
            "category": "Leave",
            "version_label": "1.0",
            "effective_date": date.today().isoformat(),
        },
        files={"file": ("leave_v1.md", LEAVE_V1, "text/markdown")},
    )
    assert upload.status_code == 201
    doc_id = uuid.UUID(upload.json()["id"])
    v1_id = uuid.UUID(upload.json()["versions"][0]["id"])

    ingestion = IngestionService(
        db=db_session,
        storage=storage_service,
        embedding_provider=DeterministicEmbeddingProvider(),
    )
    ingestion.process_version(document_id=doc_id, version_id=v1_id)

    patch = client.patch(
        f"/documents/{doc_id}",
        headers=admin_headers,
        data={"version_label": "2.0"},
        files={"file": ("leave_v2.md", LEAVE_V2, "text/markdown")},
    )
    assert patch.status_code == 200
    v2_id = uuid.UUID(patch.json()["versions"][0]["id"])
    ingestion.process_version(document_id=doc_id, version_id=v2_id)
    return doc_id, v1_id, v2_id


def test_chat_lifecycle_answers_from_active_v2_only_with_citations(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
    employee_headers: dict[str, str],
    storage_service: StorageService,
) -> None:
    doc_id, _v1_id, v2_id = _ingest_leave_v1_then_v2(client, db_session, admin_headers, storage_service)

    assert client.post("/chats", json={"title": "Unauth"}).status_code == 401
    assert client.get("/chats").status_code == 401

    chat_resp = client.post("/chats", headers=employee_headers, json={"title": "Leave questions"})
    assert chat_resp.status_code == 201
    chat_id = chat_resp.json()["id"]

    ask_resp = client.post(
        f"/chats/{chat_id}/messages",
        headers=employee_headers,
        json={"content": "How many days of paid annual leave do employees receive?"},
    )
    assert ask_resp.status_code == 201, ask_resp.text
    body = ask_resp.json()
    assert body["refused"] is False
    assert "22 days" in body["assistant_message"]["content"]
    assert "18 days" not in body["assistant_message"]["content"]
    assert len(body["assistant_message"]["citations"]) >= 1
    first_cite = body["assistant_message"]["citations"][0]
    assert first_cite["document_id"] == str(doc_id)
    assert first_cite["document_version_id"] == str(v2_id)
    assert first_cite["version_label_snapshot"] == "2.0"

    msgs_resp = client.get(f"/chats/{chat_id}/messages", headers=employee_headers)
    assert msgs_resp.status_code == 200
    assert msgs_resp.json()["total"] == 2

    # Feedback on assistant message succeeds and upserts cleanly.
    assistant_id = body["assistant_message"]["id"]
    user_msg_id = body["user_message"]["id"]

    assert (
        client.post(
            f"/messages/{user_msg_id}/feedback",
            headers=employee_headers,
            json={"rating": "up"},
        ).status_code
        == 400
    )
    fb1 = client.post(
        f"/messages/{assistant_id}/feedback",
        headers=employee_headers,
        json={"rating": "up", "comment": "Helpful"},
    )
    assert fb1.status_code == 200
    fb2 = client.post(
        f"/messages/{assistant_id}/feedback",
        headers=employee_headers,
        json={"rating": "down", "comment": "Updated"},
    )
    assert fb2.status_code == 200
    assert fb2.json()["id"] == fb1.json()["id"]
    assert fb2.json()["rating"] == "down"


def test_chat_isolation_and_privacy_preserving_admin_unanswered_endpoint(
    client: TestClient,
    admin_headers: dict[str, str],
    employee_headers: dict[str, str],
) -> None:
    # Employee creates a private chat and asks an unanswered policy question.
    chat_id = client.post("/chats", headers=employee_headers, json={"title": "Private HR"}).json()["id"]
    ask = client.post(
        f"/chats/{chat_id}/messages",
        headers=employee_headers,
        json={"content": "What is our pet insurance wellness benefit allowance?"},
    )
    assert ask.status_code == 201
    assert ask.json()["refused"] is True
    assistant_id = ask.json()["assistant_message"]["id"]

    # Register a second employee.
    client.post(
        "/auth/register",
        json={
            "email": "second@example.com",
            "full_name": "Second Employee",
            "password": "SecondPassword123!",
        },
    )
    second_token = client.post(
        "/auth/login",
        json={"email": "second@example.com", "password": "SecondPassword123!"},
    ).json()["access_token"]
    second_headers = {"Authorization": f"Bearer {second_token}"}

    # Neither second employee NOR admin can read/delete/rate employee's private chat.
    for other_headers in (second_headers, admin_headers):
        assert client.get(f"/chats/{chat_id}/messages", headers=other_headers).status_code == 404
        assert client.delete(f"/chats/{chat_id}", headers=other_headers).status_code == 404
        assert (
            client.post(
                f"/messages/{assistant_id}/feedback",
                headers=other_headers,
                json={"rating": "up"},
            ).status_code
            == 404
        )
        assert client.get("/chats", headers=other_headers).json()["total"] == 0

    # Employee cannot access admin unanswered-questions endpoint -> 403.
    assert client.get("/admin/unanswered-questions", headers=employee_headers).status_code == 403

    # Admin CAN view privacy-safe unanswered question log without user/chat IDs or private content.
    admin_resp = client.get("/admin/unanswered-questions", headers=admin_headers)
    assert admin_resp.status_code == 200
    data = admin_resp.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert "pet insurance" in item["question_text"].lower()
    assert set(item.keys()) == {"id", "question_text", "reason", "is_resolved", "resolved_at", "created_at"}
    assert "user_id" not in item
    assert "chat_id" not in item
    assert "message_id" not in item

    # Owner can delete their own chat.
    assert client.delete(f"/chats/{chat_id}", headers=employee_headers).status_code == 200
    assert client.get("/chats", headers=employee_headers).json()["total"] == 0
