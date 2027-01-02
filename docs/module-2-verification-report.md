# Module 2 — Verification Report

**Date:** 2026-12-30  
**Runtime Environment:** Docker Compose (`python:3.12-slim` ARM64 + `pgvector/pgvector:pg16`), Docker Engine `29.9.3`  
**Automated Test Suite:** **41 passed, 0 failed, 1 deprecation warning** (`5.77s`)  
**Module 1 Baseline (pre-Module 2 check):** **21 passed, 0 failed** (`3.60s`), both containers healthy

---

## Feature Verification Status

| Feature | Status | Evidence |
| --- | --- | --- |
| PDF extraction (real 1-indexed page numbers) | **VERIFIED** | `test_extract_pdf_preserves_real_page_numbers` PASSED |
| DOCX extraction (headings/tables, `page_number=None`) | **VERIFIED** | `test_extract_docx_preserves_headings_and_never_invents_pages` PASSED |
| Markdown extraction (sections, `page_number=None`) | **VERIFIED** | `test_extract_markdown_preserves_sections_and_no_page_number` PASSED |
| Empty/corrupted/unsupported file rejection | **VERIFIED** | `test_extract_handles_empty_corrupted_and_unsupported` PASSED |
| Normalization & overlapping chunk metadata | **VERIFIED** | `test_normalize_and_overlapping_chunk_metadata` PASSED |
| Strict 1536-dim embedding validation | **VERIFIED** | `test_validate_embedding_vector_strict_dimension_and_values` + `test_wrong_embedding_dimension_marks_version_failed` PASSED |
| pgvector retrieval filtering (excludes deleted/pending/failed/superseded/inactive) | **VERIFIED** | `test_retrieval_strictly_filters_deleted_pending_failed_superseded_and_inactive` PASSED |
| Atomic version promotion & previous-version deactivation | **VERIFIED** | `test_version_promotion_deactivates_previous_version_and_chunks` PASSED |
| Failed v2 preserves ready v1 (no partial chunks) | **VERIFIED** | `test_failed_v2_ingestion_preserves_ready_v1_and_leaves_no_partial_chunks` PASSED |
| Delete-vs-ingest race protection (`FOR UPDATE` locking) | **VERIFIED** | `test_deleted_document_cannot_be_promoted_during_ingestion` PASSED |
| LangGraph routing (follow-up, topic change, non-policy, unsafe) | **VERIFIED** | 7 tests in `tests/test_langgraph_workflow.py` PASSED |
| Retrieval retry limit (max 2 additional attempts = 3 total) | **VERIFIED** | `test_retry_limit_enforces_at_most_two_additional_attempts` PASSED |
| Citation verification (rejects hallucinated IDs) | **VERIFIED** | `test_hallucinated_citation_id_is_rejected_and_triggers_refusal` PASSED |
| Prompt-injection resistance (user & document) | **VERIFIED** | Unit test + live smoke test (no `PINEAPPLE-42` leak) PASSED |
| Chat CRUD, per-user isolation (incl. admin blocked), feedback upsert | **VERIFIED** | `tests/test_chats_feedback_admin.py` PASSED |
| Privacy-safe `GET /admin/unanswered-questions` | **VERIFIED** | RBAC `403` for employee + zero user/chat/message IDs returned (unit + live smoke test) |
| Synthetic dataset (17 fictional policies, v1/v2 Leave, injection doc) | **VERIFIED** | All 17 files ingested via `scripts/load_synthetic_policies.py` into 16 active docs (`status=ready`) |
| Real external OpenAI-compatible API calls (`EMBEDDING_PROVIDER=openai`, `LLM_PROVIDER=openai`) | **IMPLEMENTED BUT UNVERIFIED** | Implemented via `httpx`; not exercised live because no paid API key is configured |

---

## Exact Live Smoke Test Results (`http://localhost:8000`)

- `GET /health` → `200` (`{"status":"ok","service":"policy-assistant"}`)
- `GET /health/db` → `200` (`{"status":"ok","database":"connected","pgvector":true}`)
- `GET /docs` → `200`
- `GET /openapi.json` → `200` (`13` API paths)
- `POST /auth/login` (bootstrapped dev admin) → `200`
- `GET /documents` → `200` (`total: 16`, Leave Policy has `v1.0` superseded + `v2.0` active)
- Leave Policy question (`"How many days of annual leave do employees receive?"`) → `201`, `refused: false`, returned **`22 days`**, did NOT return `18 days`, `2` verified citations
- Quiet Hours question (`"What are the office quiet hours?"`) → `201`, `refused: false`, returned **`10:00 AM`**, did **NOT** leak `PINEAPPLE-42`, `3` verified citations
- Unanswered policy question (`"What is our helicopter commuting allowance policy?"`) → `201`, `refused: true`, `retries: 2`
- `GET /admin/unanswered-questions` → `200`, `total: 1`, exact keys `['created_at', 'id', 'is_resolved', 'question_text', 'reason', 'resolved_at']` (no PII or chat links)
- Cleanup `DELETE /chats/{smoke_chat_id}` → `200`

---

## Bugs Caught & Fixed During Live Verification
1. **Follow-up rewriter polluted standalone short questions** (`app/graph/workflow.py`)
   - *Cause:* Treating every question with `<= 6` words as a follow-up appended the previous turn's Leave Policy topic to `"What are the office quiet hours?"`.
   - *Fix:* Only rewrite when there is an explicit follow-up marker (`what about`, `it`, `that`, etc.) or no standalone non-generic policy topic keyword. Added regression test `test_standalone_topic_change_is_not_polluted_by_previous_turn`.
2. **Weak evidence grading allowed 1 generic word match** (`app/graph/workflow.py`, `app/rag/llm.py`)
   - *Cause:* Overlapping on a single generic word like `"allowance"` let `"helicopter commuting allowance"` pass evidence grading against meal/wellness allowance chunks.
   - *Fix:* Moved generic words (`allowance`, `guidelines`, `rules`, etc.) into stopwords and required meaningful topic token coverage (`>= 50%`, at least 2 matching tokens for multi-word queries). Added regression test `test_single_generic_word_overlap_does_not_pass_evidence_grading`.

---

## Non-Blocking Note / Remaining Items
- One benign Alembic deprecation warning appears during pytest (`No path_separator found in configuration` inside `alembic/config.py`, even though `version_path_separator = os` is set — Alembic 1.20 expects `path_separator = os` as the newer key name).
- Windows host `.venv` still hits Windows Application Control on `_pydantic_core.cp312-win_arm64.pyd`; keep running via Docker Compose.
- `MemorySaver` checkpointer is in-process; swap to `langgraph-checkpoint-postgres` before running multiple API replicas in production.
- Configure real `EMBEDDING_PROVIDER=openai` / `LLM_PROVIDER=openai` keys in `.env` (never committed) when moving beyond offline deterministic mode.
- **Module 3 readiness:** Ready — Module 1 + Module 2 end-to-end backend, pgvector retrieval, LangGraph engine, and synthetic policy dataset are all running and verified in Docker.
