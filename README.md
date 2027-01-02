# Project A: Policy Assistant (Modules 1 & 2)

Secure employee policy assistant built with **Python 3.12**, **FastAPI**, **PostgreSQL 16 + pgvector**, **SQLAlchemy 2.0**, **Alembic**, **Argon2id**, **JWT**, and **LangGraph**.

- **Module 1:** FastAPI foundation, PostgreSQL + `pgvector(1536)`, 9 ORM models, Alembic migrations, Argon2id + JWT auth, RBAC, and policy document management (`pending` uploads).
- **Module 2:** PDF/DOCX/Markdown extraction, overlapping chunking, 1536-dim embeddings & `pgvector` retrieval, atomic version lifecycle, 9-node LangGraph RAG workflow with prompt-injection guards & citation verification, private chat/feedback APIs, privacy-safe admin unanswered-question log, and a 17-document synthetic policy dataset.

---

## Quick Start (Docker — Recommended on Windows ARM64)

1. Start **Docker Desktop** until it shows **Engine running**.
2. Create `.env` from `.env.example` (if you don't already have one):
   ```powershell
   Copy-Item .env.example .env
   ```
   Replace placeholder secrets in `.env` (generate a JWT secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
   - Default providers (`EMBEDDING_PROVIDER=deterministic`, `LLM_PROVIDER=deterministic`) run completely offline with zero paid API keys.
   - To use a real OpenAI-compatible API, set `EMBEDDING_PROVIDER=openai`, `LLM_PROVIDER=openai`, and provide `EMBEDDING_API_KEY` / `LLM_API_KEY` in `.env` (never commit `.env`).
3. Build and start PostgreSQL 16 (`pgvector`) and the FastAPI server:
   ```powershell
   docker compose up --build -d
   docker compose ps
   ```
4. Bootstrap a development admin account:
   ```powershell
   docker compose exec api python -m scripts.bootstrap_admin
   ```
5. Load & ingest the 17 fictional Northstar Demo Corp policies (includes Leave Policy v1 vs v2 and a prompt-injection test policy):
   ```powershell
   docker compose exec api python -m scripts.load_synthetic_policies
   ```
6. Open Swagger UI: `http://localhost:8000/docs`

---

## Running Automated Tests

All tests run against the isolated `policy_assistant_test` database and require **no paid API keys**:

```powershell
docker compose exec api python -m pytest -v
```

---

## API Endpoints

### Health
- `GET /health` — liveness check (`200`)
- `GET /health/db` — PostgreSQL + `pgvector` readiness check (`200` / `503`)

### Authentication
- `POST /auth/register` — public employee registration (`role` forced to `employee`)
- `POST /auth/login` — Argon2id check + rate limiting + Bearer JWT
- `GET /auth/me` — authenticated user profile

### Documents & Ingestion
- `POST /documents` — admin upload (`.pdf`/`.docx`/`.md`, stays `pending`)
- `GET /documents` — authenticated list (non-deleted only)
- `GET /documents/{id}` — authenticated detail + version history
- `PATCH /documents/{id}` — admin metadata update and/or new `pending` version
- `DELETE /documents/{id}` — admin soft delete + chunk/file cleanup (preserves citation snapshots)
- `POST /documents/{id}/versions/{version_id}/ingest` — admin: parse, chunk, embed, and atomically promote a `pending` version

### Chats, Feedback & Admin
- `POST /chats` — create private chat session
- `GET /chats` — list only the authenticated user's own chats
- `DELETE /chats/{id}` — delete an owned chat session
- `POST /chats/{id}/messages` — ask a policy question through the LangGraph RAG workflow
- `GET /chats/{id}/messages` — list messages, verified citations, and user's own feedback
- `POST /messages/{id}/feedback` — submit/update `up`/`down` feedback on an owned assistant message
- `GET /admin/unanswered-questions` — admin-only privacy-safe report of policy gaps (no user/chat IDs or private chat content)

---

## Documentation
- [Module 1 Architecture Overview](docs/architecture.md)
- [Module 1 Learning Notes](docs/module-1-notes.md)
- [Module 1 Verification Report](docs/module-1-verification-report.md)
- [RAG Architecture (Module 2)](docs/rag-architecture.md)
- [LangGraph Workflow (Module 2)](docs/langgraph-workflow.md)
- [Module 2 Learning Notes](docs/module-2-notes.md)
- [Module 2 Verification Report](docs/module-2-verification-report.md)
