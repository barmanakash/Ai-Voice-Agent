"""Document processing pipeline: extract -> clean -> chunk -> embed + store in ChromaDB."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from app.core.errors import AppError, BadRequestError, ConflictError, NotFoundError
from app.schemas.settings import RagSettings
from app.services.file_storage import FileStorage
from app.services.settings_service import SettingsService
from app.services.text_extraction import ExtractedDocument, Page, extract_text
from app.services.text_processing import Chunk, chunk_document, clean_text
from app.utils.clock import utcnow

logger = logging.getLogger(__name__)

PREVIEW_CHARS = 300
INDEX_PROGRESS_START = 70  # extraction + chunking take progress to 70%; embedding fills the rest up to 98%
INDEX_PROGRESS_SPAN = 28


class Indexer(Protocol):
    async def index(
        self,
        document: dict[str, Any],
        chunks: list[Chunk],
        on_progress: Callable[[float], Awaitable[None]] | None = None,
    ) -> None: ...

    async def remove(self, document_id: str) -> None: ...


class _DocumentDeleted(Exception):
    """Raised inside processing when the document was deleted by the user while being processed."""


def build_chunks(
    extracted: ExtractedDocument, *, document: dict[str, Any], rag: RagSettings
) -> tuple[list[Chunk], int]:
    """Clean the extracted pages and split them into chunks. Returns (chunks, total character count)."""
    join_lines = document["file_type"] == "pdf"  # PDF lines wrap mid-sentence; other formats do not
    pages = [Page(p.number, clean_text(p.text, join_lines=join_lines)) for p in extracted.pages]
    chars = sum(len(p.text) for p in pages)
    chunks = chunk_document(
        pages,
        document_id=document["id"],
        document_name=document["filename"],
        uploaded_at=document["uploaded_at"].isoformat(),
        chunk_size=rag.chunk_size,
        chunk_overlap=rag.chunk_overlap,
    )
    return chunks, chars


class DocumentPipeline:
    def __init__(
        self,
        documents,
        storage: FileStorage,
        settings_service: SettingsService,
        indexer: Indexer | None = None,
        max_concurrent: int = 2,
    ):
        self.documents = documents
        self.storage = storage
        self.settings = settings_service
        self.indexer = indexer
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent))

    # ------------------------------------------------------------- processing
    async def process(self, document_id: str) -> None:
        """Run in the background. Never raises: failures are recorded on the document."""
        async with self._semaphore:
            try:
                await self._run(document_id)
            except Exception:
                logger.exception("Unexpected failure while processing document %s", document_id)

    async def _set(self, document_id: str, status: str, progress: int) -> bool:
        """Update progress. False means the document was deleted meanwhile, so processing should stop."""
        return await self.documents.update(document_id, processing_status=status, progress=progress)

    async def _cleanup_vectors(self, document_id: str) -> None:
        if not self.indexer:
            return
        try:
            await self.indexer.remove(document_id)
        except Exception:
            logger.exception("Could not remove vectors for document %s", document_id)

    async def _run(self, document_id: str) -> None:
        try:
            document = await self.documents.get(document_id)
        except NotFoundError:
            return

        try:
            if not await self._set(document_id, "processing", 5):
                return
            path = self.storage.path_for(document["stored_name"])
            extracted = await asyncio.to_thread(extract_text, path, document["file_type"])

            if not await self._set(document_id, "processing", 40):
                return
            chunks, chars = await asyncio.to_thread(
                build_chunks, extracted, document=document, rag=self.settings.get().rag
            )
            if not chunks:
                raise BadRequestError(
                    "No readable text was found in this document. Scanned or image-only files are not supported."
                )

            if not await self._set(document_id, "processing", INDEX_PROGRESS_START):
                return

            if self.indexer:
                await self.indexer.remove(document_id)  # clean slate, so re-indexing never leaves stale chunks

                async def report(fraction: float) -> None:
                    pct = INDEX_PROGRESS_START + int(INDEX_PROGRESS_SPAN * fraction)
                    if not await self._set(document_id, "processing", pct):
                        raise _DocumentDeleted()

                await self.indexer.index(document, chunks, report)

            still_exists = await self.documents.update(
                document_id,
                processing_status="completed",
                progress=100,
                chunk_count=len(chunks),
                page_count=extracted.page_count,
                char_count=chars,
                text_preview=chunks[0].text[:PREVIEW_CHARS],
                indexed=self.indexer is not None,
                error=None,
                processed_at=utcnow(),
            )
            if not still_exists:  # deleted at the very last moment
                await self._cleanup_vectors(document_id)
                return
            logger.info("Processed %s: %d chunks, %d characters", document["filename"], len(chunks), chars)

        except _DocumentDeleted:
            await self._cleanup_vectors(document_id)  # the user deleted it mid-processing; drop partial vectors
        except Exception as exc:
            await self._cleanup_vectors(document_id)  # don't leave partial vectors behind a failed document
            if isinstance(exc, AppError):
                message = exc.detail
            else:
                logger.exception("Processing failed for %s", document["filename"])
                message = "Could not process this file. It may be corrupted or in an unsupported format."
            await self.documents.update(
                document_id, processing_status="failed", progress=0, indexed=False, error=message
            )

    # ------------------------------------------------------------- reindexing
    async def prepare_reindex(self, document_id: str) -> dict[str, Any]:
        """Reset a document to 'pending' so process() can run it again from the stored file."""
        document = await self.documents.get(document_id)
        if document["processing_status"] in ("pending", "processing"):
            raise ConflictError("This document is already being processed.")
        if not self.storage.path_for(document["stored_name"]).exists():
            raise BadRequestError("The original file is missing. Delete this document and upload it again.")
        await self.documents.update(document_id, processing_status="pending", progress=0, error=None)
        return await self.documents.get(document_id)

    async def reindex_unindexed(self) -> None:
        """
        Run at startup: documents processed before embeddings existed (indexed is false) are processed again
        so they become searchable. Safe to call repeatedly.
        """
        if not self.indexer:
            return
        try:
            docs = await self.documents.list()
        except Exception:
            logger.warning("Could not check for documents that need indexing")
            return
        todo = [d for d in docs if d["processing_status"] == "completed" and not d.get("indexed")]
        if not todo:
            return
        logger.info("Indexing %d existing document(s) for the knowledge base", len(todo))
        for d in todo:
            await self.documents.update(d["id"], processing_status="pending", progress=0)
        for d in todo:
            await self.process(d["id"])

    # --------------------------------------------------------------- deletion
    async def remove(self, document_id: str) -> None:
        """Delete a document completely: vectors, the stored file, then the record."""
        document = await self.documents.get(document_id)
        if self.indexer:
            await self.indexer.remove(document_id)
        try:
            self.storage.delete(document["stored_name"])
        except OSError:
            logger.exception("Could not delete file for document %s", document_id)
            raise AppError("The file could not be deleted. Close any program using it and try again.") from None
        await self.documents.delete(document_id)
