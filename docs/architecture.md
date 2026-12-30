# Architecture Overview — Module 1

## Request Flow (Layered Architecture)

```text
HTTP Client
  └── FastAPI Router (app/api/routers/)
        ├── Dependencies (app/api/deps.py: get_db, get_current_user, require_admin)
        ├── Pydantic Schemas (app/schemas/: validation & response serialization)
        └── Service Layer (app/services/: business rules, security, file storage)
              ├── Repositories (app/repositories/: SQLAlchemy queries)
              │     └── ORM Models (app/models/) ──▶ PostgreSQL 16 + pgvector
              └── StorageService (app/services/storage_service.py) ──▶ UPLOAD_DIR
```

Why separate layers?
- **Routers** handle HTTP details (paths, status codes, multipart forms).
- **Schemas** validate inputs and hide internal fields (e.g., `password_hash` is never returned).
- **Services** enforce business rules (e.g., public signup always assigns `employee`; new uploads stay `pending`).
- **Repositories** keep SQLAlchemy queries in one place so services stay readable and testable.
- **Core** (`config.py`, `security.py`, `logging.py`, `exceptions.py`) holds cross-cutting infrastructure.

---

## Database Schema (9 Entities)

| Table | Purpose | Key Integrity Rules |
| --- | --- | --- |
| `users` | Employees and admins | UUID PK, unique lowercase `email`, CHECK `role IN ('employee', 'admin')` |
| `documents` | Logical policy records | UUID PK, soft delete (`is_deleted`, `deleted_at`), nullable FK `current_version_id` |
| `document_versions` | Uploaded versions per document | Unique `(document_id, version_number)`, CHECK `NOT is_current OR status = 'ready'`, **partial unique index** enforcing at most one `is_current = true` per document |
| `document_chunks` | Parsed text chunks + embeddings (Module 2) | Unique `(document_version_id, chunk_index)`, `embedding vector(1536)` nullable, `is_active` flag |
| `chats` | User chat sessions (Module 2) | FK `user_id` (`ON DELETE CASCADE`) |
| `messages` | Messages within a chat (Module 2) | CHECK `role IN ('user', 'assistant', 'system')` |
| `citations` | Answer source links (Module 2) | FKs to doc/version/chunk use `ON DELETE SET NULL`; stores immutable `*_snapshot` metadata |
| `feedback` | Up/down ratings (Module 2) | Unique `(message_id, user_id)`, CHECK `rating IN ('up', 'down')` |
| `unanswered_questions` | Knowledge gaps log (Module 2) | Nullable FKs (`ON DELETE SET NULL`) so question analytics survive deletions |

### Embedding Dimension Note
`document_chunks.embedding` defaults to **`vector(1536)`** (`DEFAULT_EMBEDDING_DIMENSION = 1536` in `app/models/document.py`, matching `EMBEDDING_DIMENSION=1536` in `.env.example`). Any embedding model chosen in Module 2 **must** output 1536-dimensional vectors, or you must add an Alembic migration to alter the column dimension before storing vectors.

---

## Security Controls in Module 1
- **Passwords:** Hashed with **Argon2id** (`argon2-cffi`). Dummy hash verification reduces user-enumeration timing leaks during login.
- **Tokens:** Short-lived signed JWTs (`PyJWT`) with `sub`, `role`, `type="access"`, `iat`, `exp`. Algorithm allowlist is strictly read from settings (`HS256`/`HS384`/`HS512`).
- **Authorization (RBAC):** `require_admin` checks the live user record loaded from PostgreSQL (not just the JWT claim), so demoted or deactivated accounts lose access immediately.
- **Mass assignment protection:** `RegisterRequest` sets `extra="forbid"`, rejecting unexpected fields like `{"role": "admin"}`.
- **Login rate limiting:** In-memory sliding window per `(client_ip, email)`. *(Production note: replace with Redis when running multiple workers.)*
- **File upload safety:** Extension allowlist (`.pdf`, `.docx`, `.md`), MIME check, header/UTF-8 signature check, bounded streaming size check (`413` above limit), UUID-randomized filenames, path-traversal guards (`is_relative_to`), SHA-256 checksums.
- **Safe logging & errors:** JSON logger redacts sensitive keys (`password`, `token`, `authorization`, `jwt_secret_key`, etc.); `RequestValidationError` handler strips echoed input values so invalid passwords never appear in responses.

---

## Module 2 Integration Contract
Module 1 leaves uploaded files in `UPLOAD_DIR` with `document_versions.status = 'pending'` and `is_current = false`. When Module 2 implements ingestion:

1. Claim a `pending` `DocumentVersion` and read its file at `UPLOAD_DIR / version.storage_path`.
2. Parse PDF/DOCX/MD, split into chunks, and generate **1536-dim** embeddings (matching `document_chunks.embedding`).
3. Insert `document_chunks` rows for that `document_version_id`.
4. **On success (single atomic DB transaction):**
   - Set any previously current `DocumentVersion` for the same `document_id` to `is_current = false`.
   - Set the new version to `status = 'ready'`, `is_current = true`, `processed_at = now()`, `error_message = null`.
   - Update `documents.current_version_id = new_version.id`.
5. **On failure:**
   - Leave the previous `ready`/`is_current` version untouched.
   - Set the new version to `status = 'failed'`, `is_current = false`, and store a safe `error_message`.
   - Delete any partial chunks created for the failed version.
6. **During retrieval:** Always filter `documents.is_deleted = false`, `document_versions.is_current = true`, `document_versions.status = 'ready'`, and `document_chunks.is_active = true`.
