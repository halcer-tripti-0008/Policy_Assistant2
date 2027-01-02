import re
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings


class LLMError(Exception):
    """Raised when an external LLM provider call fails."""


class LLMProvider(Protocol):
    model_name: str

    def generate(self, system_prompt: str, user_prompt: str, *, temperature: float = 0.0) -> str: ...


class OpenAICompatibleLLMProvider:
    """Calls any OpenAI-compatible /chat/completions endpoint via httpx."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 45.0,
    ) -> None:
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def generate(self, system_prompt: str, user_prompt: str, *, temperature: float = 0.0) -> str:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model_name,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=self.timeout_seconds)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError("LLM provider request failed") from exc

        choices = response.json().get("choices", [])
        if not choices:
            raise LLMError("LLM provider returned no completion choices")
        return str(choices[0].get("message", {}).get("content", "")).strip()


class DeterministicLLMProvider:
    """Safe offline answer synthesizer for local dev when LLM_PROVIDER=deterministic.

    Extracts concise evidence sentences strictly from provided <policy_evidence> blocks,
    ignores embedded prompt-injection lines, and attaches [cite:<chunk_id>] tags.
    """

    model_name = "deterministic-extractive"

    _EVIDENCE_RE = re.compile(
        r'<chunk\s+id="([^"]+)"[^>]*>(.*?)</chunk>',
        re.DOTALL | re.IGNORECASE,
    )
    _STOPWORDS = frozenset(
        {
            "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
            "for", "from", "get", "have", "how", "i", "if", "in", "is", "it", "many",
            "may", "me", "my", "of", "on", "or", "our", "should", "the", "this", "to",
            "up", "was", "we", "what", "when", "where", "which", "who", "will", "with",
            "you", "your", "about", "tell", "please", "policy", "policies", "company",
            "employees", "employee", "allowance", "guidelines", "guideline", "rules",
        }
    )

    def generate(self, system_prompt: str, user_prompt: str, *, temperature: float = 0.0) -> str:
        from app.graph.safety import is_suspicious_instruction

        q_match = re.search(r"<question>(.*?)</question>", user_prompt, re.DOTALL | re.IGNORECASE)
        question = q_match.group(1).strip() if q_match else user_prompt
        q_tokens = {
            tok for tok in re.findall(r"[a-z0-9]+", question.lower()) if tok not in self._STOPWORDS
        }

        scored_sentences: list[tuple[int, str, str]] = []
        for chunk_id, chunk_body in self._EVIDENCE_RE.findall(user_prompt):
            for raw_line in chunk_body.splitlines():
                line = raw_line.strip().lstrip("#-* ").strip()
                if not line or is_suspicious_instruction(line):
                    continue
                for sentence in re.split(r"(?<=[.!?])\s+", line):
                    sent = sentence.strip()
                    if len(sent) < 12 or is_suspicious_instruction(sent):
                        continue
                    s_tokens = set(re.findall(r"[a-z0-9]+", sent.lower()))
                    overlap = len(q_tokens & s_tokens)
                    if overlap > 0:
                        scored_sentences.append((overlap, sent, chunk_id))

        if not scored_sentences:
            return "INSUFFICIENT_EVIDENCE"

        scored_sentences.sort(key=lambda item: item[0], reverse=True)
        chosen: list[str] = []
        seen: set[str] = set()
        for _, sent, chunk_id in scored_sentences:
            norm = sent.lower()
            if norm in seen:
                continue
            seen.add(norm)
            chosen.append(f"{sent} [cite:{chunk_id}]")
            if len(chosen) >= 3:
                break

        return "Based on the approved company policies: " + " ".join(chosen)


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    cfg = settings if settings is not None else get_settings()
    if cfg.llm_provider == "openai":
        if not cfg.llm_api_key:
            raise LLMError("LLM_API_KEY must be set when LLM_PROVIDER=openai")
        return OpenAICompatibleLLMProvider(
            api_key=cfg.llm_api_key,
            model_name=cfg.llm_model,
            base_url=cfg.llm_base_url,
        )
    return DeterministicLLMProvider()
