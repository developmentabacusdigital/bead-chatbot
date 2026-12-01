from fastapi.testclient import TestClient

from app.main import app
from app.services.conversation import engine
from app.services.conversation.engine import handle_turn
from app.services.conversation.intents import classify
from app.services.conversation.state import _SESSIONS

client = TestClient(app)


def test_general_difference_question_is_qa_not_product_compare():
    assert classify("What is the difference between solid wire pins and hollow pins?") == "qa"
    assert classify("compare A001-001 and A001-002") == "compare"


def test_state_rehydration_with_and_without_session_id():
    # 1. State with embedded session_id but NO top-level session_id
    state_payload = {
        "session_id": "sess-embedded-123",
        "active_problem": {
            "product_family": {"value": "hollow_pin", "source": "user_stated", "confidence": "high"},
            "end_type": {"value": "999deg", "source": "user_stated", "confidence": "high"},
        },
        "questions_asked": ["product_family"],
        "turn_count": 2,
        "previous_problems": [],
    }
    resp = client.post("/api/chat", json={"message": "show me hollow pins", "state": state_payload})
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"] == "sess-embedded-123"
    assert "relaxed some filters" in data["reply"].lower()
    assert data["state"]["active_problem"]["end_type"]["value"] == "999deg"


def test_state_rehydration_without_any_session_id():
    state_payload = {
        "active_problem": {
            "material": {"value": "C51000", "source": "user_stated", "confidence": "high"},
        },
        "turn_count": 1,
    }
    resp = client.post("/api/chat", json={"message": "show me hollow pins", "state": state_payload})
    assert resp.status_code == 200
    data = resp.json()
    assert data["session_id"]
    assert data["state"]["active_problem"]["material"]["value"] == "C51000"


def test_existing_session_not_overwritten_when_state_omitted():
    r1 = client.post("/api/chat", json={"message": "I need a hollow pin"})
    assert r1.status_code == 200
    sid = r1.json()["session_id"]

    # Second turn sends session_id only (no state)
    r2 = client.post("/api/chat", json={"session_id": sid, "message": "Material C26000"})
    assert r2.status_code == 200
    ap = r2.json()["state"]["active_problem"]
    assert ap["product_family"]["value"] == "hollow_pin"
    assert ap["material"]["value"] == "C26000"


def test_malformed_state_handled_safely():
    resp = client.post("/api/chat", json={"message": "hello", "state": {"active_problem": "bad"}})
    assert resp.status_code == 200
    assert resp.json()["session_id"]


def test_product_family_context_switch_and_no_stale_constraints():
    r1 = handle_turn(None, "I need contact pins for an automotive application.")
    sid = r1["session_id"]
    r2 = handle_turn(sid, "They should be through-hole.")
    r3 = handle_turn(sid, "20 positions.")
    assert r3["state"]["active_problem"]["application"]["value"] == "automotive"
    assert r3["state"]["active_problem"]["position_count"]["value"] == 20

    # Context switch to tubular pin
    r4 = handle_turn(sid, "Actually, I need a tubular pin instead.")
    assert "starting fresh" in r4["reply"].lower()
    ap4 = r4["state"]["active_problem"]
    assert ap4["product_family"]["value"] == "hollow_pin"
    assert ap4["application"]["value"] == "automotive"
    assert ap4["mounting"]["value"] == "through_hole"
    assert ap4["position_count"]["value"] == 20
    assert ap4["material"] is None
    assert len(r4["state"]["previous_problems"]) == 1


def test_adding_constraint_does_not_reset_context():
    r1 = handle_turn(None, "I need a hollow pin")
    sid = r1["session_id"]
    r2 = handle_turn(sid, "Make it C26000")
    assert "starting fresh" not in r2["reply"].lower()
    ap = r2["state"]["active_problem"]
    assert ap["product_family"]["value"] == "hollow_pin"
    assert ap["material"]["value"] == "C26000"


def test_alternatives_respect_incompatible_material_constraint():
    r1 = handle_turn(None, "Tell me about W018-584AC")
    sid = r1["session_id"]
    # Inject incompatible material into state
    _SESSIONS[sid].active_problem.set("material", "ZZZZZ")
    r2 = handle_turn(sid, "Show me alternatives to W018-584AC")
    assert r2["products"] == []
    assert "couldn't find compatible alternatives" in r2["reply"].lower()
    assert "not offering approximate matches" in r2["reply"].lower()
    assert "ZZZZZ" in r2["reply"]


def test_explicit_full_reset_clears_family_independent_constraints():
    r1 = handle_turn(None, "I need a hollow pin for automotive with 20 positions.")
    sid = r1["session_id"]
    assert r1["state"]["active_problem"]["application"]["value"] == "automotive"
    assert r1["state"]["active_problem"]["position_count"]["value"] == 20

    r2 = handle_turn(sid, "Actually, forget that. I need a pin assembly.")
    ap = r2["state"]["active_problem"]
    assert "starting fresh" in r2["reply"].lower()
    assert ap["product_family"]["value"] == "pin_assembly"
    assert ap["application"] is None
    assert ap["mounting"] is None
    assert ap["position_count"] is None


