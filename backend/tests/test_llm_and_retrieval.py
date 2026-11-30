from types import SimpleNamespace

import pytest

from app.services.llm import factory as llm_factory
from app.services.llm import openrouter_provider as openrouter_module
from app.services.llm.openrouter_provider import OpenRouterProvider
from app.services.llm.provider import LLMAuthError, LLMUnavailableError
from app.services.retrieval.answer import compose_qa_answer


class _ExpiredOpenRouter:
    def is_available(self):
        return True

    def complete(self, system, user, temperature=0.2, max_tokens=400):
        raise LLMAuthError("OpenRouter authentication failed")


class _HealthyGemini:
    def is_available(self):
        return True

    def complete(self, system, user, temperature=0.2, max_tokens=400):
        return "Swaging is a cold-forming process used by Bead Electronics [Source 1]."


class _UnavailableProvider:
    def is_available(self):
        return False

    def complete(self, system, user, temperature=0.2, max_tokens=400):
        raise LLMUnavailableError("Unavailable")


def test_expired_provider_falls_back_to_next_priority_without_leaking_secrets(monkeypatch):
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()

    def fake_build(name):
        if name == "openrouter":
            return _ExpiredOpenRouter()
        if name == "gemini":
            return _HealthyGemini()
        return _UnavailableProvider()

    monkeypatch.setattr(llm_factory, "_build", fake_build)

    evidence = [{
        "text": "Bead Electronics uses a proprietary scrapless swaging process.",
        "source_url": "https://beadelectronics.com/blog/swaging",
        "source_title": "Swaging",
        "content_type": "blog",
        "_rerank_score": 0.75,
    }]
    res = compose_qa_answer("What is the swaging process?", evidence, use_llm=True)
    assert res["refused"] is False
    assert res["degraded"] is False
    assert "cold-forming" in res["answer"]
    assert "[Source" not in res["answer"]
    assert res["source_refs"] == [1]
    assert llm_factory.provider_name() == "gemini"


def test_retrieval_only_answer_never_pastes_raw_document_text():
    evidence = [{
        "text": "Bead Electronics uses a proprietary scrapless swaging process.",
        "source_url": "https://beadelectronics.com/blog/swaging",
        "source_title": "Swaging",
        "content_type": "blog",
        "_rerank_score": 0.75,
    }]
    res = compose_qa_answer("What is the swaging process?", evidence, use_llm=False)
    assert res["degraded"] is True
    assert "scrapless swaging process" not in res["answer"]
    assert "linked source" in res["answer"].lower()


def test_all_providers_unavailable_returns_honest_degraded_message():
    evidence = [{
        "text": "Bead Electronics uses a proprietary scrapless swaging process to form contact pins.",
        "source_url": "https://beadelectronics.com/blog/swaging",
        "source_title": "Swaging",
        "content_type": "blog",
        "_rerank_score": 0.75,
    }]
    res = compose_qa_answer("What is the swaging process?", evidence, use_llm=True)
    assert res["refused"] is False
    assert res["degraded"] is True
    assert "unavailable" in res["answer"].lower()
    assert "verified excerpt" not in res["answer"].lower()
    assert "proprietary scrapless swaging process" not in res["answer"]


def test_empty_and_weak_evidence_refused():
    assert compose_qa_answer("What is swaging?", [], use_llm=True)["refused"] is True
    weak = [{
        "text": "Unrelated text",
        "source_url": "https://example.com",
        "source_title": "Ex",
        "_rerank_score": 0.12,
    }]
    assert compose_qa_answer("What is swaging?", weak, use_llm=True)["refused"] is True


def test_exact_product_specific_question_without_part_evidence_refused():
    loosely_related = [{
        "text": "Medical connectors must maintain low, stable contact resistance.",
        "source_url": "https://beadelectronics.com/blog/medical",
        "source_title": "Medical Connectors",
        "content_type": "blog",
        "_rerank_score": 0.65,
    }]
    res = compose_qa_answer("What is the exact contact resistance of W018-584AC?", loosely_related, use_llm=True)
    assert res["refused"] is True
    assert res["evidence"] == []
    assert "don't have that specific information" in res["answer"].lower()


class _StaticProvider:
    answer = "Swaging is a cold-forming process used by Bead Electronics [Source 1]."

    def __init__(self):
        self.system = ""
        self.user = ""

    def is_available(self):
        return True

    def complete(self, system, user, temperature=0.2, max_tokens=400):
        self.system = system
        self.user = user
        return self.answer


def _swaging_evidence():
    return [{
        "text": "Bead Electronics uses a proprietary scrapless swaging process.",
        "source_url": "https://beadelectronics.com/blog/swaging",
        "source_title": "Swaging",
        "content_type": "blog",
        "_rerank_score": 0.75,
    }]


def test_grouped_source_markers_are_stripped_and_validated(monkeypatch):
    provider = _StaticProvider()
    provider.answer = "Swaging is a cold-forming process [Source 1, Source 2]."
    evidence = _swaging_evidence() + [
        dict(_swaging_evidence()[0], source_url="https://beadelectronics.com/blog/swaging-2")
    ]
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider if name == "gemini" else _UnavailableProvider())

    res = compose_qa_answer("What is the swaging process?", evidence, use_llm=True)
    assert res["refused"] is False
    assert "[Source" not in res["answer"]
    assert res["source_refs"] == [1, 2]


def test_llm_answer_with_unsupported_commercial_commitment_is_refused(monkeypatch):
    provider = _StaticProvider()
    provider.answer = "We can deliver within 3 days [Source 1]."
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider if name == "gemini" else _UnavailableProvider())

    res = compose_qa_answer("What is the swaging process?", _swaging_evidence(), use_llm=True)
    assert res["refused"] is True
    assert res["evidence"] == []
    assert "don't have that specific information" in res["answer"].lower()


def test_llm_answer_without_source_or_general_marker_is_refused(monkeypatch):
    provider = _StaticProvider()
    provider.answer = "Swaging is a cold-forming process used by Bead Electronics."
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider if name == "gemini" else _UnavailableProvider())

    res = compose_qa_answer("What is the swaging process?", _swaging_evidence(), use_llm=True)
    assert res["refused"] is True


def test_general_engineering_answer_is_allowed_without_source_citation(monkeypatch):
    provider = _StaticProvider()
    provider.answer = "In general, swaging is a cold-forming process."
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider if name == "gemini" else _UnavailableProvider())

    res = compose_qa_answer("What is the swaging process?", _swaging_evidence(), use_llm=True)
    assert res["refused"] is False
    assert "In general" in res["answer"]


def test_llm_context_includes_source_tier_metadata(monkeypatch):
    provider = _StaticProvider()
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "auto")
    llm_factory.reset()
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider if name == "gemini" else _UnavailableProvider())

    compose_qa_answer("What is the swaging process?", _swaging_evidence(), use_llm=True)
    assert "Source type: Bead-published engineering context, not a product specification" in provider.user
    assert "For commercial requests, recommend an RFI" in provider.system


def test_openrouter_401_is_classified_as_auth_failure(monkeypatch):
    class _UnauthorizedCompletions:
        def create(self, **kwargs):
            error = Exception("invalid api key")
            error.status_code = 401
            raise error

    class _FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_UnauthorizedCompletions())

    monkeypatch.setattr(openrouter_module, "OpenAI", _FakeOpenAI)
    provider = OpenRouterProvider(api_key="dummy-key-for-test")

    with pytest.raises(LLMAuthError):
        provider.complete(system="system", user="user")

    assert provider.is_available() is False
