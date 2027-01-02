from collections.abc import Generator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.routers.documents import get_storage_service
from app.core.config import get_settings
from app.core.security import create_access_token, hash_password, login_rate_limiter
from app.db.session import get_db
from app.main import create_app
from app.models.enums import UserRole
from app.models.user import User
from app.services.storage_service import StorageService

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _get_safe_test_database_url() -> str:
    """Guard against ever running destructive tests on a non-test database."""
    settings = get_settings()
    test_url = settings.test_database_url
    db_name = urlsplit(test_url).path.lstrip("/").lower()

    if test_url == settings.database_url:
        raise RuntimeError("Refusing to run tests: TEST_DATABASE_URL equals DATABASE_URL.")
    if "test" not in db_name:
        raise RuntimeError(
            f"Refusing to run tests: database name {db_name!r} does not contain 'test'."
        )
    return test_url


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return _get_safe_test_database_url()


@pytest.fixture(scope="session")
def migrated_engine(test_database_url: str):
    """Apply Alembic migrations to the dedicated PostgreSQL test database once per session."""
    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    # Escape '%' because ConfigParser treats '%' as interpolation syntax.
    alembic_cfg.set_main_option("sqlalchemy.url", test_database_url.replace("%", "%%"))
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(test_database_url, pool_pre_ping=True, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> Generator[None, None, None]:
    login_rate_limiter.reset()
    yield
    login_rate_limiter.reset()


@pytest.fixture()
def db_session(migrated_engine) -> Generator[Session, None, None]:
    """Provide an isolated database session and truncate all tables after each test."""
    testing_session = sessionmaker(
        bind=migrated_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = testing_session()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        with migrated_engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE unanswered_questions, feedback, citations, messages, "
                    "chats, document_chunks, document_versions, documents, users "
                    "RESTART IDENTITY CASCADE"
                )
            )


@pytest.fixture()
def upload_dir(tmp_path: Path) -> Path:
    path = tmp_path / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture()
def storage_service(upload_dir: Path) -> StorageService:
    return StorageService(base_dir=upload_dir)


@pytest.fixture()
def client(db_session: Session, storage_service: StorageService) -> Generator[TestClient, None, None]:
    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    def override_storage() -> StorageService:
        return storage_service

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_service] = override_storage

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture()
def employee_user(db_session: Session) -> User:
    user = User(
        email="employee@example.com",
        full_name="Test Employee",
        password_hash=hash_password("EmployeePass123!"),
        role=UserRole.EMPLOYEE.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def admin_user(db_session: Session) -> User:
    user = User(
        email="admin@example.com",
        full_name="Test Admin",
        password_hash=hash_password("AdminPass123!"),
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def employee_headers(employee_user: User) -> dict[str, str]:
    token = create_access_token(subject=employee_user.id, role=employee_user.role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_headers(admin_user: User) -> dict[str, str]:
    token = create_access_token(subject=admin_user.id, role=admin_user.role)
    return {"Authorization": f"Bearer {token}"}
