import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.conversation.state import _SESSIONS
from app.services.llm import factory as llm_factory


@pytest.fixture(autouse=True)
def reset_state_and_llm(monkeypatch):
    """Isolate tests: clear in-memory sessions and default to mock LLM."""
    _SESSIONS.clear()
    llm_factory.reset()
    monkeypatch.setenv("BEAD_LLM_PROVIDER", "mock")
    yield
    _SESSIONS.clear()
    llm_factory.reset()