def test_alternatives_do_not_claim_compatibility_from_shared_attributes():
    result = handle_turn(None, "Show me alternatives to W018-584AC")
    assert result["products"]
    alternatives = next(a for a in result["actions"] if a["type"] == "alternatives_summary")
    # Sharing published characteristics is not evidence of compatibility.
    assert alternatives["compatibility"] == "unconfirmed"
    assert "not established" in alternatives["compatibility_basis"]
    assert "compatible alternatives" not in result["reply"].lower()
    assert "closest catalogue matches" in result["reply"].lower()
    assert "share published characteristics only" in result["reply"].lower()
    assert "sharing published characteristics does not establish compatibility" in result["reply"].lower()


def test_position_count_without_catalog_metadata_is_honest():
    result = handle_turn(None, "I need 20 positions.")
    assert result["state"]["active_problem"]["position_count"]["value"] == 20
    assert "does not include position counts" in result["reply"].lower()
    assert result["products"] == []


def test_comparison_does_not_count_missing_fields_as_matches(monkeypatch):
    def fake_find(item_number):
        base = {
            "item_number": item_number,
            "pin_type": "Round",
            "material": "C26000",
            "end_type": "Socket",
            "length_in": "0.100",
        }
        if item_number == "A001-002":
            base["material"] = None
            base["length_in"] = "   "
        return base

    monkeypatch.setattr(engine, "_find_product", fake_find)
    result = handle_turn(None, "compare A001-001 and A001-002")
    action = next(a for a in result["actions"] if a["type"] == "comparison")
    assert action["counts"]["matches"] == 2
    assert action["counts"]["unknown"] == 13
    assert "not listed" in result["reply"].lower()
    assert all(r["a"] != "-" and r["b"] != "-" for r in action["rows"])


def test_alternatives_are_labelled_exact_partial_and_approximate(monkeypatch):
    base = {
        "item_number": "A001-000",
        "pin_type": "Round",
        "material": "C26000",
        "end_type": "Socket",
        "feature_type": "None",
        "length_in": "0.100",
        "_length_num": 0.1,
        "source_url": "https://catalog.beadelectronics.com/a001-000",
    }
    records = [
        base,
        dict(base, item_number="A001-001"),
        dict(base, item_number="A001-002", pin_type="Square"),
        dict(base, item_number="A001-003", length_in="0.104", _length_num=0.104),
        dict(base, item_number="A001-004", material="BR"),
    ]
    monkeypatch.setattr(engine, "_load_products", lambda: records)
    result = handle_turn(None, "Show me alternatives to A001-000 in C26000")
    action = next(a for a in result["actions"] if a["type"] == "alternatives_summary")
    assert action["match_counts"]["exact"] == 1
    assert action["match_counts"]["partial"] == 1
    assert action["match_counts"]["approximate"] == 1
    assert set(action["product_match_kinds"].values()) <= {"exact", "partial", "approximate"}
    assert "exact" in result["reply"].lower()
    assert "approximate" in result["reply"].lower()
    assert "incompatible products are excluded" in result["reply"].lower()


def test_alternatives_with_missing_dimension_are_not_exact(monkeypatch):
    base = {
        "item_number": "A001-000",
        "pin_type": "Round",
        "material": "C26000",
        "end_type": "Socket",
        "feature_type": "None",
        "length_in": "0.100",
        "_length_num": 0.1,
        "source_url": "https://catalog.beadelectronics.com/a001-000",
    }
    records = [
        base,
        dict(base, item_number="A001-001"),
        dict(base, item_number="A001-005", length_in=None, _length_num=None),
    ]
    monkeypatch.setattr(engine, "_load_products", lambda: records)
    result = handle_turn(None, "Show me alternatives to A001-000 in C26000")
    action = next(a for a in result["actions"] if a["type"] == "alternatives_summary")
    assert action["match_counts"]["exact"] == 1
    assert action["product_match_kinds"]["A001-005"] == "partial"


def test_commercial_questions_do_not_produce_commitments():
    result = handle_turn(None, "What is the lead time for hollow pins?")
    assert "don't make commercial commitments" in result["reply"].lower()
    assert any(a["type"] == "rfi_prefill" for a in result["actions"])
    state = result["state"]["active_problem"]
    assert any("commercial enquiry captured" in n.lower() for n in state["freeform_notes"])


def test_custom_feasibility_routes_to_rfi():
    result = handle_turn(None, "Can you make a custom pin with 20 positions?")
    assert any(a["type"] == "rfi_prefill" for a in result["actions"])
    assert "commercial commitments" in result["reply"].lower()
    assert result["state"]["active_problem"]["position_count"]["value"] == 20


def test_bare_instead_without_new_family_is_not_a_context_switch():
    r1 = handle_turn(None, "I need a hollow pin")
    sid = r1["session_id"]
    r2 = handle_turn(sid, "Show me medical options instead")
    assert "starting fresh" not in r2["reply"].lower()
    assert r2["state"]["active_problem"]["product_family"]["value"] == "hollow_pin"


def test_raw_user_phrase_is_carried_into_summary():
    result = handle_turn(None, 'I need a pin 0.330" and what is the lead time?')
    assert "as stated:" in result["reply"]
    assert '0.330"' in result["reply"]
