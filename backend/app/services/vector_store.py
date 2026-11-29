"""ChromaDB wrapper. ChromaDB is synchronous, so every call runs in a worker thread."""

import asyncio
import logging
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings

from app.core.errors import AppError
from app.services.text_processing import Chunk

logger = logging.getLogger(__name__)

COLLECTION_NAME = "knowledge_base"


class VectorStore:
    def __init__(self, path: Path, embedding_model: str):
        path.mkdir(parents=True, exist_ok=True)
        # Telemetry is off: the app is local-first and sends nothing anywhere.
        self._client = chromadb.PersistentClient(
            path=str(path), settings=ChromaSettings(anonymized_telemetry=False)
        )
        self.embedding_model = embedding_model

        try:
            self._collection = self._client.get_collection(COLLECTION_NAME)
        except Exception:
            self._collection = self._client.create_collection(
                COLLECTION_NAME,
                # cosine distance: score = 1 - distance
                metadata={"hnsw:space": "cosine", "embedding_model": embedding_model},
            )

        # Vectors from different embedding models are not comparable (even dimensions may differ).
        self.stored_model: str | None = (self._collection.metadata or {}).get("embedding_model")
        self.compatible = self.stored_model in (None, embedding_model)
        if not self.compatible:
            logger.warning(
                "Knowledge base was built with embedding model %s but %s is configured",
                self.stored_model,
                embedding_model,
            )

    def _check(self) -> None:
        if not self.compatible:
            raise AppError(
                f'The knowledge base was built with the embedding model "{self.stored_model}", but '
                f'"{self.embedding_model}" is configured. Set OLLAMA_EMBEDDING_MODEL back to '
                f'"{self.stored_model}", or delete your documents and upload them again.',
                status_code=409,
            )

    async def add_chunks(self, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        self._check()
        if not chunks:
            return
        await asyncio.to_thread(
            self._collection.upsert,  # upsert: re-processing a document never creates duplicates
            ids=[c.chunk_id for c in chunks],
            embeddings=embeddings,
            documents=[c.text for c in chunks],
            metadatas=[c.metadata() for c in chunks],
        )

    async def search(self, embedding: list[float], top_k: int) -> list[dict[str, Any]]:
        """Nearest chunks, best first. `score` is cosine similarity clamped to 0..1."""
        self._check()

        def run() -> list[dict[str, Any]]:
            total = self._collection.count()
            if total == 0:
                return []
            res = self._collection.query(
                query_embeddings=[embedding],
                n_results=min(top_k, total),
                include=["documents", "metadatas", "distances"],
            )
            rows = []
            for chunk_id, text, meta, dist in zip(
                res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]
            ):
                rows.append(
                    {
                        "chunk_id": chunk_id,
                        "text": text,
                        "metadata": meta or {},
                        "score": max(0.0, min(1.0, 1.0 - float(dist))),
                    }
                )
            return rows

        return await asyncio.to_thread(run)

    async def delete_document(self, document_id: str) -> None:
        await asyncio.to_thread(self._collection.delete, where={"document_id": document_id})

    async def count(self) -> int:
        return await asyncio.to_thread(self._collection.count)
