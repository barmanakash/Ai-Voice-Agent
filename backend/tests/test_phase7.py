"""Phase 7 tests: audio validation, transcription, model loading and status.

A fake Whisper model is injected, so no model is downloaded and no real audio is needed.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Config
from app.core.dependencies import get_app_config, get_ollama, get_settings_service, get_stt
from app.main import app
from app.schemas.settings import RuntimeSettings
from app.services.audio_storage import audio_extension, looks_like_audio
from app.services.settings_service import SettingsService
from app.services.speech_to_text import SpeechToTextService
from tests.fakes import FakeOllama

WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64
OGG = b"OggS" + b"\x00" * 64
M4A = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 64
WAV = b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 64
MP3 = b"ID3" + b"\x00" * 64
FLAC = b"fLaC" + b"\x00" * 64


class AudioDecodeError(Exception):
    """Stands in for av.error.FFmpegError."""


class FakeWhisper:
    def __init__(self, name, behaviour):
        self.name = name
        self.b = behaviour

    def transcribe(self, path, **kwargs):
        assert Path(path).exists(), "the temp audio file must exist while transcribing"
        self.b.calls.append(kwargs)
        if self.b.raise_exc:
            raise self.b.raise_exc
        segments = (SimpleNamespace(text=t) for t in self.b.texts)
        return segments, SimpleNamespace(language=self.b.language, duration=self.b.duration)


@pytest.fixture
def env(tmp_path):
    b = SimpleNamespace(loads=[], fail=None, calls=[], raise_exc=None, texts=["Hello", " world "],
                        language="en", duration=2.5)

    def factory(name):
        b.loads.append(name)
        if b.fail:
            raise b.fail
        return FakeWhisper(name, b)

    stt = SpeechToTextService(tmp_path / "models", model_factory=factory,
                              decode_errors=(AudioDecodeError,), max_duration_seconds=300)
    settings = SettingsService(
        tmp_path / "settings.json",
        RuntimeSettings(model="m", stt_model="base", stt_language="auto"),
    )
    audio_dir = tmp_path / "audio"
    config = Config(max_audio_mb=1, audio_dir=audio_dir)

    app.dependency_overrides[get_stt] = lambda: stt
    app.dependency_overrides[get_settings_service] = lambda: settings
    app.dependency_overrides[get_app_config] = lambda: config
    app.dependency_overrides[get_ollama] = lambda: FakeOllama()
    yield SimpleNamespace(client=TestClient(app), stt=stt, settings=settings, b=b, audio_dir=audio_dir)
    app.dependency_overrides.clear()


def post_audio(client, name="recording.webm", content=WEBM, mime="audio/webm"):
    return client.post("/api/voice/transcribe", files={"audio": (name, content, mime)})


def leftovers(audio_dir):
    return list(audio_dir.iterdir()) if audio_dir.exists() else []


# ------------------------------------------------------------------- units
@pytest.mark.parametrize(
    "ext,head,expected",
    [
        (".webm", WEBM, True), (".ogg", OGG, True), (".opus", OGG, True), (".m4a", M4A, True),
        (".mp4", M4A, True), (".wav", WAV, True), (".mp3", MP3, True), (".mp3", b"\xff\xfb\x90\x00", True),
        (".flac", FLAC, True), (".aac", b"\xff\xf1\x50\x80", True),
        (".webm", b"not audio", False), (".wav", b"RIFF\x00\x00\x00\x00AVI ", False), (".txt", WEBM, False),
    ],
)
def test_signature_check(ext, head, expected):
    assert looks_like_audio(ext, head) is expected


def test_extension_falls_back_to_mime_type():
    assert audio_extension("recording.WEBM", None) == ".webm"
    assert audio_extension("blob", "audio/webm;codecs=opus") == ".webm"
    assert audio_extension("blob", "audio/mp4") == ".m4a"
    assert audio_extension("../../evil", "text/plain") == ""


# ----------------------------------------------------------- transcription
def test_transcribe_happy_path(env):
    r = post_audio(env.client)
    assert r.status_code == 200
    body = r.json()
    assert body == {"text": "Hello world", "language": "en", "duration": 2.5, "model": "base"}
    assert env.b.loads == ["base"]
    call = env.b.calls[0]
    assert call["language"] is None and call["vad_filter"] is True  # "auto" language means detect


def test_configured_language_is_passed_to_whisper(env):
    current = env.settings.get()
    asyncio.run(env.settings.update(current.model_copy(update={"stt_language": "HI"})))
    assert post_audio(env.client).status_code == 200
    assert env.b.calls[0]["language"] == "hi"


@pytest.mark.parametrize(
    "name,content,mime",
    [("a.webm", WEBM, "audio/webm"), ("a.ogg", OGG, "audio/ogg"), ("a.m4a", M4A, "audio/mp4"),
     ("a.wav", WAV, "audio/wav"), ("a.mp3", MP3, "audio/mpeg"), ("a.flac", FLAC, "audio/flac")],
)
def test_common_audio_formats_are_accepted(env, name, content, mime):
    assert post_audio(env.client, name, content, mime).status_code == 200


def test_file_without_extension_uses_mime_type(env):
    assert post_audio(env.client, "blob", WEBM, "audio/webm").status_code == 200


def test_temp_file_is_deleted_after_success_and_after_failure(env):
    post_audio(env.client)
    assert leftovers(env.audio_dir) == []

    env.b.raise_exc = AudioDecodeError("bad data")
    assert post_audio(env.client).status_code == 400
    assert leftovers(env.audio_dir) == []


def test_silence_returns_empty_text(env):
    env.b.texts = []
    r = post_audio(env.client)
    assert r.status_code == 200 and r.json()["text"] == ""


# -------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "name,content,mime,status",
    [
        ("notes.txt", b"hello", "text/plain", 415),
        ("clip.webm", b"this is definitely not audio", "audio/webm", 400),
        ("clip.webm", b"", "audio/webm", 400),
        ("big.webm", WEBM + b"a" * (1024 * 1024), "audio/webm", 413),
        ("blob", b"hello", "application/octet-stream", 415),
    ],
)
def test_invalid_uploads_are_rejected_and_cleaned_up(env, name, content, mime, status):
    r = post_audio(env.client, name, content, mime)
    assert r.status_code == status
    assert "detail" in r.json()
    assert leftovers(env.audio_dir) == []
    assert env.b.loads == []  # the model is never touched for bad input


def test_missing_audio_field_is_422(env):
    assert env.client.post("/api/voice/transcribe").status_code == 422


def test_too_long_audio_is_rejected(env):
    env.b.duration = 1000
    r = post_audio(env.client)
    assert r.status_code == 400 and "longer than" in r.json()["detail"]


def test_undecodable_audio_gets_friendly_message(env):
    env.b.raise_exc = AudioDecodeError("Invalid data found when processing input")
    r = post_audio(env.client)
    assert r.status_code == 400 and "could not be decoded" in r.json()["detail"]


def test_unsupported_language_setting_gets_friendly_message(env):
    env.b.raise_exc = ValueError("'xx' is not a valid language code")
    r = post_audio(env.client)
    assert r.status_code == 400 and "language" in r.json()["detail"]


# ------------------------------------------------------------ model loading
def test_model_is_loaded_once_and_reloaded_when_setting_changes(env):
    post_audio(env.client)
    post_audio(env.client)
    assert env.b.loads == ["base"]

    asyncio.run(env.settings.update(env.settings.get().model_copy(update={"stt_model": "small"})))
    r = post_audio(env.client)
    assert r.status_code == 200 and r.json()["model"] == "small"
    assert env.b.loads == ["base", "small"]


def test_request_while_model_is_loading_gets_503_with_hint(env):
    env.stt.set_pending("base")
    r = post_audio(env.client)
    assert r.status_code == 503
    assert "still being prepared" in r.json()["detail"] and "145 MB" in r.json()["detail"]
    assert env.b.loads == []
    assert leftovers(env.audio_dir) == []


def test_load_failure_is_reported_and_recovers_on_retry(env):
    env.b.fail = OSError("no internet")
    r = post_audio(env.client)
    assert r.status_code == 503
    assert "internet connection is needed once" in r.json()["detail"]

    status = env.client.get("/api/voice/status").json()["stt"]
    assert status["state"] == "error" and "base" in status["message"]

    env.b.fail = None  # network is back
    assert post_audio(env.client).status_code == 200
    assert env.client.get("/api/voice/status").json()["stt"]["state"] == "ready"


def test_status_before_and_after_first_use(env):
    before = env.client.get("/api/voice/status").json()["stt"]
    assert before["state"] == "idle" and before["model"] == "base"
    assert before["device"] == "cpu" and before["compute_type"] == "int8"

    post_audio(env.client)
    assert env.client.get("/api/voice/status").json()["stt"]["state"] == "ready"


def test_saving_a_new_whisper_model_preloads_it(env):
    current = env.client.get("/api/settings").json()
    current["stt_model"] = "small"
    assert env.client.put("/api/settings", json=current).status_code == 200

    assert env.b.loads == ["small"]  # loaded by the background task
    assert env.client.get("/api/voice/status").json()["stt"] == {
        "model": "small", "state": "ready", "message": "", "device": "cpu", "compute_type": "int8",
    }


def test_saving_other_settings_does_not_reload_whisper(env):
    current = env.client.get("/api/settings").json()
    current["history_limit"] = 5
    env.client.put("/api/settings", json=current)
    assert env.b.loads == []


def test_endpoints_return_503_when_stt_is_unavailable(env):
    app.dependency_overrides[get_stt] = lambda: None
    assert post_audio(env.client).status_code == 503
    assert env.client.get("/api/voice/status").status_code == 503
