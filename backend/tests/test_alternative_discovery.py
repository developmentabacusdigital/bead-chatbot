"""Regression tests for natural-language alternative discovery."""
import pytest
from fastapi.testclient import TestClient

import app.services.conversation.engine as engine
from app.main import app
from app.services.conversation.engine import handle_turn
from app.services.conversation.intents import classify, is_alternative_request
from app.services.retrieval.product_search import _load_products

client = TestClient(app)

REPRODUCTION_PROMPT = (
    "I'm considering the M060-046 contact pin, but I'd like to explore other similar options "
    "from your catalogue before making a decision. Can you suggest alternative products with "
    "similar material, dimensions and design characteristics? Please explain how closely each "
    "alternative matches the original product and highlight any differences in their "
    "specifications."
)

FIELD_BY_LABEL = {label: field for field, label in engine.ALTERNATIVE_FIELDS}


def _alternatives_action(result):
    return next(
        (a for a in result["actions"] if a.get("type") == "alternatives_summary"), None
    )


def _catalogue_records():
    return {p["item_number"]: p for p in _load_products()}


def test_alternative_phrasing_is_detected_independently_of_intent():
    assert is_alternative_request(REPRODUCTION_PROMPT)
    for phrase in (
        "similar options",
        "other similar products",
        "alternatives to",
        "products like",
        "comparable products",
        "explore other options",
    ):
        assert is_alternative_request("Can you show me " + phrase + " for M060-046?"), phrase

    for question in (
        "What is the swaging process?",
        "What materials does Bead work with?",
        "I need a hollow pin",
        "Compare M060-046 and M060-046B",
    ):
        assert not is_alternative_request(question), question

    # The coarse intent label still reads this prompt as a question; routing no
    # longer depends on it.
    assert classify(REPRODUCTION_PROMPT) == "qa"


def test_reproduction_prompt_returns_real_catalogue_alternatives():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)
    records = _catalogue_records()

    assert action is not None
    assert result["products"]
    assert all(p["item_number"] in records for p in result["products"])
    assert all(p["item_number"] != "M060-046" for p in result["products"])
    assert "M060-046" in result["reply"]

    lowered = result["reply"].lower()
    assert "do not contain a product catalog" not in lowered
    assert "can't suggest alternative products" not in lowered
    assert "how each alternative compares" in lowered
    assert "different:" in lowered
    assert "unavailable specifications" in lowered
    assert "does not prove that no similar part exists" in lowered


@pytest.mark.parametrize("prompt", [
    "Are there other similar products to M060-046?",
    "Can you suggest comparable products to M060-046B?",
    "I'd like to explore other options like W020-431AC",
    "What similar options do you have to M060-046?",
    "Do you have products like M060-046B?",
    "Alternatives to M060-046?",
])
def test_natural_language_alternative_requests_run_the_catalogue_search(prompt):
    result = handle_turn(None, prompt)

    action = _alternatives_action(result)
    assert action is not None
    assert result["products"]
    assert action["match_counts"]["incompatible"] == 0
    assert set(action["product_match_kinds"].values()) <= {"exact", "partial", "approximate"}


def test_each_alternative_explains_shared_fields_differences_and_gaps():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)

    assert action["candidates"]
    for candidate in action["candidates"]:
        assert candidate["match_kind"] in {"exact", "partial", "approximate"}
        assert candidate["shared"] or candidate["different"]
        assert candidate["item_number"] in {
            p["item_number"] for p in result["products"]
        }

    # Missing values are reported, never filled in with guesses.
    assert "not listed for this item" in result["reply"].lower() or all(
        not c["not_listed"] for c in action["candidates"]
    )
    assert "mounting options are not present in the catalogue extract" in result["reply"].lower()


def test_alternative_differences_only_use_published_catalogue_values():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)
    records = _catalogue_records()
    base = records["M060-046"]

    labels = sorted(FIELD_BY_LABEL, key=len, reverse=True)
    for candidate in action["candidates"]:
        record = records[candidate["item_number"]]
        for entry in candidate["different"]:
            label = next(l for l in labels if entry.startswith(l + " "))
            field = FIELD_BY_LABEL[label]
            assert str(record[field]).strip() in entry
            assert str(base[field]).strip() in entry


