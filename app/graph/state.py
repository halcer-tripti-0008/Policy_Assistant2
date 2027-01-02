from typing import Any, TypedDict

from app.rag.retrieval import RetrievedChunk


class PolicyRAGState(TypedDict, total=False):
    # Request context (strictly scoped to the authenticated user & chat)
    user_id: str
    chat_id: str
    question: str
    history: list[dict[str, str]]

    # Query processing
    rewritten_question: str
    search_query: str
    is_policy_question: bool
    classification_reason: str

    # Retrieval & grading loop
    retrieved_chunks: list[RetrievedChunk]
    evidence_sufficient: bool
    retry_count: int
    max_retries: int

    # Generation & citation verification
    draft_answer: str
    answer: str
    cited_chunk_ids: list[str]
    verified_citations: list[dict[str, Any]]
    refused: bool
    unanswered_reason: str | None
    should_log_unanswered: bool

    # Execution trace for debugging/tests (no secrets or other users' data)
    trace: list[str]
