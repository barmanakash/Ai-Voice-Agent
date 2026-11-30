from typing import Literal

from pydantic import BaseModel


class TranscriptionResponse(BaseModel):
    text: str
    language: str | None = None  # detected (or configured) language code
    duration: float  # seconds of audio
    model: str  # Whisper model that produced the text


class SttStatus(BaseModel):
    model: str
    state: Literal["idle", "loading", "ready", "error"]
    message: str = ""
    device: str
    compute_type: str


class VoiceStatus(BaseModel):
    stt: SttStatus
