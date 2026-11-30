from fastapi import APIRouter, Depends, File, UploadFile

from app.core.config import Config
from app.core.dependencies import get_app_config, get_settings_service, get_stt
from app.core.errors import AppError
from app.schemas.voice import TranscriptionResponse, VoiceStatus
from app.services.audio_storage import save_audio_upload
from app.services.settings_service import SettingsService
from app.services.speech_to_text import SpeechToTextService

router = APIRouter(prefix="/voice", tags=["voice"])


def _require_stt(stt: SpeechToTextService | None) -> SpeechToTextService:
    if stt is None:
        raise AppError("Speech-to-text is not available on this server.", status_code=503)
    return stt


@router.post("/transcribe", response_model=TranscriptionResponse)
async def transcribe(
    audio: UploadFile = File(...),
    config: Config = Depends(get_app_config),
    settings_service: SettingsService = Depends(get_settings_service),
    stt: SpeechToTextService | None = Depends(get_stt),
):
    """
    Transcribe a recording with local Whisper.

    Accepts webm, ogg, opus, mp4/m4a, mp3, wav, flac and aac. The model and language come from Settings.
    The temporary audio file is always deleted afterwards.
    """
    service = _require_stt(stt)
    settings = settings_service.get()
    language = None if settings.stt_language.lower() == "auto" else settings.stt_language.lower()

    saved = await save_audio_upload(audio, config.audio_dir, config.max_audio_bytes)
    try:
        result = await service.transcribe(saved.path, settings.stt_model, language)
    finally:
        saved.path.unlink(missing_ok=True)
    return TranscriptionResponse(**result, model=settings.stt_model)


@router.get("/status", response_model=VoiceStatus)
async def voice_status(
    settings_service: SettingsService = Depends(get_settings_service),
    stt: SpeechToTextService | None = Depends(get_stt),
):
    """Whether the speech model is ready, still downloading, or failed to load."""
    service = _require_stt(stt)
    return {"stt": service.status(settings_service.get().stt_model)}
