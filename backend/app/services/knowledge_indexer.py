"""Turns document chunks into vectors and stores them in ChromaDB."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.services.embedding import prepare_text
from app.services.ollama_service import OllamaService
from app.services.text_processing import Chunk
from app.services.vector_store import VectorStore

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[float], Awaitable[None]]


class KnowledgeIndexer:
    def __init__(self, ollama: OllamaService, store: VectorStore, embedding_model: str, batch_size: int = 16):
        self.ollama = ollama
        self.store = store
        self.embedding_model = embedding_model
        self.batch_size = max(1, batch_size)

    async def index(
        self, document: dict[str, Any], chunks: list[Chunk], on_progress: ProgressCallback | None = None
    ) -> None:
        """Embed chunks in batches and store them. `on_progress` receives a fraction between 0 and 1."""
        total = len(chunks)
        for start in range(0, total, self.batch_size):
            batch = chunks[start : start + self.batch_size]
            vectors = await self.ollama.embed(
                [prepare_text(self.embedding_model, c.text, "document") for c in batch], self.embedding_model
            )
            await self.store.add_chunks(batch, vectors)
            if on_progress:
                await on_progress(min(1.0, (start + len(batch)) / total))
        logger.info("Indexed %d chunks for %s", total, document.get("filename"))

    async def remove(self, document_id: str) -> None:
        await self.store.delete_document(document_id)
