from fastapi import APIRouter, Depends

from app.core.config import Config
from app.core.dependencies import get_app_config, get_ollama, get_vector_store
from app.services.ollama_service import OllamaService
from app.services.vector_store import VectorStore

router = APIRouter(prefix="/knowledge-base", tags=["knowledge-base"])


@router.get("/status")
async def knowledge_base_status(
    config: Config = Depends(get_app_config),
    ollama: OllamaService = Depends(get_ollama),
    store: VectorStore | None = Depends(get_vector_store),
):
    """Is the knowledge base usable? Reports the vector database and the embedding model. Never fails."""
    embedding = await ollama.status(config.ollama_embedding_model)

    if store is None:
        return {
            "enabled": False,
            "embedding_model": config.ollama_embedding_model,
            "embedding_model_available": embedding["model_available"],
            "ollama_connected": embedding["ollama_connected"],
            "indexed_chunks": 0,
            "compatible": True,
            "message": "The vector database (ChromaDB) could not be started. Check the backend log.",
        }

    message = ""
    if not store.compatible:
        message = (
            f'The knowledge base was built with "{store.stored_model}" but "{store.embedding_model}" is '
            "configured. Restore the old model in .env or delete and re-upload your documents."
        )
    elif not embedding["ollama_connected"]:
        message = embedding["message"]
    elif not embedding["model_available"]:
        message = f'Embedding model "{config.ollama_embedding_model}" is not installed. Run: ollama pull {config.ollama_embedding_model}'

    return {
        "enabled": True,
        "embedding_model": config.ollama_embedding_model,
        "embedding_model_available": embedding["model_available"],
        "ollama_connected": embedding["ollama_connected"],
        "indexed_chunks": await store.count(),
        "compatible": store.compatible,
        "message": message,
    }
