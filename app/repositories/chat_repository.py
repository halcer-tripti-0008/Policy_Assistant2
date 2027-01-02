import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.chat import Chat, Citation, Feedback, Message, UnansweredQuestion


class ChatRepository:
    """Data access layer enforcing strict per-user chat ownership on every query."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def create_chat(self, *, user_id: uuid.UUID, title: str) -> Chat:
        chat = Chat(user_id=user_id, title=title)
        self.db.add(chat)
        self.db.commit()
        self.db.refresh(chat)
        return chat

    def list_user_chats(
        self,
        *,
        user_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Chat], int]:
        total = (
            self.db.scalar(
                select(func.count()).select_from(Chat).where(Chat.user_id == user_id)
            )
            or 0
        )
        items = list(
            self.db.scalars(
                select(Chat)
                .where(Chat.user_id == user_id)
                .order_by(Chat.updated_at.desc(), Chat.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return items, total

    def get_user_chat(self, *, user_id: uuid.UUID, chat_id: uuid.UUID) -> Chat | None:
        return self.db.scalar(
            select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)
        )

    def delete_chat(self, chat: Chat) -> None:
        self.db.delete(chat)
        self.db.commit()

    def list_chat_messages(self, *, chat_id: uuid.UUID) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.chat_id == chat_id)
            .options(
                selectinload(Message.citations),
                selectinload(Message.feedback_entries),
            )
            .order_by(Message.created_at.asc())
            .execution_options(populate_existing=True)
        )
        return list(self.db.scalars(stmt).all())

    def get_recent_history(self, *, chat_id: uuid.UUID, limit: int) -> list[dict[str, str]]:
        rows = list(
            self.db.scalars(
                select(Message)
                .where(Message.chat_id == chat_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            ).all()
        )
        rows.reverse()
        return [{"role": row.role, "content": row.content} for row in rows]

    def create_turn(
        self,
        *,
        chat: Chat,
        user_content: str,
        assistant_content: str,
        citations: list[dict],
        log_unanswered: bool,
        unanswered_question: str | None,
        unanswered_reason: str | None,
    ) -> tuple[Message, Message]:
        user_msg = Message(chat_id=chat.id, role="user", content=user_content)
        self.db.add(user_msg)
        self.db.flush()

        assistant_msg = Message(chat_id=chat.id, role="assistant", content=assistant_content)
        self.db.add(assistant_msg)
        self.db.flush()

        for cite in citations:
            self.db.add(
                Citation(
                    message_id=assistant_msg.id,
                    document_id=cite.get("document_id"),
                    document_version_id=cite.get("document_version_id"),
                    chunk_id=cite.get("chunk_id"),
                    document_title_snapshot=cite["document_title"],
                    version_label_snapshot=cite["version_label"],
                    category_snapshot=cite["category"],
                    excerpt_snapshot=cite["excerpt"],
                    page_number_snapshot=cite.get("page_number"),
                    section_title_snapshot=cite.get("section_title"),
                    score=cite.get("score"),
                )
            )

        if log_unanswered and unanswered_question:
            # Store no user_id, chat_id, or message_id so admin reporting cannot trace private chats.
            self.db.add(
                UnansweredQuestion(
                    user_id=None,
                    chat_id=None,
                    message_id=None,
                    question_text=unanswered_question,
                    reason=unanswered_reason,
                    is_resolved=False,
                )
            )

        # Bump chat.updated_at by touching title value (keeps active conversations sorted first).
        chat.updated_at = func.now()
        self.db.commit()

        loaded_user = self.db.scalar(
            select(Message)
            .where(Message.id == user_msg.id)
            .options(selectinload(Message.citations), selectinload(Message.feedback_entries))
            .execution_options(populate_existing=True)
        )
        loaded_assistant = self.db.scalar(
            select(Message)
            .where(Message.id == assistant_msg.id)
            .options(selectinload(Message.citations), selectinload(Message.feedback_entries))
            .execution_options(populate_existing=True)
        )
        assert loaded_user is not None and loaded_assistant is not None
        return loaded_user, loaded_assistant

    def get_user_message(self, *, user_id: uuid.UUID, message_id: uuid.UUID) -> Message | None:
        return self.db.scalar(
            select(Message)
            .join(Chat, Message.chat_id == Chat.id)
            .where(Message.id == message_id, Chat.user_id == user_id)
        )

    def upsert_feedback(
        self,
        *,
        message_id: uuid.UUID,
        user_id: uuid.UUID,
        rating: str,
        comment: str | None,
    ) -> Feedback:
        existing = self.db.scalar(
            select(Feedback).where(
                Feedback.message_id == message_id,
                Feedback.user_id == user_id,
            )
        )
        if existing is not None:
            existing.rating = rating
            existing.comment = comment
            self.db.commit()
            self.db.refresh(existing)
            return existing

        feedback = Feedback(
            message_id=message_id,
            user_id=user_id,
            rating=rating,
            comment=comment,
        )
        self.db.add(feedback)
        self.db.commit()
        self.db.refresh(feedback)
        return feedback

    def list_unanswered_questions(
        self,
        *,
        only_unresolved: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[UnansweredQuestion], int]:
        filters = [UnansweredQuestion.is_resolved.is_(False)] if only_unresolved else []

        total = (
            self.db.scalar(
                select(func.count()).select_from(UnansweredQuestion).where(*filters)
            )
            or 0
        )
        items = list(
            self.db.scalars(
                select(UnansweredQuestion)
                .where(*filters)
                .order_by(UnansweredQuestion.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return items, total
