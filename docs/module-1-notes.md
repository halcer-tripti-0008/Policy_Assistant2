# Module 1 — Learning Notes (Beginner-Friendly Guide)

## 1. How the Database Works
PostgreSQL stores all application data persistently inside a Docker volume (`pgdata`). The `pgvector/pgvector:pg16` image adds the `vector` extension so PostgreSQL can store high-dimensional AI embeddings right beside normal relational tables.

A second database, `policy_assistant_test`, is created automatically by `scripts/init-test-db.sql` so automated tests can safely truncate tables without ever touching real development data.

## 2. What SQLAlchemy 2.0 Does
SQLAlchemy is an **ORM (Object-Relational Mapper)**. Instead of writing raw SQL strings everywhere, you define Python classes (like `User`, `Document`, `DocumentVersion`) with typed `Mapped[...]` columns. SQLAlchemy translates operations into parameterized SQL queries—which also protects you against SQL injection by default.

## 3. Why Alembic Is Needed
SQLAlchemy models describe what the database *should* look like, while **Alembic** tracks *how to change* a live database safely over time using versioned migration files (like Git for your database schema).

- `alembic upgrade head` applies all new migrations (`0001_initial_schema.py` runs `CREATE EXTENSION vector` and creates all 9 tables).
- `alembic downgrade -1` rolls back the most recent migration cleanly.

## 4. How JWT Authentication Works
1. User registers (`POST /auth/register`) → password is hashed with **Argon2id** (one-way, salted, memory-hard) and stored in `users.password_hash`.
2. User logs in (`POST /auth/login`) → server verifies the password against the Argon2id hash and signs a **JWT** containing `sub` (user UUID), `role`, `iat` (issued at), `exp` (expiration), and `type="access"`.
3. Client sends `Authorization: Bearer <token>` on protected requests → `get_current_user` verifies the signature and expiration with `JWT_SECRET_KEY`, then fetches the user from PostgreSQL to confirm the account still exists and is active.

## 5. What RBAC Means
**Role-Based Access Control (RBAC)** restricts actions based on a user's role:
- `employee` — can view their profile (`GET /auth/me`), list documents (`GET /documents`), and read document details (`GET /documents/{id}`).
- `admin` — can also upload (`POST /documents`), update (`PATCH /documents/{id}`), and delete (`DELETE /documents/{id}`) policies.

Two critical security habits demonstrated here:
1. Never trust a client-supplied role during signup (`extra="forbid"` + hardcoded `UserRole.EMPLOYEE`).
2. Return `401 Unauthorized` when the server doesn't know *who* you are, and `403 Forbidden` when it knows who you are but you aren't allowed to do the action.

## 6. How Document Versions Are Stored
Instead of overwriting a policy file in place, every upload creates a row in `document_versions` with an incrementing `version_number` (`1`, `2`, `3`, ...), checksum, file size, and status (`pending`, `ready`, or `failed`).

Two database constraints protect data integrity even if application code has a bug:
- `CHECK (NOT is_current OR status = 'ready')` — a `pending` or `failed` version can **never** be active.
- Partial unique index `UNIQUE (document_id) WHERE is_current = true` — at most **one** version per document can be active at a time.

## 7. What Is Intentionally Deferred to Module 2
- Parsing PDF, DOCX, and Markdown text
- Splitting text into chunks
- Generating embeddings (must match **1536 dimensions** unless migrated)
- Promoting `pending` document versions to `ready` and `is_current = true`
- Vector similarity search & RAG prompt assembly
- Chat, message, citation, feedback, and unanswered-question API endpoints
- LLM integration and LangGraph workflows

## 8. Common Interview Questions from Module 1
- **Why Argon2id instead of SHA-256 for passwords?** SHA-256 is designed to be ultra-fast (great for checksums, terrible for passwords because attackers can brute-force billions/sec). Argon2id is intentionally slow and memory-hard.
- **Why soft-delete documents instead of `DELETE FROM documents`?** Soft-deleting keeps audit history and prevents dangling links, while purging `document_chunks` and raw files ensures removed policies can't be retrieved; `citations` keep immutable snapshot metadata via `ON DELETE SET NULL`.
- **Why use a partial unique index for `is_current`?** A normal `UNIQUE (document_id, is_current)` would only allow *one* `false` row per document (breaking version history!). A partial unique index `WHERE is_current = true` allows unlimited historical `false` rows while guaranteeing at most one `true` row.
- **Why separate `/health` and `/health/db`?** `/health` checks if the FastAPI process is alive (liveness); `/health/db` checks if PostgreSQL and `pgvector` are ready to serve traffic (readiness).
- **Why `expire_on_commit=False` + `populate_existing=True`?** Avoiding implicit lazy queries keeps code predictable, and `populate_existing=True` ensures reloading an updated entity refreshes relationship collections like `document.versions`.
