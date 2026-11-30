"""Local speech-to-text with faster-whisper. Blocking work runs in worker threads."""

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.errors import AppError, BadRequestError

logger = logging.getLogger(__name__)

# Approximate download sizes, shown in messages so the first-run wait is not a surprise
MODEL_SIZES_MB = {"tiny": 75, "base": 145, "small": 480, "medium": 1500, "large-v3": 3000}


def _default_decode_errors() -> tuple[type[BaseException], ...]:
    try:
        from av.error import FFmpegError  # PyAV, bundled with faster-whisper

        return (FFmpegError,)
    except Exception:
        return ()


class SpeechToTextService:
    def __init__(
        self,
        model_dir: Path,
        device: str = "cpu",
        compute_type: str = "int8",
        max_duration_seconds: int = 300,
        model_factory: Callable[[str], Any] | None = None,
        decode_errors: tuple[type[BaseException], ...] | None = None,
    ):
        self.model_dir = Path(model_dir)
        self.device = device
        self.compute_type = compute_type
        self.max_duration_seconds = max_duration_seconds
        self._factory = model_factory or self._load_whisper
        self.decode_errors = _default_decode_errors() if decode_errors is None else decode_errors

        self._model: Any = None
        self._loaded_name: str | None = None
        self._state = "idle"  # idle | loading | error  (ready is derived from _loaded_name)
        self._message = ""
        self._load_lock = asyncio.Lock()
        self._run_lock = asyncio.Semaphore(1)  # one transcription at a time; Whisper already uses all CPU cores

    # ------------------------------------------------------------------ loading
    def _load_whisper(self, model_name: str) -> Any:
        from faster_whisper import WhisperModel  # imported lazily: it is heavy and only needed here

        self.model_dir.mkdir(parents=True, exist_ok=True)
        return WhisperModel(
            model_name,
            device=self.device,
            compute_type=self.compute_type,
            download_root=str(self.model_dir),
        )

    def status(self, target_model: str) -> dict[str, Any]:
        if self._loaded_name == target_model and self._model is not None:
            state, message = "ready", ""
        elif self._state == "loading":
            state, message = "loading", ""
        elif self._state == "error":
            state, message = "error", self._message
        else:
            state, message = "idle", ""
        return {
            "model": target_model,
            "state": state,
            "message": message,
            "device": self.device,
            "compute_type": self.compute_type,
        }

    def set_pending(self, model_name: str) -> None:
        """Mark a load as starting right away, so status requests made before the background task runs are right."""
        if self._loaded_name != model_name:
            self._state = "loading"
            self._message = ""

    async def preload(self, model_name: str) -> None:
        """Load (and, on first use, download) the model. Never raises; problems are reported through status()."""
        async with self._load_lock:
            if self._loaded_name == model_name and self._model is not None:
                self._state = "idle"
                return
            self._state = "loading"
            self._message = ""
            try:
                logger.info("Loading Whisper model %s (first use downloads it)", model_name)
                self._model = await asyncio.to_thread(self._factory, model_name)
                self._loaded_name = model_name
                self._state = "idle"
                logger.info("Whisper model %s is ready", model_name)
            except Exception as exc:
                size = MODEL_SIZES_MB.get(model_name)
                size_text = f" (about {size} MB)" if size else ""
                self._state = "error"
                self._message = (
                    f'Could not load the Whisper "{model_name}" model. The first use downloads it{size_text}, '
                    "so an internet connection is needed once; after that it works offline. "
                    f"Details: {type(exc).__name__}: {str(exc)[:120]}"
                )
                logger.error("Whisper model %s failed to load: %s: %s", model_name, type(exc).__name__, exc)

    # ------------------------------------------------------------ transcription
    async def transcribe(self, path: Path, model_name: str, language: str | None) -> dict[str, Any]:
        if self._loaded_name != model_name or self._model is None:
            if self._state == "loading":
                size = MODEL_SIZES_MB.get(model_name)
                hint = f" The first run downloads about {size} MB." if size else ""
                raise AppError(
                    f'The speech model "{model_name}" is still being prepared.{hint} Please try again in a minute.',
                    status_code=503,
                )
            await self.preload(model_name)  # not loaded yet (for example preloading is turned off)
            if self._loaded_name != model_name:
                raise AppError(self._message or "The speech model could not be loaded.", status_code=503)

        async with self._run_lock:
            return await asyncio.to_thread(self._transcribe_sync, path, language)

    def _transcribe_sync(self, path: Path, language: str | None) -> dict[str, Any]:
        try:
            segments, info = self._model.transcribe(
                str(path),
                language=language,  # None lets Whisper detect the language
                beam_size=5,
                vad_filter=True,  # skip silence: prevents Whisper from inventing text for quiet recordings
                vad_parameters={"min_silence_duration_ms": 500},
            )
            if info.duration > self.max_duration_seconds:
                raise BadRequestError(
                    f"The audio is longer than the {self.max_duration_seconds} second limit. Please record less."
                )
            text = " ".join(s.text.strip() for s in segments if s.text.strip())
            return {"text": text, "language": info.language, "duration": round(float(info.duration), 2)}
        except AppError:
            raise
        except self.decode_errors:
            raise BadRequestError("The audio could not be decoded. Please try recording again.") from None
        except ValueError as exc:
            if "language" in str(exc).lower():
                raise BadRequestError(
                    "The speech language in Settings is not supported by Whisper. Use a code like en, hi or es, or auto."
                ) from None
            raise
        except RuntimeError as exc:
            lowered = str(exc).lower()
            if any(word in lowered for word in ("cublas", "cudnn", "cuda")):
                raise AppError(
                    "The GPU libraries needed by Whisper are missing. Set WHISPER_DEVICE=cpu in backend/.env.",
                    status_code=500,
                ) from None
            raise
