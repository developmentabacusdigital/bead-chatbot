from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.conversation.constraints import (
    extract_diameter_with_provenance,
    extract_into_state,
    extract_item_number,
    extract_length_with_provenance,
)
from app.services.conversation.engine import handle_turn
from app.services.conversation.intents import classify
from app.services.conversation.state import ProblemState
from app.services.llm import factory as llm_factory
from app.services.retrieval.answer import compose_qa_answer
from app.services.retrieval.product_search import _load_products

client = TestClient(app)

QA_PROMPT = (
    "Can you explain the difference between turned contact pins and stamped contact pins? "
    "I'd like to understand how their manufacturing processes differ and what factors I should "
    "consider when choosing between them."
)
COMPARE_PROMPT = (
    "I'm considering the L093 contact pin. Can you compare it with another suitable contact pin "
    "from your catalogue? I'd like to see the differences in material, dimensions, mounting "
    "options, and other available specifications so I can decide which one is more suitable."
)
CUSTOM_RFI_PROMPT = (
    "I'm looking for a custom contact pin for an industrial connector application. I need a "
    "specific pin diameter and length, and the component must withstand vibration and elevated "
    "operating temperatures. I haven't found an exact match in the catalogue. Can you help me "
    "organise these requirements into an inquiry for your sales or engineering team?"
)
DISCOVERY_PROMPT = (
    "I'm looking for a contact pin made of brass, around 1.5 mm in diameter, "
    "with a length of approximately 10 mm. It will be used in an electrical connector. "
    "Can you help me find suitable products from your catalogue?"
)


class _GroundedQAProvider:
    def __init__(self, answer_text):
        self.answer_text = answer_text
        self.last_system = ""
        self.last_user = ""

    def is_available(self):
        return True

    def complete(self, system, user, temperature=0.2, max_tokens=400):
        self.last_system = system
        self.last_user = user
        return self.answer_text


# --- Issue A: Technical Q&A ---

def test_qa_manufacturing_question_retrieves_bead_knowledge():
    assert classify(QA_PROMPT) == "qa"
    result = handle_turn(None, QA_PROMPT)
    assert result["intent"] == "qa"
    assert result["evidence"]
    titles = " ".join((e.get("source_title") or "") for e in result["evidence"]).lower()
    assert "swaging" in titles or "medical" in titles
    assert not any(a.get("type") == "rfi_prefill" for a in result["actions"])


def test_qa_returns_citations_when_supporting_evidence_exists(monkeypatch):
    provider = _GroundedQAProvider(
        "Bead Electronics uses a scrapless swaging process that forms metal rather than "
        "removing it like machining [Source 1]. Bead resources do not cover stamped contact pins."
    )
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider)
    llm_factory.reset()

    result = handle_turn(None, QA_PROMPT)
    assert result["intent"] == "qa"
    assert result["degraded"] is False
    assert result["citations"]
    assert result["evidence"]
    assert "swaging" in result["reply"].lower()
    assert "stamped" in result["reply"].lower()


def test_qa_partially_supported_prompt_instructs_only_supported_portions(monkeypatch):
    provider = _GroundedQAProvider(
        "Bead's swaging process reshapes metal through controlled forming [Source 1]. "
        "Information on stamped contact pins is not available in Bead resources."
    )
    monkeypatch.setattr(llm_factory, "_build", lambda name: provider)
    llm_factory.reset()

    evidence = [{
        "text": "Unlike machined contacts, which remove material, swaging reshapes metal.",
        "source_url": "https://beadelectronics.com/blog/swaging",
        "source_title": "Bead Electronics Swaging Press",
        "content_type": "blog",
        "_rerank_score": 0.65,
    }]
    res = compose_qa_answer(QA_PROMPT, evidence, use_llm=True)
    assert res["refused"] is False
    assert "only cover part of the question" in provider.last_system.lower()
    assert "stamped" in res["answer"].lower()


def test_qa_unsupported_question_does_not_fabricate_or_enter_rfi():
    prompt = "What is the exact Vickers hardness of beryllium copper C17200 after 4 hours at 600K?"
    result = handle_turn(None, prompt)
    assert result["intent"] == "qa"
    assert result["products"] == []
    assert not any(a.get("type") == "rfi_prefill" for a in result["actions"])
    assert "route it to a bead engineer" not in result["reply"].lower()
    assert "couldn't verify" in result["reply"].lower()


# --- Issue B: Product Identification & Comparison ---

