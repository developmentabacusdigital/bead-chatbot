"""OpenRouter provider. Uses the OpenAI-compatible chat completions API."""
import os
from openai import OpenAI

from app.services.llm.provider import (
    LLMAuthError,
    LLMGenerationError,
    LLMRateLimitError,
    LLMUnavailableError,
)


class OpenRouterProvider:
    def __init__(self, api_key=None, model=None, timeout=60.0):
        self.api_key = (api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")).strip()
        self.model = model or os.environ.get(
            "OPENROUTER_MODEL", "google/gemini-2.0-flash-001"
        )
        self.timeout = timeout
        self._client = None
        self._auth_failed = False

    def _get_client(self):
        if self._client is None:
            if not self.api_key:
                raise LLMUnavailableError("OPENROUTER_API_KEY not set")
            self._client = OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=self.api_key,
                timeout=self.timeout,
            )
        return self._client

    def is_available(self):
        return bool(self.api_key) and not self._auth_failed

    def complete(self, system, user, temperature=0.3, max_tokens=500):
        if not self.api_key:
            raise LLMUnavailableError("OpenRouter not configured")
        if self._auth_failed:
            raise LLMAuthError("OpenRouter authentication previously failed")
        client = self._get_client()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except Exception as exc:
            msg = str(exc).lower()
            status = getattr(exc, "status_code", None)
            if status in (401, 403) or "authentication" in msg or "api key" in msg or "unauthorized" in msg:
                self._auth_failed = True
                raise LLMAuthError("OpenRouter authentication failed") from exc
            if status == 429 or "rate limit" in msg or "quota" in msg:
                raise LLMRateLimitError("OpenRouter rate limit exceeded") from exc
            if "timeout" in msg or "connection" in msg or "connect" in msg:
                raise LLMUnavailableError("OpenRouter unreachable") from exc
            raise LLMGenerationError("OpenRouter generation failed") from exc

        if not response.choices:
            return ""
        return (response.choices[0].message.content or "").strip()