def test_alternative_search_reuses_the_product_from_conversation_state():
    first = handle_turn(None, "Tell me about M060-046")
    second = handle_turn(first["session_id"], "Any similar options?")

    action = _alternatives_action(second)
    assert action is not None
    assert second["products"]
    assert all(p["item_number"] != "M060-046" for p in second["products"])
    assert first["state"]["active_problem"]["item_number"]["value"] == "M060-046"


def test_frontend_generated_alternative_suggestion_runs_the_same_workflow():
    discovery = handle_turn(None, "I need a hollow pin")
    suggestion = next(s for s in discovery["suggestions"] if "alternatives" in s.lower())

    result = handle_turn(discovery["session_id"], suggestion)

    action = _alternatives_action(result)
    assert action is not None
    assert result["products"]
    assert suggestion in discovery["suggestions"]
    assert all(p["item_number"] != "L093-001" for p in result["products"])


def test_alternative_workflow_suggests_follow_up_actions():
    result = handle_turn(None, REPRODUCTION_PROMPT)

    assert any(s.lower().startswith("compare ") for s in result["suggestions"])
    assert any("alternatives" in s.lower() or "products like" in s.lower()
               for s in result["suggestions"])
    assert any("rfi" in s.lower() for s in result["suggestions"])


def test_no_candidate_alternative_report_is_limited_to_catalogue_evidence(monkeypatch):
    records = [
        {"item_number": "A001-000", "material": "BR", "pin_type": "Round"},
        {"item_number": "A001-001", "material": "BR", "pin_type": "Round"},
    ]
    monkeypatch.setattr(engine, "_load_products", lambda: records)

    result = handle_turn(None, "Are there similar alternatives to A001-000 in C26000?")

    lowered = result["reply"].lower()
    assert result["products"] == []
    assert "couldn't find compatible alternatives" in lowered
    assert "not offering approximate matches" in lowered
    assert "not a statement that bead has no similar product" in lowered
    action = next(a for a in result["actions"] if a["type"] == "rfi_prefill")
    assert action["unavailable_specs"]


def test_unknown_identifier_is_reported_not_substituted():
    result = handle_turn(None, "Show me alternatives to M999-999")

    assert result["products"] == []
    assert _alternatives_action(result) is None
    assert "M999-999" in result["reply"]
    assert "not substituted" in result["reply"]
    assert "no similar" not in result["reply"].lower()


def test_api_returns_alternatives_payload_for_reproduction_prompt():
    response = client.post("/api/chat", json={"message": REPRODUCTION_PROMPT})

    assert response.status_code == 200
    data = response.json()
    assert data["products"]
    action = next(a for a in data["actions"] if a["type"] == "alternatives_summary")
    assert action["candidates"]
    assert action["compatibility_basis"]
    assert data["intent"] == "qa"


# --- relevance policy, ranking and payload consistency ---------------------


def test_relevance_policy_separates_candidates_from_incidental_overlaps():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    counts = _alternatives_action(result)["match_counts"]
    records = _catalogue_records()

    # Every record is accounted for exactly once.
    assert counts["considered"] + counts["weak"] + counts["incompatible"] == len(records) - 1
    assert counts["considered"] == counts["exact"] + counts["partial"] + counts["approximate"]
    # Records sharing no design-defining attribute are not counted as partial matches.
    assert counts["weak"] > 0
    assert counts["partial"] < len(records) - 1


def test_match_kind_marks_design_unrelated_records_weak():
    from app.services.conversation.state import get_or_create

    hc = engine._active_hard_constraints(get_or_create(None).active_problem)
    base = {"item_number": "A001-000", "pin_type": "Hollow", "material": "BR"}
    unrelated = {
        "item_number": "A001-009", "pin_type": "Square", "material": "C26000",
        "contact_hole_diameter_in": "0.035 in",
    }
    related = {"item_number": "A001-010", "pin_type": "Hollow", "material": "C26000"}

    assert engine._match_kind(unrelated, base, hc) == "weak"
    assert engine._match_kind(related, base, hc) == "partial"


def test_approximate_requires_every_published_dimension_within_tolerance():
    from app.services.conversation.state import get_or_create

    hc = engine._active_hard_constraints(get_or_create(None).active_problem)
    base = {
        "item_number": "A001-000", "material": "C26000", "pin_type": "Round",
        "length_in": "0.375 in", "_length_num": 0.375,
        "diameter_in": "0.061 in", "_diameter_num": 0.061,
        "contact_hole_diameter_in": "0.035 in",
    }

    near = dict(base, item_number="A001-001", contact_hole_diameter_in="0.036 in")
    far = dict(base, item_number="A001-002", contact_hole_diameter_in="0.020 in")

    assert engine._match_kind(near, base, hc) == "approximate"
    # A 43% contact-hole difference is not an approximate match.
    assert engine._match_kind(far, base, hc) == "partial"


