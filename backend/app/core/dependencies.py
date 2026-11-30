from fastapi import Request

from app.core.config import Config, get_config
from app.database.mongo import MongoManager
from app.services.chat_service import ChatService
from app.services.conversation_service import ConversationService
from app.services.document_pipeline import DocumentPipeline
from app.services.document_service import DocumentService
from app.services.file_storage import FileStorage
from app.services.ollama_service import OllamaService
from app.services.settings_service import SettingsService
from app.services.speech_to_text import SpeechToTextService
from app.services.vector_store import VectorStore


def get_ollama(request: Request) -> OllamaService:
    return request.app.state.ollama


def get_settings_service(request: Request) -> SettingsService:
    return request.app.state.settings_service


def get_mongo(request: Request) -> MongoManager:
    return request.app.state.mongo


def get_conversations(request: Request) -> ConversationService:
    return request.app.state.conversations


def get_chat_service(request: Request) -> ChatService:
    return request.app.state.chat_service


def get_documents(request: Request) -> DocumentService:
    return request.app.state.documents


def get_file_storage(request: Request) -> FileStorage:
    return request.app.state.file_storage


def get_pipeline(request: Request) -> DocumentPipeline:
    return request.app.state.pipeline


def get_vector_store(request: Request) -> VectorStore | None:
    return request.app.state.vector_store


def get_stt(request: Request) -> SpeechToTextService | None:
    # None when speech-to-text is not set up (the rest of the API keeps working)
    return getattr(request.app.state, "stt", None)


def get_app_config() -> Config:
    return get_config()
