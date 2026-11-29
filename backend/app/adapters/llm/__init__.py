"""LLM-адаптеры (ADR-006)."""

from app.adapters.llm.base import LLMAdapter, LLMChatResult, LLMUsage
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter

__all__ = [
    "LLMAdapter",
    "LLMChatResult",
    "LLMUsage",
    "OpenAICompatibleAdapter",
]
