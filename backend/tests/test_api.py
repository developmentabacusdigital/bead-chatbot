from fastapi.testclient import TestClient

from app.api import chat as chat_module
from app.main import app

client = TestClient(app)


def test_root_and_health():
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert r_root.json()["status"] == "ok"

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["provider"] == "mock"


def test_chat_validation_and_session_lifecycle():
    assert client.post("/api/chat", json={"message": "   "}).status_code == 400
    assert client.post("/api/chat", json={}).status_code == 422

    r_chat = client.post("/api/chat", json={"message": "I need a hollow pin"})
    assert r_chat.status_code == 200
    sid = r_chat.json()["session_id"]

    r_sess = client.get(f"/api/session/{sid}")
    assert r_sess.status_code == 200
    assert r_sess.json()["session_id"] == sid

    r_reset = client.post(f"/api/reset/{sid}")
    assert r_reset.status_code == 200
    assert r_reset.json()["new_session_id"] != sid
    assert client.get(f"/api/session/{sid}").status_code == 404


def test_rfi_endpoint_prepared_without_smtp(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    resp = client.post(
        "/api/rfi",
        json={
            "contact_name": "Jane Engineer",
            "contact_email": "jane@example.com",
            "company": "Acme MedTech",
            "summary": "Product family: hollow_pin\nMaterial: C26000",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "prepared"
    assert data["submitted"] is False
    assert data["recipient"] == "info@beadelectronics.com"
    assert data["mailto_url"].startswith("mailto:info@beadelectronics.com?")


def test_rfi_endpoint_rejects_invalid_email():
    resp = client.post(
        "/api/rfi",
        json={
            "contact_name": "Jane",
            "contact_email": "not-an-email",
            "summary": "Need pins",
        },
    )
    assert resp.status_code == 422


def test_cors_allows_vercel_preview_without_credentials():
    resp = client.options(
        "/api/health",
        headers={
            "Origin": "https://bead-chatbot-git-fix-team.vercel.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://bead-chatbot-git-fix-team.vercel.app"
    assert resp.headers.get("access-control-allow-credentials") is None


def test_openapi_generation_includes_all_routes_and_degraded_fields():
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    for path in ("/api/chat", "/api/health", "/api/session/{session_id}",
                 "/api/reset/{session_id}", "/api/rfi"):
        assert path in schema["paths"]

    chat_schema = schema["components"]["schemas"]["ChatResponse"]["properties"]
    assert {"degraded", "citations", "llm_error", "warnings"}.issubset(chat_schema)


def test_chat_response_normalizes_products_and_public_evidence(monkeypatch):
    def fake_handle(session_id, message):
        return {
            "session_id": session_id or "sess-normalized",
            "reply": "Here are the results.",
            "intent": "discover",
            "state": {},
            "products": [
                {
                    "item_number": "A001-001",
                    "material": "C26000",
                    "length_in": "0.100",
                    "source_url": "https://catalog.beadelectronics.com/a001-001",
                    "_length_num": 0.1,
                },
                {"item_number": "A001-002", "material": None, "source_url": "javascript:alert(1)"},
                "bad-record",
            ],
            "evidence": [{
                "source_title": "Swaging",
                "source_url": "https://beadelectronics.com/blog/swaging",
                "content_type": "blog",
                "chunk_index": 2,
                "text": "This raw chunk must not reach the client.",
            }],
            "actions": [],
            "suggestions": [],
        }

    monkeypatch.setattr(chat_module, "handle_turn", fake_handle)
    resp = client.post("/api/chat", json={"message": "show me pins"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["products"]) == 2
    assert data["products"][0]["source_title"] == "Bead catalog: A001-001"
    assert data["products"][0]["incomplete"] is True
    assert data["products"][1]["source_url"] is None
    assert all(not k.startswith("_") for k in data["products"][0])
    assert any("malformed" in w for w in data["warnings"])
    assert "text" not in data["evidence"][0]
    assert data["evidence"][0]["chunk_index"] == 2


def test_malformed_client_state_is_ignored():
    resp = client.post("/api/chat", json={
        "message": "show me hollow pins",
        "state": {"active_problem": {"material": {"value": {"nested": "object"}}}},
    })
    assert resp.status_code == 200
    ap = resp.json()["state"]["active_problem"]
    assert ap["material"] is None


def test_chat_exposes_ai_degraded_state():
    resp = client.post("/api/chat", json={"message": "What is the swaging process?"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["degraded"] is True
    assert "language model" in data["reply"].lower()
    assert data["citations"]


class _FakeSMTP:
    last_message = None

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self):
        return None

    def login(self, user, password):
        return None

    def send_message(self, message):
        _FakeSMTP.last_message = message


class _FailingSMTP(_FakeSMTP):
    def send_message(self, message):
        raise RuntimeError("simulated SMTP failure")


def test_rfi_smtp_submission_includes_structured_requirements(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "test-user")
    monkeypatch.setenv("SMTP_PASSWORD", "test-password")
    monkeypatch.setattr(chat_module.smtplib, "SMTP", _FakeSMTP)
    _FakeSMTP.last_message = None

    resp = client.post("/api/rfi", json={
        "contact_name": "Jane Engineer",
        "contact_email": "jane@example.com",
        "company": "Acme MedTech",
        "phone": "+1 555 0100",
        "notes": "Please confirm tooling options.",
        "summary": "Product family: solid_wire_pin",
        "requirements": {"material": "C26000", "position_count": 20},
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "submitted"
    assert data["submitted"] is True
    assert "Structured Requirements" not in data["body"]
    assert "C26000" not in data["body"]
    assert "Structured Requirements" in _FakeSMTP.last_message.get_content()
    assert "C26000" in _FakeSMTP.last_message.get_content()
    assert "position_count" in _FakeSMTP.last_message.get_content()
    assert _FakeSMTP.last_message is not None


def test_rfi_smtp_failure_is_not_reported_as_submitted(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setattr(chat_module.smtplib, "SMTP", _FailingSMTP)

    resp = client.post("/api/rfi", json={
        "contact_name": "Jane Engineer",
        "contact_email": "jane@example.com",
        "summary": "Need pins",
    })
    assert resp.status_code == 502
    assert "failed" in resp.json()["detail"].lower()
