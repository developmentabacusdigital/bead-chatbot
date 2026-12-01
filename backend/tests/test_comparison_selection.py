"""Regression tests for explicit vs automatic comparison product selection."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.catalog_codes import find_references
from app.services.conversation.engine import handle_turn
from app.services.conversation.intents import classify

client = TestClient(app)


def _comparison(result):
    return next(a for a in result["actions"] if a.get("type") == "comparison")


def test_reference_scan_does_not_swallow_the_word_after_a_code():
    references = find_references("Compare M060-046 and M060-046B")
    assert [r.item_number for r in references] == ["M060-046", "M060-046B"]


def test_spaced_catalogue_suffix_is_still_recognised():
    references = find_references("Please quote W020-678 AC")
    assert [r.item_number for r in references] == ["W020-678 AC"]


def test_explicit_two_product_comparison_preserves_both_identifiers():
    result = handle_turn(None, "Compare M060-046 and M060-046B")
    action = _comparison(result)

    assert action["a"]["item_number"] == "M060-046"
    assert action["b"]["item_number"] == "M060-046B"
    assert action["auto_selected"] is False
    assert "Comparing M060-046 and M060-046B" in result["reply"]
    assert "M062-247P" not in result["reply"]


@pytest.mark.parametrize("separator", ["and", "vs", "with"])
def test_prose_between_two_codes_does_not_change_the_compared_pair(separator):
    result = handle_turn(None, "Compare M060-046 " + separator + " M060-046B")
    action = _comparison(result)

    assert [action["a"]["item_number"], action["b"]["item_number"]] == ["M060-046", "M060-046B"]
    assert action["auto_selected"] is False


def test_frontend_generated_comparison_action_compares_exactly_its_products():
    discovery = handle_turn(None, "I need a hollow pin")
    suggestion = next(s for s in discovery["suggestions"] if s.lower().startswith("compare "))
    first, second = suggestion.replace("Compare ", "").split(" and ")

    assert classify(suggestion) == "compare"

    clicked = handle_turn(discovery["session_id"], suggestion)
    action = _comparison(clicked)

    assert [action["a"]["item_number"], action["b"]["item_number"]] == [first, second]
    assert action["auto_selected"] is False


def test_api_comparison_with_client_held_state_keeps_requested_products():
    first = client.post("/api/chat", json={"message": "Tell me about M060-046"}).json()
    second = client.post("/api/chat", json={
        "session_id": first["session_id"],
        "state": first["state"],
        "message": "Compare M060-046 and M060-046B",
    }).json()

    action = _comparison(second)
    assert [action["a"]["item_number"], action["b"]["item_number"]] == ["M060-046", "M060-046B"]
    assert action["auto_selected"] is False


def test_missing_second_product_still_uses_an_automatic_candidate():
    result = handle_turn(None, "Compare M060-046 with another product")
    action = _comparison(result)

    assert action["a"]["item_number"] == "M060-046"
    assert action["auto_selected"] is True
    assert action["b"]["item_number"] != "M060-046"


def test_invalid_explicit_identifier_is_reported_without_substitution():
    result = handle_turn(None, "Compare M060-046 and M999-999")

    assert result["products"] == []
    assert not any(a.get("type") == "comparison" for a in result["actions"])
    assert "M999-999" in result["reply"]
    assert "M060-046B" not in result["reply"]
    assert "not substituted" in result["reply"].lower()
