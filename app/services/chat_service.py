import logging
import uuid

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.graph.workflow import PolicyRAGWorkflow
from app.models.chat import Message
from app.models.enums import MessageRole
from app.models.user import User
from app.repositories.chat_repository import ChatRepository
from app.schemas.chat import (
    AskQuestionResponse,
    ChatDeleteResponse,
    ChatListResponse,
    ChatResponse,
    CitationResponse,
    FeedbackResponse,
    MessageListResponse,
    MessageResponse,
    UnansweredQuestionAdminResponse,
    UnansweredQuestionListResponse,
)

logger = logging.getLogger(__name__)


def _to_message_response(message: Message, user_id: uuid.UUID) -> MessageResponse:
    my_feedback = next(
        (FeedbackResponse.model_validate(fb) for fb in message.feedback_entries if fb.user_id == user_id),
        None,
    )
    return MessageResponse(
        id=message.id,
        chat_id=message.chat_id,
        role=message.role,
        content=message.content,
        created_at=message.created_at,
        citations=[CitationResponse.model_validate(c) for c in message.citations],
        my_feedback=my_feedback,
    )


class ChatService:
    def __init__(self, db: Session, workflow: PolicyRAGWorkflow | None = None) -> None:
        self.db = db
        self.chats = ChatRepository(db)
        self.workflow = workflow
        self.settings = get_settings()

    def create_chat(self, *, user: User, title: str) -> ChatResponse:
        chat = self.chats.create_chat(user_id=user.id, title=title)
        logger.info("Created chat session", extra={"chat_id": str(chat.id), "user_id": str(user.id)})
        return ChatResponse.model_validate(chat)

    def list_chats(self, *, user: User, limit: int = 50, offset: int = 0) -> ChatListResponse:
        items, total = self.chats.list_user_chats(user_id=user.id, limit=limit, offset=offset)
        return ChatListResponse(
            items=[ChatResponse.model_validate(chat) for chat in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    def delete_chat(self, *, user: User, chat_id: uuid.UUID) -> ChatDeleteResponse:
        chat = self.chats.get_user_chat(user_id=user.id, chat_id=chat_id)
        if chat is None:
            raise NotFoundError("Chat not found")
        self.chats.delete_chat(chat)
        logger.info("Deleted chat session", extra={"chat_id": str(chat_id), "user_id": str(user.id)})
        return ChatDeleteResponse(id=chat_id, deleted=True)

    def list_messages(self, *, user: User, chat_id: uuid.UUID) -> MessageListResponse:
        chat = self.chats.get_user_chat(user_id=user.id, chat_id=chat_id)
        if chat is None:
            raise NotFoundError("Chat not found")
        messages = self.chats.list_chat_messages(chat_id=chat.id)
        return MessageListResponse(
            items=[_to_message_response(msg, user.id) for msg in messages],
            total=len(messages),
        )

    def ask_question(
        self,
        *,
        user: User,
        chat_id: uuid.UUID,
        question: str,
    ) -> AskQuestionResponse:
        chat = self.chats.get_user_chat(user_id=user.id, chat_id=chat_id)
        if chat is None:
            raise NotFoundError("Chat not found")

        history = self.chats.get_recent_history(
            chat_id=chat.id,
            limit=self.settings.chat_history_limit,
        )

        rag_workflow = self.workflow if self.workflow is not None else PolicyRAGWorkflow(db=self.db)
        result = rag_workflow.run(
            user_id=str(user.id),
            chat_id=str(chat.id),
            question=question,
            history=history,
        )

        user_msg, assistant_msg = self.chats.create_turn(
            chat=chat,
            user_content=question,
            assistant_content=result.get("answer", ""),
            citations=result.get("verified_citations", []),
            log_unanswered=bool(result.get("should_log_unanswered", False)),
            unanswered_question=result.get("rewritten_question") or question,
            unanswered_reason=result.get("unanswered_reason"),
        )

        logger.info(
            "Processed chat question",
            extra={
                "chat_id": str(chat.id),
                "user_id": str(user.id),
                "refused": bool(result.get("refused", False)),
                "citation_count": len(result.get("verified_citations", [])),
                "retry_count": int(result.get("retry_count", 0)),
            },
        )
        return AskQuestionResponse(
            user_message=_to_message_response(user_msg, user.id),
            assistant_message=_to_message_response(assistant_msg, user.id),
            refused=bool(result.get("refused", False)),
            retry_count=int(result.get("retry_count", 0)),
        )

    def submit_feedback(
        self,
        *,
        user: User,
        message_id: uuid.UUID,
        rating: str,
        comment: str | None,
    ) -> FeedbackResponse:
        message = self.chats.get_user_message(user_id=user.id, message_id=message_id)
        if message is None:
            raise NotFoundError("Message not found")
        if message.role != MessageRole.ASSISTANT.value:
            raise BadRequestError("Feedback can only be submitted for assistant responses")

        feedback = self.chats.upsert_feedback(
            message_id=message.id,
            user_id=user.id,
            rating=rating,
            comment=comment,
        )
        logger.info(
            "Saved message feedback",
            extra={"message_id": str(message_id), "user_id": str(user.id), "rating": rating},
        )
        return FeedbackResponse.model_validate(feedback)

    def list_unanswered_questions(
        self,
        *,
        only_unresolved: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> UnansweredQuestionListResponse:
        items, total = self.chats.list_unanswered_questions(
            only_unresolved=only_unresolved,
            limit=limit,
            offset=offset,
        )
        return UnansweredQuestionListResponse(
            items=[UnansweredQuestionAdminResponse.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )
