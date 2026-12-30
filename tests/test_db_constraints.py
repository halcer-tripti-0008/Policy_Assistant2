from datetime import date

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.chat import Chat, Feedback, Message
from app.models.document import Document, DocumentChunk, DocumentVersion
from app.models.enums import DocumentVersionStatus, FeedbackRating, MessageRole, UserRole
from app.models.user import User

EXPECTED_TABLES = {
    "users",
    "documents",
    "document_versions",
    "document_chunks",
    "chats",
    "messages",
    "citations",
    "feedback",
    "unanswered_questions",
}


def test_all_nine_tables_and_pgvector_exist(db_session: Session) -> None:
    inspector = inspect(db_session.bind)
    tables = set(inspector.get_table_names())
    assert EXPECTED_TABLES.issubset(tables)

    has_vector = db_session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
    )
    assert has_vector is True


def test_pending_or_failed_version_cannot_be_current(db_session: Session) -> None:
    doc = Document(title="Security Policy", category="Security")
    db_session.add(doc)
    db_session.flush()

    bad_version = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        version_label="1.0",
        effective_date=date.today(),
        status=DocumentVersionStatus.PENDING.value,
        is_current=True,
        original_filename="sec.pdf",
        content_type="application/pdf",
        storage_path="test/v1.pdf",
        file_size_bytes=100,
        sha256_checksum="a" * 64,
    )
    db_session.add(bad_version)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    doc = Document(title="Security Policy 2", category="Security")
    db_session.add(doc)
    db_session.flush()

    failed_current = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        version_label="1.0",
        effective_date=date.today(),
        status=DocumentVersionStatus.FAILED.value,
        is_current=True,
        original_filename="sec.pdf",
        content_type="application/pdf",
        storage_path="test/v1.pdf",
        file_size_bytes=100,
        sha256_checksum="b" * 64,
    )
    db_session.add(failed_current)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_only_one_current_ready_version_per_document(db_session: Session) -> None:
    doc = Document(title="Code of Conduct", category="Legal")
    db_session.add(doc)
    db_session.flush()

    v1 = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        version_label="1.0",
        effective_date=date.today(),
        status=DocumentVersionStatus.READY.value,
        is_current=True,
        original_filename="coc_v1.pdf",
        content_type="application/pdf",
        storage_path="test/v1.pdf",
        file_size_bytes=100,
        sha256_checksum="c" * 64,
    )
    db_session.add(v1)
    db_session.flush()

    v2 = DocumentVersion(
        document_id=doc.id,
        version_number=2,
        version_label="2.0",
        effective_date=date.today(),
        status=DocumentVersionStatus.READY.value,
        is_current=True,
        original_filename="coc_v2.pdf",
        content_type="application/pdf",
        storage_path="test/v2.pdf",
        file_size_bytes=120,
        sha256_checksum="d" * 64,
    )
    db_session.add(v2)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_unique_user_email_and_chunk_index_and_feedback(db_session: Session) -> None:
    user = User(
        email="unique@example.com",
        full_name="Unique User",
        password_hash=hash_password("ValidPassword123!"),
        role=UserRole.EMPLOYEE.value,
    )
    db_session.add(user)
    db_session.flush()

    dup_user = User(
        email="unique@example.com",
        full_name="Dup User",
        password_hash=hash_password("ValidPassword123!"),
        role=UserRole.EMPLOYEE.value,
    )
    db_session.add(dup_user)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Re-create clean rows for chunk and feedback uniqueness checks.
    user = User(
        email="checker@example.com",
        full_name="Checker",
        password_hash=hash_password("ValidPassword123!"),
        role=UserRole.EMPLOYEE.value,
    )
    doc = Document(title="Handbook", category="HR")
    db_session.add_all([user, doc])
    db_session.flush()

    ver = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        version_label="1.0",
        effective_date=date.today(),
        status=DocumentVersionStatus.PENDING.value,
        is_current=False,
        original_filename="handbook.md",
        content_type="text/markdown",
        storage_path="test/handbook.md",
        file_size_bytes=50,
        sha256_checksum="e" * 64,
    )
    chat = Chat(user_id=user.id, title="Q&A")
    db_session.add_all([ver, chat])
    db_session.flush()

    chunk1 = DocumentChunk(document_id=doc.id, document_version_id=ver.id, chunk_index=0, content="A")
    chunk2 = DocumentChunk(document_id=doc.id, document_version_id=ver.id, chunk_index=0, content="B")
    db_session.add_all([chunk1, chunk2])
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    user = User(
        email="fb@example.com",
        full_name="Feedback User",
        password_hash=hash_password("ValidPassword123!"),
        role=UserRole.EMPLOYEE.value,
    )
    db_session.add(user)
    db_session.flush()
    chat = Chat(user_id=user.id, title="FB Chat")
    db_session.add(chat)
    db_session.flush()
    msg = Message(chat_id=chat.id, role=MessageRole.ASSISTANT.value, content="Answer")
    db_session.add(msg)
    db_session.flush()

    fb1 = Feedback(message_id=msg.id, user_id=user.id, rating=FeedbackRating.UP.value)
    fb2 = Feedback(message_id=msg.id, user_id=user.id, rating=FeedbackRating.DOWN.value)
    db_session.add_all([fb1, fb2])
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
