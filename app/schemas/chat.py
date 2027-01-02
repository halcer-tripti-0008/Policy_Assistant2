import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="New chat", min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned or "New chat"


class ChatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ChatListResponse(BaseModel):
    items: list[ChatResponse]
    total: int
    limit: int
    offset: int


class ChatDeleteResponse(BaseModel):
    id: uuid.UUID
    deleted: bool


class MessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be empty")
        return cleaned


class CitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    chunk_id: uuid.UUID | None
    document_title_snapshot: str
    version_label_snapshot: str
    category_snapshot: str
    excerpt_snapshot: str
    page_number_snapshot: int | None
    section_title_snapshot: str | None
    score: float | None


class FeedbackCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment")
    @classmethod
    def strip_comment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    message_id: uuid.UUID
    rating: str
    comment: str | None
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chat_id: uuid.UUID
    role: str
    content: str
    created_at: datetime
    citations: list[CitationResponse] = []
    my_feedback: FeedbackResponse | None = None


class MessageListResponse(BaseModel):
    items: list[MessageResponse]
    total: int


class AskQuestionResponse(BaseModel):
    user_message: MessageResponse
    assistant_message: MessageResponse
    refused: bool
    retry_count: int


class UnansweredQuestionAdminResponse(BaseModel):
    """Privacy-safe view for admins: never exposes user identity, chat ID, or message history."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    question_text: str
    reason: str | None
    is_resolved: bool
    resolved_at: datetime | None
    created_at: datetime


class UnansweredQuestionListResponse(BaseModel):
    items: list[UnansweredQuestionAdminResponse]
    total: int
    limit: int
    offset: int
