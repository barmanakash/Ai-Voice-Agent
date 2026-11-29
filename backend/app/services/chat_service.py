"""Orchestrates one persisted chat turn: prepare (validate, retrieve, save user message), then stream."""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import anyio

from app.core.errors import AppError, describe_exception
from app.schemas.chat import ChatStreamRequest
from app.schemas.settings import RuntimeSettings
from app.services.ollama_service import OllamaService, build_chat_messages
from app.services.rag_prompt import build_system_prompt, public_source
from app.services.retrieval_service import RetrievalResult, RetrievalService

logger = logging.getLogger(__name__)

TITLE_MAX_CHARS = 50


def make_title(text: str) -> str:
    """Conversation title from the first user message."""
    clean = " ".join(text.split())
    if len(clean) <= TITLE_MAX_CHARS:
        return clean or "New chat"
    return clean[:TITLE_MAX_CHARS].rstrip() + "…"


@dataclass
class TurnContext:
    conversation: dict[str, Any]
    user_message: dict[str, Any]
    history: list[dict[str, Any]]  # messages before the user message
    model: str
    num_ctx: int
    history_limit: int
    system_prompt: str
    sources: list[dict[str, Any]] = field(default_factory=list)  # retrieved passages (with full text)


class ChatService:
    def __init__(
        self,
        conversations,
        ollama: OllamaService,
        system_prompt: str,
        retrieval: RetrievalService | None = None,
    ):
        self.conversations = conversations
        self.ollama = ollama
        self.system_prompt = system_prompt
        self.retrieval = retrieval

    async def _retrieve(self, req: ChatStreamRequest, query: str, settings: RuntimeSettings) -> RetrievalResult:
        if not req.use_knowledge_base or self.retrieval is None:
            return RetrievalResult(sources=[], searched=False)
        return await self.retrieval.retrieve(query, settings.rag, settings.context_window)

    async def prepare(self, req: ChatStreamRequest, settings: RuntimeSettings) -> TurnContext:
        """
        Everything that can fail with a proper HTTP status happens here, before streaming starts.
        Model checks and knowledge-base search come first so a failed request leaves nothing behind.
        """
        model = req.model or settings.model
        await self.ollama.ensure_model(model)

        if req.regenerate:
            if not req.conversation_id:
                raise AppError("There is no conversation to regenerate a response in.", status_code=400)
            conversation = await self.conversations.get_conversation(req.conversation_id)
            messages = await self.conversations.list_messages(conversation["id"])

            last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=None)
            if last_user is None:
                raise AppError("This conversation has no message to regenerate a response for.", status_code=400)

            user_message = messages[last_user]
            history = messages[:last_user]
            retrieval = await self._retrieve(req, user_message["content"], settings)

            # Only now drop the old answer(s), so a failed search never loses the previous response.
            await self.conversations.delete_messages([m["id"] for m in messages[last_user + 1 :]])
        else:
            if req.conversation_id:
                conversation = await self.conversations.get_conversation(req.conversation_id)
                history = await self.conversations.list_messages(conversation["id"])
            else:
                conversation = None
                history = []
            retrieval = await self._retrieve(req, req.message, settings)

            if conversation is None:
                conversation = await self.conversations.create_conversation(make_title(req.message), model)
            user_message = await self.conversations.add_message(conversation["id"], "user", req.message)

        return TurnContext(
            conversation=conversation,
            user_message=user_message,
            history=history,
            model=model,
            num_ctx=settings.context_window,
            history_limit=settings.history_limit,
            system_prompt=build_system_prompt(self.system_prompt, retrieval.sources, retrieval.searched),
            sources=retrieval.sources,
        )

    async def stream(self, ctx: TurnContext) -> AsyncIterator[dict[str, Any]]:
        """Yield events: meta, sources?, token*, then done or error. The answer is saved even if the client stops."""
        yield {
            "type": "meta",
            "conversation_id": ctx.conversation["id"],
            "user_message_id": ctx.user_message["id"],
            "title": ctx.conversation["title"],
        }

        public_sources = [public_source(s) for s in ctx.sources]
        if public_sources:
            yield {"type": "sources", "sources": public_sources}

        parts: list[str] = []
        error: str | None = None
        saved: dict[str, Any] | None = None

        try:
            messages = build_chat_messages(
                ctx.system_prompt,
                [{"role": m["role"], "content": m["content"]} for m in ctx.history],
                ctx.user_message["content"],
                ctx.history_limit,
            )
            async for chunk in self.ollama.chat_stream(messages, ctx.model, ctx.num_ctx):
                parts.append(chunk)
                yield {"type": "token", "content": chunk}
        except Exception as exc:  # CancelledError / GeneratorExit are not Exceptions and pass through
            error = describe_exception(exc)
        finally:
            content = "".join(parts)
            if content.strip():
                # Shielded so the save still completes when the client disconnects (Stop generation).
                with anyio.CancelScope(shield=True):
                    try:
                        saved = await self.conversations.add_message(
                            ctx.conversation["id"],
                            "assistant",
                            content,
                            sources=public_sources,
                            model_name=ctx.model,
                        )
                    except Exception:
                        logger.exception("Failed to save the assistant message")
                        error = error or "The response was generated but could not be saved to the database."

        if error:
            yield {"type": "error", "detail": error}
        elif saved is None:
            yield {"type": "error", "detail": "The model returned an empty response. Please try again."}
        else:
            yield {"type": "done", "message_id": saved["id"], "used_knowledge_base": bool(public_sources)}
