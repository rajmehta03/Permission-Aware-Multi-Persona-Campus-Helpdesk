"""
Embedding functions for the document store.

One function object embeds BOTH the indexed chunks and the user's query, so the two
always live in the same vector space. The model is chosen with environment variables:

    EMBEDDING_PROVIDER=ollama            (default) -> OLLAMA_EMBEDDING_MODEL via Ollama /api/embed
    EMBEDDING_PROVIDER=chroma_default    -> Chroma's bundled all-MiniLM-L6-v2 (ONNX, 384-d)

The vector dimension is MEASURED (by embedding a probe string), never assumed. The
collection name encodes provider, model, dimension and collection version, so vectors
from two different models can never be mixed in one collection.
"""
import re
from functools import lru_cache
from typing import List, Optional

import httpx

from backend.core.config import settings
from backend.core.logging import logger


class EmbeddingUnavailable(RuntimeError):
    """The configured embedding model could not be reached. Retrieval fails closed (no results)."""


class BaseEmbedder:
    provider: str = "base"
    model: str = "unknown"

    def embed(self, texts: List[str]) -> List[List[float]]:  # pragma: no cover - interface
        raise NotImplementedError

    def embed_query(self, text: str) -> List[float]:
        return self.embed([text])[0]

    @property
    def dimension(self) -> int:
        return len(self.embed(["dimension probe"])[0])

    @property
    def identity(self) -> str:
        """Short, filesystem/collection-safe identity: provider + model."""
        return re.sub(r"[^a-z0-9]+", "-", f"{self.provider}-{self.model}".lower()).strip("-")


class OllamaEmbedder(BaseEmbedder):
    provider = "ollama"

    def __init__(self, model: str, base_url: str, timeout: float = 60.0):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._dim: Optional[int] = None

    def embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(f"{self.base_url}/api/embed", json={"model": self.model, "input": list(texts),
                                                                "keep_alive": settings.OLLAMA_KEEP_ALIVE})
            res.raise_for_status()
            vectors = res.json().get("embeddings") or []
        except Exception as e:  # network, HTTP, JSON
            raise EmbeddingUnavailable(f"Ollama embedding model '{self.model}' unavailable: {type(e).__name__}") from e
        if len(vectors) != len(texts):
            raise EmbeddingUnavailable(f"Ollama returned {len(vectors)} vectors for {len(texts)} inputs")
        return vectors

    @property
    def dimension(self) -> int:
        if self._dim is None:
            self._dim = len(self.embed(["dimension probe"])[0])
        return self._dim


class ChromaDefaultEmbedder(BaseEmbedder):
    """Chroma's bundled all-MiniLM-L6-v2 (ONNX). Kept as the documented fallback option."""
    provider = "chroma"
    model = "all-MiniLM-L6-v2"

    def __init__(self):
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
        self._fn = DefaultEmbeddingFunction()
        self._dim: Optional[int] = None

    def embed(self, texts: List[str]) -> List[List[float]]:
        return [list(map(float, v)) for v in self._fn(list(texts))]

    @property
    def dimension(self) -> int:
        if self._dim is None:
            self._dim = len(self.embed(["dimension probe"])[0])
        return self._dim


@lru_cache(maxsize=1)
def get_embedder() -> BaseEmbedder:
    provider = (settings.EMBEDDING_PROVIDER or "ollama").strip().lower()
    if provider == "ollama":
        return OllamaEmbedder(settings.OLLAMA_EMBEDDING_MODEL, settings.OLLAMA_BASE_URL,
                              timeout=float(settings.OLLAMA_REQUEST_TIMEOUT))
    if provider in ("chroma_default", "minilm", "chroma"):
        return ChromaDefaultEmbedder()
    raise ValueError(f"Unknown EMBEDDING_PROVIDER '{settings.EMBEDDING_PROVIDER}'")


@lru_cache(maxsize=512)
def cached_query_embedding(identity: str, text: str) -> tuple:
    """Query embeddings are cached per (embedder identity, text). Identity is part of the key
    so a model switch can never return a vector from the previous model."""
    emb = get_embedder()
    if emb.identity != identity:
        raise EmbeddingUnavailable("Embedder changed during the process; restart required")
    return tuple(emb.embed_query(text))
