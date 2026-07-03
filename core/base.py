"""
core/base.py
------------
Abstract base classes (interfaces) for the translation system.
All translator implementations must inherit from BaseTranslator.
"""

from abc import ABC, abstractmethod
from typing import Any


class BaseTranslator(ABC):
    """Abstract interface that every translator plugin must implement.

    Args:
        config: A configuration object (AppSettings or dict-like).
        engine: An inference engine instance (BaseInferenceEngine subclass).
    """

    def __init__(self, config: Any, engine: Any) -> None:
        self.config = config
        self.engine = engine

    @abstractmethod
    def translate(self, text: str, context: dict[str, Any] | None = None) -> str:
        """Translate a single piece of text.

        Args:
            text: Raw source text to translate.
            context: Optional context dict (e.g. glossary, surrounding lines).

        Returns:
            Translated text string.
        """

    @abstractmethod
    def translate_batch(
        self,
        texts: list[str],
        context: dict[str, Any] | None = None,
    ) -> list[str]:
        """Translate a batch of texts while preserving order.

        Args:
            texts: List of raw source strings.
            context: Optional shared context for the whole batch.

        Returns:
            List of translated strings in the same order as input.
        """


class BaseInferenceEngine(ABC):
    """Abstract interface for AI inference back-ends (Ollama, vLLM, OpenAI …)."""

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send a chat completion request.

        Args:
            system_prompt: Instruction / persona prompt for the model.
            user_prompt: Actual content to process.

        Returns:
            Model response as a plain string.
        """

    @abstractmethod
    async def complete_async(self, system_prompt: str, user_prompt: str) -> str:
        """Async variant of :meth:`complete` for concurrent requests.

        Args:
            system_prompt: Instruction / persona prompt for the model.
            user_prompt: Actual content to process.

        Returns:
            Model response as a plain string.
        """
