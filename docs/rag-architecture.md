# RAG Architecture — Module 2

## End-to-End Pipeline

```text
Admin Upload (Module 1: status="pending", is_current=false)
        │
        ▼  POST /documents/{id}/versions/{version_id}/ingest
IngestionService (app/services/ingestion_service.py)
  ├── 1. Extract text (app/ingestion/extractors.py)
  │      ├── PDF  → real 1-indexed page_number (pypdf)
  │      ├── DOCX → headings/tables as section_title, page_number=None (python-docx)
  │      └── MD   → heading sections as section_title, page_number=None
  ├── 2. Normalize & chunk with overlap (app/ingestion/chunker.py)
  ├── 3. Embed & strictly validate 1536-dim vectors (app/rag/embeddings.py)
  └── 4. Atomic PostgreSQL transaction (row-locked: documents → document_versions)
         ├── Delete any stale partial chunks for the new version
         ├── Deactivate previous version (is_current=false) & its chunks (is_active=false)
         ├── Flush so partial unique index never sees two current rows
         ├── Insert new document_chunks (is_active=true, vector(1536))
         └── Mark new version status="ready", is_current=true, update documents.current_version_id
```

## Retrieval Safety Rules (`app/rag/retrieval.py`)

Every `PgVectorRetriever.retrieve()` query enforces ALL of these conditions in SQL:
1. `documents.is_deleted = false`
2. `documents.current_version_id = document_versions.id`
3. `document_versions.is_current = true`
4. `document_versions.status = 'ready'`
5. `document_chunks.is_active = true`
6. `document_chunks.embedding IS NOT NULL`
7. `(1.0 - cosine_distance) >= similarity_threshold`

This guarantees deleted, pending, failed, superseded, and inactive chunks can **never** leak into answers or citations.

## Embedding Provider Strategy (`app/rag/embeddings.py`)

- **Strict 1536-dim contract:** `validate_embedding_vector()` rejects wrong length, `NaN`, `Inf`, booleans, or non-numeric entries. It never silently pads or truncates.
- **`EMBEDDING_PROVIDER=deterministic` (default for offline dev/tests):** 1536-dim signed feature-hashing projection with L2 normalization. Requires zero paid API keys and works inside Docker tests and offline demos.
- **`EMBEDDING_PROVIDER=openai`:** Calls any OpenAI-compatible `POST {EMBEDDING_BASE_URL}/embeddings` endpoint (OpenAI, LiteLLM, vLLM, Ollama, etc.) via `httpx`.

## Race-Condition Protection (Delete vs. Ingest)

Both `DocumentRepository.soft_delete_and_purge_chunks()` and `IngestionService.process_version()` lock the owning row in `documents` **first** using `SELECT ... FOR UPDATE`, then `document_versions`. If a document is soft-deleted while extraction/embedding is running, Phase 3 sees `locked_doc.is_deleted == True`, rolls back without inserting chunks, and raises `ConflictError`.

## Failure & Rollback Guarantees

If extraction, chunking, embedding, or dimension validation fails on `v2`:
- `v2` is marked `status="failed"`, `is_current=false`, with a safe truncated `error_message` (no stack traces or secrets).
- Any partial chunks for `v2` are deleted.
- The previously active `ready`/`is_current` version (`v1`) stays 100% untouched.
