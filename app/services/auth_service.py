import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    create_access_token,
    hash_password,
    login_rate_limiter,
    verify_dummy_password,
    verify_password,
)
from app.models.enums import UserRole
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(self, db: Session) -> None:
        self.users = UserRepository(db)
        self.settings = get_settings()

    def register_employee(self, payload: RegisterRequest) -> User:
        """Register a standard employee account. Public registration NEVER grants admin."""
        if self.users.get_by_email(payload.email) is not None:
            raise ConflictError("An account with this email already exists")

        password_hash = hash_password(payload.password)
        try:
            user = self.users.create(
                email=payload.email,
                full_name=payload.full_name,
                password_hash=password_hash,
                role=UserRole.EMPLOYEE.value,
            )
        except IntegrityError as exc:
            self.users.db.rollback()
            raise ConflictError("An account with this email already exists") from exc

        logger.info("Registered employee account", extra={"user_id": str(user.id), "role": user.role})
        return user

    def login(self, payload: LoginRequest, client_ip: str) -> TokenResponse:
        """Authenticate a user and return a signed JWT access token."""
        rate_key = f"{client_ip}:{payload.email}"
        login_rate_limiter.check(
            rate_key,
            max_attempts=self.settings.login_rate_limit_attempts,
            window_seconds=self.settings.login_rate_limit_window_seconds,
        )

        user = self.users.get_by_email(payload.email)
        if user is None:
            verify_dummy_password(payload.password)
            login_rate_limiter.record_failure(rate_key, self.settings.login_rate_limit_window_seconds)
            logger.warning("Failed login attempt", extra={"reason": "unknown_user", "client_ip": client_ip})
            raise AuthenticationError("Invalid email or password")

        if not user.is_active or not verify_password(payload.password, user.password_hash):
            login_rate_limiter.record_failure(rate_key, self.settings.login_rate_limit_window_seconds)
            logger.warning(
                "Failed login attempt",
                extra={"reason": "invalid_credentials_or_inactive", "user_id": str(user.id)},
            )
            raise AuthenticationError("Invalid email or password")

        login_rate_limiter.reset(rate_key)
        token = create_access_token(subject=user.id, role=user.role)
        logger.info("User logged in", extra={"user_id": str(user.id), "role": user.role})

        return TokenResponse(
            access_token=token,
            token_type="bearer",
            expires_in_seconds=self.settings.jwt_access_token_expire_minutes * 60,
        )
