"""Choose an LLM provider based on environment configuration.

Priority (when BEAD_LLM_PROVIDER=auto):
    1. OpenRouter (if OPENROUTER_API_KEY is set and valid)
    2. Gemini     (if GEMINI_API_KEY is set and valid)
    3. Ollama     (if reachable at localhost:11434)
    4. Mock       (always works — deterministic fallback)
"""
import logging
import os
from pathlib import Path
from dotenv import load_dotenv

from app.services.llm.provider import (
    LLMAuthError,
    LLMError,
    LLMGenerationError,
    LLMRateLimitError,
    LLMUnavailableError,
)

logger = logging.getLogger(__name__)

# Load .env relative to backend/ so the factory works even if config.py
# hasn't been imported yet. Do not override already-set env vars in production.
_ENV_PATH = Path(__file__).resolve().parents[3] / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH, override=False)

PRIORITY_ORDER = ("openrouter", "gemini", "ollama", "mock")

_PROVIDER = None
_PROVIDER_NAME = None
_FAILED_PROVIDERS = set()


def _build(name):
    if name == "openrouter":
        from app.services.llm.openrouter_provider import OpenRouterProvider
        return OpenRouterProvider()
    if name == "gemini":
        from app.services.llm.gemini_provider import GeminiProvider
        return GeminiProvider()
    if name == "ollama":
        from app.services.llm.ollama_provider import OllamaProvider
        return OllamaProvider(
            model=os.environ.get("BEAD_OLLAMA_MODEL", "qwen2.5-coder:7b")
        )
    from app.services.llm.mock_provider import MockProvider
    return MockProvider()


def _select_next_auto(exclude=None):
    excluded = set(exclude or ()) | _FAILED_PROVIDERS
    for name in PRIORITY_ORDER:
        if name in excluded:
            continue
        try:
            prov = _build(name)
            if name == "mock" or (hasattr(prov, "is_available") and prov.is_available()):
                return name, prov
        except Exception as exc:
            logger.warning("LLM provider %s unavailable during selection: %s", name, type(exc).__name__)
    return "mock", _build("mock")


def get_provider():
    """Return the active provider, choosing based on env at first call."""
    global _PROVIDER, _PROVIDER_NAME
    if _PROVIDER is not None:
        return _PROVIDER

    requested = os.environ.get("BEAD_LLM_PROVIDER", "auto").lower().strip()

    # Explicit override
    if requested in ("openrouter", "gemini", "ollama", "mock"):
        provider = _build(requested)
        if requested != "mock" and hasattr(provider, "is_available") and not provider.is_available():
            raise RuntimeError(
                "BEAD_LLM_PROVIDER=" + requested + " was requested but the provider is not configured"
            )
        _PROVIDER = provider
        _PROVIDER_NAME = requested
        return _PROVIDER

    # Auto mode — try in priority order
    name, provider = _select_next_auto()
    _PROVIDER = provider
    _PROVIDER_NAME = name
    return _PROVIDER


def complete_with_fallback(system: str, user: str, temperature: float = 0.2, max_tokens: int = 400) -> str:
    """Run completion on the active provider, falling back in priority order on auto mode."""
    global _PROVIDER, _PROVIDER_NAME
    requested = os.environ.get("BEAD_LLM_PROVIDER", "auto").lower().strip()
    provider = get_provider()
    active_name = _PROVIDER_NAME or "auto"

    try:
        return provider.complete(system=system, user=user, temperature=temperature, max_tokens=max_tokens)
    except (LLMAuthError, LLMRateLimitError, LLMUnavailableError, LLMGenerationError) as exc:
        logger.warning("LLM provider %s failed (%s)", active_name, type(exc).__name__)
        if requested in ("openrouter", "gemini", "ollama", "mock"):
            raise
        if isinstance(exc, LLMAuthError) and active_name != "auto":
            _FAILED_PROVIDERS.add(active_name)

        # Try remaining providers in priority order
        tried = {active_name}
        while True:
            next_name, next_prov = _select_next_auto(exclude=tried)
            tried.add(next_name)
            _PROVIDER = next_prov
            _PROVIDER_NAME = next_name
            if next_name == "mock":
                return next_prov.complete(system=system, user=user, temperature=temperature, max_tokens=max_tokens)
            try:
                return next_prov.complete(system=system, user=user, temperature=temperature, max_tokens=max_tokens)
            except LLMError as next_exc:
                logger.warning("Fallback LLM provider %s failed (%s)", next_name, type(next_exc).__name__)
                if isinstance(next_exc, LLMAuthError):
                    _FAILED_PROVIDERS.add(next_name)


def provider_name():
    """Return the name of the active provider (useful for diagnostics)."""
    if _PROVIDER_NAME is None:
        get_provider()
    return _PROVIDER_NAME


def reset():
    """Force re-evaluation on next get_provider() call. Used by tests."""
    global _PROVIDER, _PROVIDER_NAME, _FAILED_PROVIDERS
    _PROVIDER = None
    _PROVIDER_NAME = None
    _FAILED_PROVIDERS = set()
