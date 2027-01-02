from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, RateLimitError

# Argon2id is the recommended password hashing algorithm (memory-hard, resistant to GPU attacks).
_password_hasher = PasswordHasher()

# Pre-computed dummy hash used when a user email doesn't exist so login timing stays consistent.
_DUMMY_HASH = _password_hasher.hash("dummy-password-for-constant-time-verification")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run Argon2 verification against a dummy hash to reduce email-enumeration timing leaks."""
    verify_password(plain_password, _DUMMY_HASH)


def create_access_token(
    subject: str | UUID,
    role: str,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed JWT access token containing subject (user id), role, and timestamps."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.jwt_access_token_expire_minutes)
    )
    payload: dict[str, Any] = {
        "sub": str(subject),
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate and decode a JWT access token; raise AuthenticationError on any failure."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "type", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid access token") from exc

    if payload.get("type") != "access":
        raise AuthenticationError("Invalid token type")

    return payload


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window limiter for failed login attempts.

    Note: In multi-worker production deployments, replace this in-memory store with Redis
    so rate limits are shared across all application processes.
    """

    def __init__(self) -> None:
        self._attempts: dict[str, deque[datetime]] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, bucket: deque[datetime], now: datetime, window_seconds: int) -> None:
        cutoff = now - timedelta(seconds=window_seconds)
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check(self, key: str, max_attempts: int, window_seconds: int) -> None:
        now = datetime.now(timezone.utc)
        with self._lock:
            bucket = self._attempts.get(key)
            if bucket is None:
                return
            self._prune(bucket, now, window_seconds)
            if not bucket:
                self._attempts.pop(key, None)
                return
            if len(bucket) >= max_attempts:
                raise RateLimitError("Too many failed login attempts. Please try again later.")

    def record_failure(self, key: str, window_seconds: int) -> None:
        now = datetime.now(timezone.utc)
        with self._lock:
            bucket = self._attempts[key]
            self._prune(bucket, now, window_seconds)
            bucket.append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._attempts.clear()
            else:
                self._attempts.pop(key, None)


login_rate_limiter = LoginRateLimiter()
