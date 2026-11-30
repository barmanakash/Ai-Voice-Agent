from fastapi import APIRouter, BackgroundTasks, Depends

from app.core.dependencies import get_ollama, get_settings_service, get_stt
from app.core.errors import OllamaUnavailableError
from app.schemas.settings import RuntimeSettings
from app.services.ollama_service import OllamaService
from app.services.settings_service import SettingsService
from app.services.speech_to_text import SpeechToTextService

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=RuntimeSettings)
async def get_settings(settings: SettingsService = Depends(get_settings_service)):
    return settings.get()


@router.put("", response_model=RuntimeSettings)
async def update_settings(
    body: RuntimeSettings,
    background: BackgroundTasks,
    settings: SettingsService = Depends(get_settings_service),
    ollama: OllamaService = Depends(get_ollama),
    stt: SpeechToTextService | None = Depends(get_stt),
):
    """
    Save settings.

    A changed chat model must be installed in Ollama (checked when Ollama is reachable).
    A changed Whisper model starts loading in the background, so the next recording is not delayed.
    """
    previous = settings.get()
    if body.model != previous.model:
        try:
            await ollama.ensure_model(body.model)  # raises 424 if the model is missing
        except OllamaUnavailableError:
            pass  # Ollama is offline: we can't verify, so accept and let chat report the problem

    saved = await settings.update(body)

    if stt is not None and body.stt_model != previous.stt_model:
        stt.set_pending(body.stt_model)
        background.add_task(stt.preload, body.stt_model)
    return saved
