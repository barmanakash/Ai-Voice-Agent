"""Validation and temporary storage for recorded or uploaded audio."""

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.errors import BadRequestError, FileTooLargeError, UnsupportedFileTypeError

READ_CHUNK = 1024 * 1024

ALLOWED_AUDIO_EXTENSIONS = {".webm", ".ogg", ".oga", ".opus", ".mp4", ".m4a", ".mp3", ".wav", ".flac", ".aac"}

# Browsers send a MIME type even when the file name has no extension.
_MIME_TO_EXTENSION = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
}


def audio_extension(filename: str | None, content_type: str | None) -> str:
    """Extension from the file name, or from the MIME type if the name has none. May return an unsupported one."""
    suffix = Path((filename or "").replace("\\", "/").split("/")[-1]).suffix.lower()
    if suffix:
        return suffix
    mime = (content_type or "").split(";")[0].strip().lower()
    return _MIME_TO_EXTENSION.get(mime, "")


def looks_like_audio(ext: str, head: bytes) -> bool:
    """Check the first bytes against the format's magic number, so arbitrary files are not passed to the decoder."""
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")  # EBML header (WebM/Matroska)
    if ext in (".ogg", ".oga", ".opus"):
        return head.startswith(b"OggS")
    if ext in (".mp4", ".m4a"):
        return head[4:8] == b"ftyp"
    if ext == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".flac":
        return head.startswith(b"fLaC")
    if ext == ".mp3":
        return head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    if ext == ".aac":
        return len(head) > 1 and head[0] == 0xFF and head[1] & 0xF0 == 0xF0  # ADTS frame header
    return False


@dataclass
class SavedAudio:
    path: Path
    size: int


async def save_audio_upload(upload: UploadFile, audio_dir: Path, max_bytes: int) -> SavedAudio:
    """
    Stream an uploaded recording to a temporary file with a server-generated name.
    The caller must delete the file when done. On any failure the partial file is removed here.
    """
    ext = audio_extension(upload.filename, upload.content_type)
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise UnsupportedFileTypeError(
            f'Unsupported audio format "{ext or "unknown"}". Supported: '
            + ", ".join(sorted(e.lstrip(".") for e in ALLOWED_AUDIO_EXTENSIONS))
            + "."
        )

    audio_dir.mkdir(parents=True, exist_ok=True)
    path = audio_dir.resolve() / f"{uuid.uuid4().hex}{ext}"
    size = 0
    first = True
    try:
        with open(path, "wb") as f:
            while True:
                chunk = await upload.read(READ_CHUNK)
                if not chunk:
                    break
                if first:
                    if not looks_like_audio(ext, chunk[:64]):
                        raise BadRequestError("This file does not look like valid audio.")
                    first = False
                size += len(chunk)
                if size > max_bytes:
                    raise FileTooLargeError(f"The audio is larger than the {max_bytes // (1024 * 1024)} MB limit.")
                await asyncio.to_thread(f.write, chunk)
        if size == 0:
            raise BadRequestError("The audio file is empty.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return SavedAudio(path=path, size=size)
