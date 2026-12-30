from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

INSECURE_SECRET_MARKERS = (
    "replace-with",
    "change-me",
    "secret",
    "dev-secret",
)


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and optional .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Policy Assistant"
    app_env: Literal["development", "test", "production"] = "development"
    app_version: str = "0.1.0"
    log_level: str = "INFO"

    # Database
    database_url: str = (
        "postgresql+psycopg://policy_user:change-me-in-local-env@localhost:5432/policy_assistant"
    )
    test_database_url: str = (
        "postgresql+psycopg://policy_user:change-me-in-local-env@localhost:5432/policy_assistant_test"
    )

    # Schema-level vector dimension (Module 2 embedding model MUST match this).
    embedding_dimension: int = Field(default=1536, ge=1, le=4096)

    # Authentication & JWT
    jwt_secret_key: str = Field(
        default="dev-only-insecure-key-change-me-in-env-1234567890",
        min_length=32,
    )
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, ge=1, le=1440)

    # File uploads
    upload_dir: Path = Path("storage/uploads")
    max_upload_size_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    allowed_upload_extensions: tuple[str, ...] = (".pdf", ".docx", ".md")

    # Login rate limiting
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Development-only admin bootstrap (never used automatically on app startup)
    bootstrap_admin_email: str | None = None
    bootstrap_admin_name: str = "Policy Admin"
    bootstrap_admin_password: str | None = None

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in valid:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(valid)}")
        return normalized

    @field_validator("database_url", "test_database_url")
    @classmethod
    def validate_postgres_url(cls, value: str) -> str:
        if not value.startswith(("postgresql+psycopg://", "postgresql://")):
            raise ValueError("Database URL must use PostgreSQL (postgresql+psycopg:// or postgresql://)")
        return value

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.app_env == "production":
            lowered_secret = self.jwt_secret_key.lower()
            if any(marker in lowered_secret for marker in INSECURE_SECRET_MARKERS):
                raise ValueError("JWT_SECRET_KEY must be set to a strong unique value in production")
            if "change-me" in self.database_url.lower():
                raise ValueError("DATABASE_URL must not use placeholder credentials in production")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance so env parsing happens once per process."""
    return Settings()
