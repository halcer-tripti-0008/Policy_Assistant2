"""Controlled development-only admin account bootstrap script.

Usage:
    python -m scripts.bootstrap_admin

Requires APP_ENV=development plus BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD in env.
"""
import sys

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.enums import UserRole
from app.repositories.user_repository import UserRepository


def main() -> int:
    settings = get_settings()

    if settings.app_env != "development":
        print(
            f"Refusing to run dev admin bootstrap when APP_ENV={settings.app_env!r}. "
            "Admin provisioning outside development must use a controlled ops workflow.",
            file=sys.stderr,
        )
        return 1

    email = (settings.bootstrap_admin_email or "").strip().lower()
    password = settings.bootstrap_admin_password or ""
    full_name = (settings.bootstrap_admin_name or "Policy Admin").strip()

    if not email or "@" not in email:
        print("BOOTSTRAP_ADMIN_EMAIL must be set to a valid email address.", file=sys.stderr)
        return 1
    if len(password) < 12 or "change-me" in password.lower():
        print(
            "BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters and not a placeholder value.",
            file=sys.stderr,
        )
        return 1

    with SessionLocal() as db:
        repo = UserRepository(db)
        existing = repo.get_by_email(email)
        if existing is not None:
            print(f"Admin bootstrap skipped: account already exists for {email} (role={existing.role}).")
            return 0

        user = repo.create(
            email=email,
            full_name=full_name,
            password_hash=hash_password(password),
            role=UserRole.ADMIN.value,
        )
        print(f"Created development admin account: id={user.id}, email={user.email}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
