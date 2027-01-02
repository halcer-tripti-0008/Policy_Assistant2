import hashlib
import math
import re
from collections import Counter
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings
from app.models.document import DEFAULT_EMBEDDING_DIMENSION

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
        "for", "from", "get", "have", "how", "i", "if", "in", "is", "it", "many",
        "may", "me", "my", "of", "on", "or", "our", "should", "the", "this", "to",
        "up", "was", "we", "what", "when", "where", "which", "who", "will", "with",
        "you", "your", "about", "tell", "please", "much", "there", "their", "them",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingError(Exception):
    """Raised when embedding generation or validation fails."""


class EmbeddingDimensionError(EmbeddingError):
    """Raised when an embedding vector does not match the required pgvector dimension."""


def validate_embedding_vector(
    vector: list[float],
    expected_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
) -> list[float]:
    """Strictly validate embedding length and numeric integrity (never pad or truncate)."""
    if not isinstance(vector, list):
        raise EmbeddingDimensionError("Embedding vector must be a list of floats")

    if len(vector) != expected_dimension:
        raise EmbeddingDimensionError(
            f"Embedding dimension mismatch: expected {expected_dimension}, got {len(vector)}"
        )

    validated: list[float] = []
    for item in vector:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise EmbeddingDimensionError("Embedding vector must contain only numeric values")
        value = float(item)
        if not math.isfinite(value):
            raise EmbeddingDimensionError("Embedding vector must not contain NaN or infinite values")
        validated.append(value)

    return validated


class EmbeddingProvider(Protocol):
    dimension: int
    model_name: str

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _extract_weighted_features(text: str) -> Counter[str]:
    """Extract normalized tokens, stems, and bigrams for offline deterministic embeddings."""
    tokens = [tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS]
    features: Counter[str] = Counter()

    for tok in tokens:
        features[f"tok:{tok}"] += 1.0
        if len(tok) >= 5:
            features[f"stem:{tok[:5]}"] += 0.5

    for idx in range(len(tokens) - 1):
        features[f"bg:{tokens[idx]}_{tokens[idx + 1]}"] += 0.7

    return features


class DeterministicEmbeddingProvider:
    """Offline 1536-dim feature-hashing embedding provider for local dev and automated tests.

    NOTE: Intended for offline demos/tests without paid API keys. For semantic production search,
    configure EMBEDDING_PROVIDER=openai with a real 1536-dimensional embedding model.
    """

    def __init__(
        self,
        dimension: int = DEFAULT_EMBEDDING_DIMENSION,
        model_name: str = "deterministic-hash-1536",
    ) -> None:
        self.dimension = dimension
        self.model_name = model_name

    def _embed_one(self, text: str) -> list[float]:
        features = _extract_weighted_features(text)
        vec = [0.0] * self.dimension
        if not features:
            return vec

        for feature, weight in features.items():
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            vec = [v / norm for v in vec]

        return validate_embedding_vector(vec, self.dimension)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class OpenAICompatibleEmbeddingProvider:
    """Calls any OpenAI-compatible /embeddings endpoint using httpx."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "text-embedding-3-small",
        base_url: str = "https://api.openai.com/v1",
        dimension: int = DEFAULT_EMBEDDING_DIMENSION,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.dimension = dimension
        self.timeout_seconds = timeout_seconds

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        url = f"{self.base_url}/embeddings"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": self.model_name, "input": texts}

        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=self.timeout_seconds)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingError("Embedding provider request failed") from exc

        body = response.json()
        items = sorted(body.get("data", []), key=lambda row: row.get("index", 0))
        if len(items) != len(texts):
            raise EmbeddingError("Embedding provider returned an unexpected number of vectors")

        return [
            validate_embedding_vector(item.get("embedding", []), self.dimension)
            for item in items
        ]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]


def get_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    """Build the configured embedding provider while enforcing schema dimension alignment."""
    cfg = settings if settings is not None else get_settings()
    if cfg.embedding_dimension != DEFAULT_EMBEDDING_DIMENSION:
        raise EmbeddingDimensionError(
            f"EMBEDDING_DIMENSION ({cfg.embedding_dimension}) does not match database column "
            f"dimension ({DEFAULT_EMBEDDING_DIMENSION}). Run an Alembic migration before changing it."
        )

    if cfg.embedding_provider == "openai":
        if not cfg.embedding_api_key:
            raise EmbeddingError("EMBEDDING_API_KEY must be set when EMBEDDING_PROVIDER=openai")
        return OpenAICompatibleEmbeddingProvider(
            api_key=cfg.embedding_api_key,
            model_name=cfg.embedding_model,
            base_url=cfg.embedding_base_url,
            dimension=cfg.embedding_dimension,
        )

    return DeterministicEmbeddingProvider(dimension=cfg.embedding_dimension)