def test_returned_alternatives_are_the_highest_ranked_candidates():
    from app.services.conversation.state import get_or_create

    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)
    assert action["constraints"] == []

    base = _catalogue_records()["M060-046"]
    hc = engine._active_hard_constraints(get_or_create(None).active_problem)
    tier = {"exact": 0, "approximate": 1, "partial": 2}
    expected = []
    for product in _load_products():
        if product["item_number"] == base["item_number"]:
            continue
        if not engine._satisfies_hard_constraints(product, hc):
            continue
        kind = engine._match_kind(product, base, hc)
        if kind == "weak":
            continue
        score = sum(
            weight
            for field, weight in engine.ALTERNATIVE_SCORE_WEIGHTS.items()
            if engine._known(product.get(field)) and engine._known(base.get(field))
            and str(product[field]).strip().lower() == str(base[field]).strip().lower()
        )
        expected.append((tier[kind], -score, product["item_number"]))
    expected.sort()

    assert [p["item_number"] for p in result["products"]] == [row[2] for row in expected[:5]]


def test_alternative_wording_never_claims_compatibility_from_shared_attributes():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)
    lowered = result["reply"].lower()

    assert action["compatibility"] == "unconfirmed"
    assert "compatibility is not established" in action["compatibility_basis"].lower()
    assert "compatible alternatives" not in lowered
    assert "closest catalogue matches" in lowered
    assert "share published characteristics only" in lowered
    assert "sharing published characteristics does not establish compatibility" in lowered


def test_specification_match_wording_requires_full_published_agreement(monkeypatch):
    base = {
        "item_number": "A001-000", "pin_type": "Round", "material": "C26000",
        "end_type": "Socket", "feature_type": "None", "length_in": "0.100 in",
        "_length_num": 0.1,
    }
    records = [base, dict(base, item_number="A001-001")]
    monkeypatch.setattr(engine, "_load_products", lambda: records)

    result = handle_turn(None, "Show me alternatives to A001-000")
    action = _alternatives_action(result)

    assert action["compatibility"] == "published_specification_match"
    assert "closest published specifications" in result["reply"]
    assert "share published characteristics only" not in result["reply"]
    assert "These labels describe published catalogue data only" in result["reply"]


def test_missing_values_are_listed_and_not_treated_as_differences(monkeypatch):
    base = {
        "item_number": "A001-000", "pin_type": "Round", "material": "C26000",
        "length_in": "0.100 in", "_length_num": 0.1,
    }
    records = [base, dict(base, item_number="A001-001", length_in=None, _length_num=None)]
    monkeypatch.setattr(engine, "_load_products", lambda: records)

    result = handle_turn(None, "Show me alternatives to A001-000")
    candidate = _alternatives_action(result)["candidates"][0]

    assert candidate["not_listed"] == ["length"]
    assert candidate["different"] == []
    assert "Not listed for this item (not compared): length" in result["reply"]
    assert "values under Different were compared and differ" in result["reply"]


def test_reply_cards_action_payload_and_api_response_agree():
    result = handle_turn(None, REPRODUCTION_PROMPT)
    action = _alternatives_action(result)
    products = [p["item_number"] for p in result["products"]]
    candidates = [c["item_number"] for c in action["candidates"]]

    assert products == candidates
    assert list(action["product_match_kinds"]) == products
    for product in result["products"]:
        card = next(
            line for line in result["reply"].splitlines()
            if line.startswith("  - " + product["item_number"])
        )
        assert product["material"] in card
        if product.get("length_in"):
            assert product["length_in"] in card
    assert any(products[0] in suggestion for suggestion in result["suggestions"])

    api = client.post("/api/chat", json={"message": REPRODUCTION_PROMPT}).json()
    assert api["reply"] == result["reply"]
    assert [p["item_number"] for p in api["products"]] == products
    assert api["suggestions"] == result["suggestions"]
    api_action = next(a for a in api["actions"] if a["type"] == "alternatives_summary")
    assert api_action["candidates"] == action["candidates"]
    assert api_action["match_counts"] == action["match_counts"]
