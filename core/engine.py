"""
core/engine.py
--------------
Inference engine implementations.

Supported providers
~~~~~~~~~~~~~~~~~~~
* OllamaProvider  – local Ollama server (default)
* VLLMProvider    – local vLLM OpenAI-compatible server
* OpenAIProvider  – OpenAI / any OpenAI-compatible cloud API

Adding a new provider
~~~~~~~~~~~~~~~~~~~~~
1. Create a class that inherits ``BaseInferenceEngine``.
2. Implement ``complete()`` and ``complete_async()``.
3. Register the class name in ``EngineFactory.REGISTRY``.
"""

import asyncio
import logging
from typing import Any

import httpx

from core.base import BaseInferenceEngine

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _raise_for_status(response: httpx.Response) -> None:
    """Raise a descriptive RuntimeError on HTTP errors.

    Args:
        response: The httpx.Response object to check.

    Raises:
        RuntimeError: If the HTTP status code indicates an error.
    """
    if response.is_error:
        raise RuntimeError(
            f"HTTP {response.status_code} from {response.url}: {response.text[:300]}"
        )


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------

class OllamaProvider(BaseInferenceEngine):
    """Inference via a locally-running Ollama server.

    Args:
        base_url: Base URL of the Ollama REST API (e.g. ``http://localhost:11434``).
        model: Model tag to use (e.g. ``llama3:8b``).
        timeout: HTTP timeout in seconds.
        options: Extra model parameters forwarded verbatim to the API.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3:8b",
        timeout: float = 120.0,
        options: dict[str, Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.options = options or {}

    def _build_payload(self, system_prompt: str, user_prompt: str) -> dict:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": self.options,
        }

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send a blocking chat completion request to Ollama.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("OllamaProvider.complete → %s", url)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["message"]["content"]

    async def complete_async(self, system_prompt: str, user_prompt: str) -> str:
        """Async chat completion request to Ollama.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("OllamaProvider.complete_async → %s", url)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["message"]["content"]


# ---------------------------------------------------------------------------
# vLLM  (OpenAI-compatible endpoint)
# ---------------------------------------------------------------------------

class VLLMProvider(BaseInferenceEngine):
    """Inference via a vLLM server exposing an OpenAI-compatible ``/v1/chat/completions`` endpoint.

    Args:
        base_url: Base URL (e.g. ``http://localhost:8000``).
        model: Model name as registered in vLLM.
        timeout: HTTP timeout in seconds.
        temperature: Sampling temperature.
        max_tokens: Maximum tokens to generate.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        model: str = "mistral-7b",
        timeout: float = 120.0,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.temperature = temperature
        self.max_tokens = max_tokens

    def _build_payload(self, system_prompt: str, user_prompt: str) -> dict:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Blocking chat completion via vLLM.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/v1/chat/completions"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("VLLMProvider.complete → %s", url)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def complete_async(self, system_prompt: str, user_prompt: str) -> str:
        """Async chat completion via vLLM.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/v1/chat/completions"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("VLLMProvider.complete_async → %s", url)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# OpenAI / OpenAI-compatible cloud
# ---------------------------------------------------------------------------

class OpenAIProvider(BaseInferenceEngine):
    """Inference via the OpenAI API (or any compatible cloud endpoint).

    Args:
        api_key: OpenAI API key (falls back to ``OPENAI_API_KEY`` env var if empty).
        base_url: Override base URL for compatible providers (e.g. Groq, Together).
        model: Model identifier (e.g. ``gpt-4o-mini``).
        timeout: HTTP timeout in seconds.
        temperature: Sampling temperature.
        max_tokens: Maximum tokens to generate.
    """

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: float = 60.0,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> None:
        import os
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.temperature = temperature
        self.max_tokens = max_tokens

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _build_payload(self, system_prompt: str, user_prompt: str) -> dict:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Blocking chat completion via OpenAI API.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("OpenAIProvider.complete → %s", url)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=self._headers(), json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def complete_async(self, system_prompt: str, user_prompt: str) -> str:
        """Async chat completion via OpenAI API.

        Args:
            system_prompt: System / persona prompt.
            user_prompt: User message.

        Returns:
            Model response text.
        """
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(system_prompt, user_prompt)
        logger.debug("OpenAIProvider.complete_async → %s", url)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=self._headers(), json=payload)
            _raise_for_status(resp)
            data = resp.json()
        return data["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

class EngineFactory:
    """Create an inference engine from a string name.

    Registry maps provider name (lowercase) → class.
    Add new providers here without touching calling code.
    """

    REGISTRY: dict[str, type[BaseInferenceEngine]] = {
        "ollama": OllamaProvider,
        "vllm": VLLMProvider,
        "openai": OpenAIProvider,
    }

    @classmethod
    def create(cls, provider: str, **kwargs: Any) -> BaseInferenceEngine:
        """Instantiate an engine by provider name.

        Args:
            provider: One of ``"ollama"``, ``"vllm"``, ``"openai"`` (case-insensitive).
            **kwargs: Forwarded to the provider constructor.

        Returns:
            Configured ``BaseInferenceEngine`` instance.

        Raises:
            ValueError: If the provider name is not registered.
        """
        key = provider.lower()
        if key not in cls.REGISTRY:
            raise ValueError(
                f"Unknown provider '{provider}'. Available: {list(cls.REGISTRY)}"
            )
        logger.info("Creating inference engine: %s", key)
        return cls.REGISTRY[key](**kwargs)
