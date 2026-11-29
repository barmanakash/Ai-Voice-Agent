"""Fake embedding support for tests: no Ollama needed, and similar texts get similar vectors."""

import re
import zlib

from app.core.errors import ModelNotAvailableError, OllamaUnavailableError
from tests.fakes import FakeOllama

DIMS = 512


def vectorize(text: str) -> list[float]:
    """Bag-of-words hashed into a fixed-size vector. Texts sharing words have a high cosine similarity."""
    vec = [0.0] * DIMS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vec[zlib.crc32(word.encode()) % DIMS] += 1.0
    vec[-1] += 0.01  # tiny constant so a text with no words is never an all-zero vector
    return vec


class FakeOllamaRag(FakeOllama):
    def __init__(self, *args, embed_missing=False, embed_fail_after=None, on_embed=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.embed_missing = embed_missing
        self.embed_fail_after = embed_fail_after  # raise after this many successful embed() calls
        self.on_embed = on_embed  # callback(call_number), runs at the start of each embed() call
        self.embed_calls = 0
        self.embedded_texts: list[str] = []

    async def embed(self, texts, model):
        self.embed_calls += 1
        if self.on_embed:
            self.on_embed(self.embed_calls)
        if self.embed_missing:
            raise ModelNotAvailableError(
                f'Model "{model}" is not installed in Ollama. Install it with: ollama pull {model}'
            )
        if self.embed_fail_after is not None and self.embed_calls > self.embed_fail_after:
            raise OllamaUnavailableError("Ollama went away")
        self.embedded_texts.extend(texts)
        return [vectorize(t) for t in texts]
