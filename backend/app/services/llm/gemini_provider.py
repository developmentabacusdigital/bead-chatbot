"""Google Gemini provider via the google-generativeai SDK."""
import os

from app.services.llm.provider import (
    LLMAuthError,
    LLMGenerationError,
    LLMRateLimitError,
    LLMUnavailableError,
)


class GeminiProvider:
    def __init__(self, api_key=None, model=None, timeout=60.0):
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        self.model_name = model or os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
        self.timeout = timeout
        self._model = None
        self._auth_failed = False

    def _get_model(self):
        if self._model is None:
            if not self.api_key:
                raise LLMUnavailableError("GEMINI_API_KEY not set")
            import google.generativeai as genai
            genai.configure(api_key=self.api_key)
            self._model = genai.GenerativeModel(self.model_name)
        return self._model

    def is_available(self):
        return bool(self.api_key) and not self._auth_failed

    def complete(self, system, user, temperature=0.3, max_tokens=500):
        if not self.api_key:
            raise LLMUnavailableError("Gemini not configured")
        if self._auth_failed:
            raise LLMAuthError("Gemini authentication previously failed")
        model = self._get_model()
        combined = system.strip() + "\n\n" + user.strip()
        try:
            response = model.generate_content(
                combined,
                generation_config={
                    "temperature": temperature,
                    "max_output_tokens": max_tokens,
                },
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "api key" in msg or "permission" in msg or "unauthenticated" in msg or "401" in msg or "403" in msg:
                self._auth_failed = True
                raise LLMAuthError("Gemini authentication failed") from exc
            if "quota" in msg or "rate" in msg or "429" in msg or "resource exhausted" in msg:
                raise LLMRateLimitError("Gemini rate limit exceeded") from exc
            if "timeout" in msg or "connection" in msg or "unavailable" in msg:
                raise LLMUnavailableError("Gemini unreachable") from exc
            raise LLMGenerationError("Gemini generation failed") from exc

        if hasattr(response, "text") and response.text:
            return response.text.strip()
        try:
            return response.candidates[0].content.parts[0].text.strip()
        except (AttributeError, IndexError):
            return ""
