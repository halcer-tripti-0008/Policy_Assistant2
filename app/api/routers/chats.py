import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.graph.workflow import PolicyRAGWorkflow
from app.models.user import User
from app.schemas.chat import (
    AskQuestionResponse,
    ChatCreateRequest,
    ChatDeleteResponse,
    ChatListResponse,
    ChatResponse,
    FeedbackCreateRequest,
    FeedbackResponse,
    MessageCreateRequest,
    MessageListResponse,
)
from app.services.chat_service import ChatService

router = APIRouter(tags=["chats"])


def get_rag_workflow(db: Annotated[Session, Depends(get_db)]) -> PolicyRAGWorkflow:
    """Dependency hook so automated tests can inject mocked LLM/embedding providers."""
    return PolicyRAGWorkflow(db=db)


@router.post("/chats", response_model=ChatResponse, status_code=status.HTTP_201_CREATED)
def create_chat(
    payload: ChatCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ChatResponse:
    """Create a private chat session owned by the authenticated user."""
    return ChatService(db=db).create_chat(user=current_user, title=payload.title)


@router.get("/chats", response_model=ChatListResponse, status_code=status.HTTP_200_OK)
def list_chats(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChatListResponse:
    """List only the authenticated user's own chat sessions."""
    return ChatService(db=db).list_chats(user=current_user, limit=limit, offset=offset)


@router.delete("/chats/{chat_id}", response_model=ChatDeleteResponse, status_code=status.HTTP_200_OK)
def delete_chat(
    chat_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ChatDeleteResponse:
    """Delete a chat session owned by the authenticated user."""
    return ChatService(db=db).delete_chat(user=current_user, chat_id=chat_id)


@router.post(
    "/chats/{chat_id}/messages",
    response_model=AskQuestionResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_chat_message(
    chat_id: uuid.UUID,
    payload: MessageCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    workflow: Annotated[PolicyRAGWorkflow, Depends(get_rag_workflow)],
) -> AskQuestionResponse:
    """Ask a policy question inside an owned chat session and store the grounded response."""
    return ChatService(db=db, workflow=workflow).ask_question(
        user=current_user,
        chat_id=chat_id,
        question=payload.content,
    )


@router.get(
    "/chats/{chat_id}/messages",
    response_model=MessageListResponse,
    status_code=status.HTTP_200_OK,
)
def list_chat_messages(
    chat_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MessageListResponse:
    """Return message history and verified citations for an owned chat session."""
    return ChatService(db=db).list_messages(user=current_user, chat_id=chat_id)


@router.post(
    "/messages/{message_id}/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_200_OK,
)
def submit_message_feedback(
    message_id: uuid.UUID,
    payload: FeedbackCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FeedbackResponse:
    """Submit or update thumbs up/down feedback on an assistant message in the user's own chat."""
    return ChatService(db=db).submit_feedback(
        user=current_user,
        message_id=message_id,
        rating=payload.rating,
        comment=payload.comment,
    )
