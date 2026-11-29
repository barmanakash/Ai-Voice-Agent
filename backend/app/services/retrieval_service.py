"""Semantic search over the knowledge base."""

from dataclasses import dataclass
from typing import Any

from app.schemas.settings import RagSettings
from app.services.embedding import prepare_text
from app.services.ollama_service import OllamaService
from app.services.vector_store import VectorStore

SNIPPET_CHARS = 300
CHARS_PER_TOKEN_BUDGET = 2  # use at most ~half of the context window (at ~4 chars/token) for passages


@dataclass
class RetrievalResult:
    sources: list[dict[str, Any]]  # relevant passages, best first (each includes the full "text")
    searched: bool  # True when the knowledge base had content and was searched


class RetrievalService:
    def __init__(self, ollama: OllamaService, store: VectorStore, embedding_model: str):
        self.ollama = ollama
        self.store = store
        self.embedding_model = embedding_model

    async def retrieve(self, query: str, rag: RagSettings, context_window: int) -> RetrievalResult:
        # Nothing indexed yet: skip the embedding call entirely.
        if await self.store.count() == 0:
            return RetrievalResult(sources=[], searched=False)

        vectors = await self.ollama.embed(
            [prepare_text(self.embedding_model, query, "query")], self.embedding_model
        )
        hits = await self.store.search(vectors[0], rag.top_k)

        budget = context_window * CHARS_PER_TOKEN_BUDGET
        used = 0
        sources: list[dict[str, Any]] = []
        for hit in hits:
            if hit["score"] < rag.min_score:
                continue
            text = hit["text"]
            if sources and used + len(text) > budget:
                break  # keep the prompt inside the context window; the best hit is always kept
            used += len(text)
            meta = hit["metadata"]
            page = meta.get("page")
            sources.append(
                {
                    "document_id": meta.get("document_id"),
                    "document_name": meta.get("document_name", "Unknown document"),
                    "chunk_id": hit["chunk_id"],
                    "page": page if isinstance(page, int) and page >= 0 else None,
                    "score": round(hit["score"], 4),
                    "snippet": text[:SNIPPET_CHARS],
                    "text": text,
                }
            )
        return RetrievalResult(sources=sources, searched=True)
