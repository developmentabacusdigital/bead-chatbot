from app.services.conversation import engine
from app.services.conversation.engine import handle_turn
from app.services.conversation.intents import classify
from app.services.retrieval.product_search import _load_products, _parse_inches

REPRODUCTION_PROMPT = (
    "I'm looking for a contact pin made of brass, around 1.5 mm in diameter, "
    "with a length of approximately 10 mm. It will be used in an electrical connector. "
    "Can you help me find suitable products from your catalogue?"
)


def _catalogue_by_item():
    return {p["item_number"]: p for p in _load_products()}


def _assert_grounded(products):
    catalogue = _catalogue_by_item()
    assert products
    for product in products:
        record = catalogue[product["item_number"]]
        for field in ("material", "length_in", "diameter_in", "pin_type", "end_type"):
            if product.get(field) is not None:
                assert product[field] == record.get(field)


def _constraint(result, name):
    return result["state"]["active_problem"][name]


def test_natural_language_discovery_searches_catalogue_before_escalation(monkeypatch):
    assert classify(REPRODUCTION_PROMPT) == "discover"

    search_calls = []
    real_search = engine.search_products

    def counted_search(problem, limit=10):
        search_calls.append((problem, limit))
        return real_search(problem, limit=limit)

    monkeypatch.setattr(engine, "search_products", counted_search)
    result = handle_turn(None, REPRODUCTION_PROMPT)

    assert search_calls

    assert result["intent"] == "discover"
    assert result["products"]
    _assert_grounded(result["products"])

    action = next(a for a in result["actions"] if a["type"] == "product_matches")
    assert action["match_type"] == "exact"
    assert action["matched_constraints"] == ["material", "length", "diameter"]
    assert action["relaxed_constraints"] == []
    assert action["catalogue_fields"]["diameter"] == "diameter_in"

    state = result["state"]["active_problem"]
    assert state["material"]["value"] == "BR"
    assert state["material"]["raw_value"] == "brass"
    assert state["length_in_min"]["qualifier"] == "approximate"
    assert state["diameter_in_min"]["qualifier"] == "approximate"

    lo = state["length_in_min"]["value"]
    hi = state["length_in_max"]["value"]
    dia_lo = state["diameter_in_min"]["value"]
    dia_hi = state["diameter_in_max"]["value"]
    for product in result["products"]:
        assert lo <= _parse_inches(product["length_in"]) <= hi
        assert dia_lo <= _parse_inches(product["diameter_in"]) <= dia_hi
        assert product["material"] == "BR"

    assert "mapped to catalogue material code" in result["reply"]
    assert "Match categories: exact" in result["reply"]
    assert "Unavailable specifications" in result["reply"]
    assert "electrical connector" in result["reply"].lower()
    assert "To narrow this down" in result["reply"]
    assert "don't have that specific information" not in result["reply"].lower()
    assert not any(a["type"] == "rfi_prefill" for a in result["actions"])


def test_discovery_reports_unsupported_application_but_uses_supported_specs():
    prompt = (
        "I'm looking for a brass contact pin for an electrical connector. "
        "It should be approximately 10 mm long. Can you find options?"
    )

    result = handle_turn(None, prompt)

    assert result["intent"] == "discover"
    assert result["products"]
    _assert_grounded(result["products"])

    action = next(a for a in result["actions"] if a["type"] == "product_matches")
    assert action["matched_constraints"] == ["material", "length"]
    assert "application" not in action["matched_constraints"]
    assert any("no application field" in item for item in action["unavailable_specs"])

    state = result["state"]["active_problem"]
    lo = state["length_in_min"]["value"]
    hi = state["length_in_max"]["value"]
    for product in result["products"]:
        assert product["material"] == "BR"
        assert lo <= _parse_inches(product["length_in"]) <= hi

    assert "Unavailable specifications" in result["reply"]
    assert "no application field" in result["reply"]


def test_no_exact_match_falls_back_to_partial_matches():
    prompt = (
        "I'm looking for a brass pin with a diameter of 0.254 mm and a length of "
        "approximately 10 mm. Do you have any?"
    )

    result = handle_turn(None, prompt)

    assert result["intent"] == "discover"
    assert result["products"]
    _assert_grounded(result["products"])

    action = next(a for a in result["actions"] if a["type"] == "product_matches")
    assert action["match_type"] == "partial"
    assert "diameter" in action["relaxed_constraints"]
    assert set(action["matched_constraints"]) == {"material", "length"}

    state = result["state"]["active_problem"]
    lo = state["length_in_min"]["value"]
    hi = state["length_in_max"]["value"]
    for product in result["products"]:
        assert product["material"] == "BR"
        assert lo <= _parse_inches(product["length_in"]) <= hi

    assert "partial catalogue matches" in result["reply"].lower()
    assert "I relaxed" in result["reply"]
    assert "Match categories: exact 0, partial" in result["reply"]


def test_no_useful_catalogue_match_explains_limits_and_offers_rfi():
    prompt = (
        "I'm looking for a C99999 contact pin with a diameter of 5 mm and a length of "
        "99 mm for an electrical connector. Can you help?"
    )

    result = handle_turn(None, prompt)

    assert result["intent"] == "discover"
    assert result["products"] == []
    assert _constraint(result, "material")["value"] == "C99999"
    assert _constraint(result, "application")["value"] == "connector"

    action = next(a for a in result["actions"] if a["type"] == "rfi_prefill")
    assert "application" in " ".join(action["unavailable_specs"])
    assert "material" in action["searchable_requirements_checked"]
    assert "diameter" in action["searchable_requirements_checked"]

    assert "couldn't establish a useful catalogue match" in result["reply"].lower()
    assert "Missing catalogue data does not prove" in result["reply"]
    assert "Unavailable specifications" in result["reply"]
    assert "prepare an RFI" in result["reply"]


def test_missing_pin_family_requires_focused_clarification():
    prompt = "I'm looking for a brass contact pin for an electrical connector."

    result = handle_turn(None, prompt)

    assert result["products"]
    _assert_grounded(result["products"])
    assert "To narrow this down: What type of pin" in result["reply"]
    assert "product_family" in result["state"]["questions_asked"]


def test_genuine_custom_requirement_routes_to_rfi():
    prompt = "Can you make a custom contact pin with 20 positions for an automotive connector?"

    result = handle_turn(None, prompt)

    assert any(a["type"] == "rfi_prefill" for a in result["actions"])
    assert not any(a["type"] == "product_matches" for a in result["actions"])
    assert "commercial commitments" in result["reply"].lower()
    assert _constraint(result, "position_count")["value"] == 20


def test_technical_qa_behaviour_is_unchanged():
    result = handle_turn(None, "What is the swaging process?")

    assert result["intent"] == "qa"
    assert result["products"] == []
    assert not any(a["type"] == "product_matches" for a in result["actions"])
