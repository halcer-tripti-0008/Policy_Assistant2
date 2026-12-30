# Project A: Policy Assistant (Module 1)

Secure employee policy management backend built with **Python 3.12**, **FastAPI**, **PostgreSQL 16 + pgvector**, **SQLAlchemy 2.0**, **Alembic**, **Argon2id**, and **JWT**.

> **Module 1 scope:** Backend foundation, database schema (all 9 entities), authentication, RBAC, and policy document management (stored as `pending`). Document parsing, chunking, embeddings, RAG retrieval, LLM calls, and LangGraph are intentionally deferred to **Module 2**.

---

## Project Structure

```text
Policy Assistant/
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 0001_initial_schema.py
├── app/
│   ├── __init__.py
│   ├── main.py
│   ├── api/
│   │   ├── deps.py
│   │   └── routers/
│   │       ├── auth.py
│   │       └── documents.py
│   ├── core/
│   │   ├── config.py
│   │   ├── exceptions.py
│   │   ├── logging.py
│   │   └── security.py
│   ├── db/
│   │   ├── base.py
│   │   └── session.py
│   ├── models/
│   │   ├── enums.py
│   │   ├── user.py
│   │   ├── document.py
│   │   └── chat.py
│   ├── repositories/
│   │   ├── user_repository.py
│   │   └── document_repository.py
│   ├── schemas/
│   │   ├── auth.py
│   │   └── document.py
│   └── services/
│       ├── auth_service.py
│       ├── document_service.py
│       └── storage_service.py
├── docs/
│   ├── architecture.md
│   └── module-1-notes.md
├── scripts/
│   ├── bootstrap_admin.py
│   └── init-test-db.sql
├── tests/
│   ├── conftest.py
│   ├── test_health.py
│   ├── test_auth.py
│   ├── test_documents.py
│   └── test_db_constraints.py
├── .dockerignore
├── .env.example
├── .gitignore
├── alembic.ini
├── docker-compose.yml
├── Dockerfile
└── pyproject.toml
```

---

## Quick Start (Docker — Recommended on Windows ARM64)

Windows Application Control may block unsigned native Python wheels (`_pydantic_core`) on ARM64 hosts. Docker runs everything inside Linux containers without weakening Windows security policies.

1. Start **Docker Desktop** and wait until the engine is running.
2. Copy the example environment file (optional for local dev defaults):
   ```powershell
   Copy-Item .env.example .env
   ```
   Generate a real JWT secret for `.env`:
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
3. Build and start PostgreSQL 16 (with `pgvector`) and the FastAPI server:
   ```powershell
   docker compose up --build
   ```
   On startup, the `api` container runs `alembic upgrade head` automatically and then launches Uvicorn on `http://localhost:8000`.
4. Open Swagger UI: `http://localhost:8000/docs`

### Create a Development Admin Account
Public registration (`POST /auth/register`) **never** creates admins. To create a dev admin account, set `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` (12+ chars, non-placeholder) in `.env` with `APP_ENV=development`, then run:

```powershell
docker compose exec api python -m scripts.bootstrap_admin
```

---

## Running Automated Tests

Tests run against a **separate** PostgreSQL database (`policy_assistant_test`), never your primary database.

```powershell
docker compose exec api python -m pytest -v
```

*(Note: `tests/conftest.py` refuses to truncate or migrate if `TEST_DATABASE_URL` equals `DATABASE_URL` or its database name does not contain `test`.)*

---

## API Endpoints & Examples

### Health
- `GET /health` -> `200 OK`:
  ```json
  { "status": "ok", "service": "policy-assistant" }
  ```
- `GET /health/db` -> `200 OK` (checks PostgreSQL connectivity and `pgvector`):
  ```json
  { "status": "ok", "database": "connected", "pgvector": true }
  ```

### Authentication
- `POST /auth/register` (`201 Created`) — public employee registration (rejects extra fields like `"role": "admin"` with `422`):
  ```json
  {
    "email": "alice@example.com",
    "full_name": "Alice Smith",
    "password": "StrongPassword123!"
  }
  ```
  Response:
  ```json
  {
    "id": "b6d9f1a0-...",
    "email": "alice@example.com",
    "full_name": "Alice Smith",
    "role": "employee",
    "is_active": true,
    "created_at": "2026-12-29T12:00:00Z"
  }
  ```
- `POST /auth/login` (`200 OK`):
  ```json
  {
    "email": "alice@example.com",
    "password": "StrongPassword123!"
  }
  ```
  Response:
  ```json
  {
    "access_token": "<jwt>",
    "token_type": "bearer",
    "expires_in_seconds": 1800
  }
  ```
- `GET /auth/me` (`200 OK`, header `Authorization: Bearer <jwt>`): returns the current user profile.

### Document Management
- `POST /documents` (`201 Created`, **admin only**, `multipart/form-data`): fields `title`, `category`, `version_label`, `effective_date` (`YYYY-MM-DD`), optional `description`, and `file` (`.pdf`, `.docx`, or `.md`, max 10 MB by default). New versions are always stored with `status: "pending"` and `is_current: false`.
- `GET /documents` (`200 OK`, authenticated): optional query params `category`, `limit`, `offset`. Returns active (non-deleted) documents.
- `GET /documents/{id}` (`200 OK`, authenticated): returns document metadata and full version history.
- `PATCH /documents/{id}` (`200 OK`, **admin only**, `multipart/form-data`): updates metadata and/or uploads a new `pending` version while preserving any existing `ready`/`is_current` version.
- `DELETE /documents/{id}` (`200 OK`, **admin only**): soft-deletes document metadata, deletes associated `document_chunks`, clears active pointers, and removes raw stored files while keeping historical `citations` snapshot metadata intact.

---

## Documentation
- [Architecture Overview](docs/architecture.md)
- [Module 1 Learning Notes & Module 2 Contract](docs/module-1-notes.md)
