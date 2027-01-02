# LangGraph AI Workflow — Module 2

`app/graph/workflow.py` implements a **9-node LangGraph `StateGraph`** (`PolicyRAGState`) with conditional edges, a strict retrieval retry cap, prompt-injection safeguards, and citation verification.

## Workflow Diagram

```mermaid
flowchart TD
    START([START]) --> rewrite_followup["1. rewrite_followup"]
    rewrite_followup --> classify["2. classify_question"]
    classify -->|non-policy or unsafe| refuse_non_policy["3. refuse_non_policy"]
    refuse_non_policy --> END1([END])
    classify -->|policy question| retrieve["4. retrieve_chunks"]
    retrieve --> grade["5. grade_evidence"]
    grade -->|sufficient| generate["7. generate_answer"]
    grade -->|insufficient & retry_count < max_retries| rewrite_q["6. rewrite_search_query"]
    rewrite_q --> retrieve
    grade -->|insufficient & retries exhausted| unanswered["9. log_unanswered"]
    generate --> verify["8. verify_citations"]
    verify -->|verified citations exist| END2([END])
    verify -->|0 valid citations| unanswered
    unanswered --> END3([END])
```

## Node Responsibilities

1. **`rewrite_followup`** — Rewrites short follow-up questions (e.g., *"How many days?"*) into standalone questions using **only** the authenticated user's current chat history.
2. **`classify_question`** — Detects unsafe prompts (system-prompt extraction, secret dumps, requests for other users' chats) and off-topic questions. Routes them to `refuse_non_policy`.
3. **`refuse_non_policy`** — Returns a safe refusal without logging chitchat/unsafe prompts as policy gaps.
4. **`retrieve_chunks`** — Calls `PgVectorRetriever` with strict DB filters (non-deleted, current, `ready`, active chunks only).
5. **`grade_evidence`** — Verifies retrieved chunks are non-empty after prompt-injection sanitization and relevant to the question.
6. **`rewrite_search_query`** — Expands query terms (e.g., `wfh` → `remote work hybrid days home`, `pto` → `annual leave`) and increments `retry_count`. **Hard-capped at 2 additional attempts (3 total retrievals max).**
7. **`generate_answer`** — Wraps sanitized policy text in `<policy_evidence>` delimiters with a hardened system prompt instructing the LLM to treat document text as untrusted data and cite `[cite:<chunk_id>]` tags strictly from the evidence.
8. **`verify_citations`** — Checks every `[cite:<id>]` against the actual retrieved chunk IDs from Step 4. Drops hallucinated/unknown IDs, strips raw tags, appends a formatted `Sources:` footer (title, version, real PDF page or section title), or routes to `log_unanswered` if no valid citation remains.
9. **`log_unanswered`** — Returns a safe refusal message and sets `should_log_unanswered=True` so `ChatService` logs the anonymized question in `unanswered_questions` (with `user_id=NULL`, `chat_id=NULL`, `message_id=NULL`).

## Persistence & Checkpointing Strategy

- **Short-term graph state:** LangGraph `MemorySaver` keyed by `thread_id = f"{user_id}:{chat_id}"`.
- **Durable business data:** PostgreSQL stores `chats`, `messages`, `citations` (with immutable snapshots), `feedback`, and anonymized `unanswered_questions`.
- **Multi-worker production note:** Replace `MemorySaver` with `langgraph-checkpoint-postgres` if you run multiple API replicas and need cross-process graph-checkpoint resume.
