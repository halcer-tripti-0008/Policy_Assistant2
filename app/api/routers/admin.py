from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.session import get_db
from app.models.user import User
from app.schemas.chat import UnansweredQuestionListResponse
from app.services.chat_service import ChatService

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get(
    "/unanswered-questions",
    response_model=UnansweredQuestionListResponse,
    status_code=status.HTTP_200_OK,
)
def list_unanswered_questions(
    _current_admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    only_unresolved: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UnansweredQuestionListResponse:
    """Admin-only privacy-safe report of policy gaps (no user identity or private chat content)."""
    return ChatService(db=db).list_unanswered_questions(
        only_unresolved=only_unresolved,
        limit=limit,
        offset=offset,
    )
