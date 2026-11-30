"""Abstract LLM provider and structured error hierarchy."""
from typing import Protocol


class LLMError(Exception):
    """Base class for LLM provider errors."""


class LLMAuthError(LLMError):
    """Authentication or authorization failure (e.g., invalid or expired API key)."""


class LLMRateLimitError(LLMError):
    """Rate limit or quota exceeded."""


class LLMUnavailableError(LLMError):
    """Provider unreachable, timed out, or not configured."""


class LLMGenerationError(LLMError):
    """Provider returned an unexpected error during generation."""


class LLMProvider(Protocol):
    def complete(self, system: str, user: str, temperature: float = 0.3, max_tokens: int = 500) -> str:
        ...

    def is_available(self) -> bool:
        ...
