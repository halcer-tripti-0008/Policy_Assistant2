import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.routers import admin, auth, chats, documents
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.db.session import get_db

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "Starting Policy Assistant",
        extra={"env": settings.app_env, "version": settings.app_version},
    )
    yield
    logger.info("Shutting down Policy Assistant")


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Secure employee policy assistant backend (Module 1 + Module 2 RAG/LangGraph).",
        lifespan=lifespan,
    )

    register_exception_handlers(application)
    application.include_router(auth.router)
    application.include_router(documents.router)
    application.include_router(chats.router)
    application.include_router(admin.router)

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "policy-assistant",
        }

    @application.get("/health/db", tags=["health"])
    def health_db(db: Annotated[Session, Depends(get_db)]) -> JSONResponse:
        try:
            db.execute(text("SELECT 1"))
            has_vector = bool(
                db.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"))
            )
        except SQLAlchemyError:
            logger.error("Database health check failed")
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "error", "database": "unavailable", "pgvector": False},
            )

        http_status = status.HTTP_200_OK if has_vector else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=http_status,
            content={
                "status": "ok" if has_vector else "degraded",
                "database": "connected",
                "pgvector": has_vector,
            },
        )

    return application


app = create_app()