def test_l093_and_m060_046_recognised_as_identifiers_not_lengths():
    for code in ("L093", "M060-046"):
        msg = f"I'm considering the {code} contact pin. What is its material?"
        assert extract_item_number(msg) == code
        assert extract_length_with_provenance(msg) is None
        assert extract_diameter_with_provenance(msg) is None
        ps = ProblemState()
        extract_into_state(msg, ps)
        assert ps.item_number is not None and ps.item_number.value == code
        assert ps.length_in_min is None
        assert ps.length_in_max is None


def test_compare_l093_retrieves_catalogue_products_without_rfi():
    assert classify(COMPARE_PROMPT) == "compare"
    result = handle_turn(None, COMPARE_PROMPT)
    assert result["intent"] == "compare"
    assert not any(a.get("type") == "rfi_prefill" for a in result["actions"])

    ap = result["state"]["active_problem"]
    assert ap["item_number"]["value"] == "L093"
    assert ap["length_in_min"] is None
    assert ap["length_in_max"] is None

    assert len(result["products"]) == 2
    catalogue = {p["item_number"]: p for p in _load_products()}
    for prod in result["products"]:
        assert prod["item_number"] in catalogue
        assert prod["item_number"].startswith("L093")

    action = next(a for a in result["actions"] if a["type"] == "comparison")
    assert action["auto_selected"] is True
    assert "mounting options" in action["unavailable_specs"]
    assert "mounting options" in result["reply"].lower()
    assert "not listed" in result["reply"].lower()


# --- Issue C: Custom Requirement Capture & RFI ---

def test_custom_rfi_captures_multiple_and_qualitative_requirements_without_inventing_dims():
    assert classify(CUSTOM_RFI_PROMPT) == "rfi"
    result = handle_turn(None, CUSTOM_RFI_PROMPT)
    assert result["intent"] == "rfi"
    assert any(a.get("type") == "rfi_prefill" for a in result["actions"])

    ap = result["state"]["active_problem"]
    assert ap["application"]["value"] == "industrial_connector"
    assert ap["application"]["raw_value"] == "industrial connector"
    assert ap["diameter_in_min"] is None
    assert ap["diameter_in_max"] is None
    assert ap["length_in_min"] is None
    assert ap["length_in_max"] is None

    notes_lower = " | ".join(ap["freeform_notes"]).lower()
    assert "contact pin" in notes_lower
    assert "custom" in notes_lower
    assert "vibration" in notes_lower
    assert "elevated operating temperatures" in notes_lower
    assert "exact catalogue match not established" in notes_lower
    assert "diameter value not provided" in notes_lower
    assert "length value not provided" in notes_lower
    assert "submitted" not in result["reply"].lower()


def test_custom_rfi_accumulates_requirements_across_turns():
    r1 = handle_turn(None, CUSTOM_RFI_PROMPT)
    sid = r1["session_id"]

    r2 = handle_turn(
        sid,
        "Diameter should be 1.5 mm, length 12 mm, material brass, and operating temperature up to 150C.",
    )
    ap2 = r2["state"]["active_problem"]
    assert ap2["application"]["value"] == "industrial_connector"
    assert ap2["material"]["value"] == "BR"
    assert ap2["diameter_in_min"] is not None
    assert ap2["length_in_min"] is not None

    notes2 = " | ".join(ap2["freeform_notes"]).lower()
    assert "vibration" in notes2
    assert "150c" in notes2
    assert "diameter value not provided" not in notes2
    assert "length value not provided" not in notes2

    r3 = handle_turn(sid, "Please prepare an RFI with these updated requirements.")
    assert any(a.get("type") == "rfi_prefill" for a in r3["actions"])
    assert "industrial_connector" in r3["reply"]
    assert "BR" in r3["reply"]
    assert "vibration" in r3["reply"].lower()


def test_rfi_endpoint_does_not_claim_submitted_without_smtp(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    resp = client.post(
        "/api/rfi",
        json={
            "contact_name": "Alex Engineer",
            "contact_email": "alex@example.com",
            "summary": "Application: industrial_connector\nNote: withstand vibration",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["submitted"] is False
    assert data["status"] == "prepared"


# --- Cross-workflow regression ---

def test_cross_workflow_discovery_and_frontend_rfi_sidebar_notes():
    disc = handle_turn(None, DISCOVERY_PROMPT)
    assert disc["intent"] == "discover"
    assert disc["products"]

    repo_root = Path(__file__).resolve().parents[2]
    app_js = (repo_root / "frontend" / "app.js").read_text(encoding="utf-8")
    assert "ap.freeform_notes" in app_js
    assert "Requirement Note" in app_js
    assert "square_in_min" in app_js
