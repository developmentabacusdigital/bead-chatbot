import pytest

from app.services.conversation.constraints import (
    extract_into_state,
    extract_length_range,
    extract_length_with_provenance,
    extract_position_count,
    extract_diameter_with_provenance,
    extract_product_family,
    extract_volume,
)
from app.services.conversation.state import ProblemState


@pytest.mark.parametrize(
    "text,expected_in,expected_unit",
    [
        ("I need a pin 0.5 mm", round(0.5 / 25.4, 6), "mm"),
        ("I need a pin 0.5 mm long", round(0.5 / 25.4, 6), "mm"),
        ("I need a pin 0.5 inches long", 0.5, "in"),
        ("I need a pin with a length of 0.330 in", 0.330, "in"),
        ("0.330 in long", 0.330, "in"),
        ("length: 0.330 inches", 0.330, "in"),
        ("length is 1.25 millimeters", round(1.25 / 25.4, 6), "mm"),
        ("I need a pin 0.5 mm length", round(0.5 / 25.4, 6), "mm"),
    ],
)
def test_length_extraction_and_unit_conversion(text, expected_in, expected_unit):
    prov = extract_length_with_provenance(text)
    assert prov is not None
    assert prov["min"] == pytest.approx(expected_in, rel=1e-5)
    assert prov["max"] == pytest.approx(expected_in, rel=1e-5)
    assert prov["unit"] == expected_unit


def test_pitch_and_diameter_not_extracted_as_length():
    assert extract_length_range("I need a 2.54 mm pitch.") is None
    assert extract_length_range("Show me pins with diameter of 0.010 in") is None


def test_unitless_length_does_not_invent_unit():
    prov = extract_length_with_provenance("length of 0.330")
    assert prov is not None
    assert prov["min"] == 0.330
    assert prov["unit"] is None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("I need 10,000 pieces of W018-584AC", 10000),
        ("Please quote 5000 units", 5000),
        ("quantity 2000", 2000),
        ("I need 500 pieces", 500),
    ],
)
def test_volume_positive_cases(text, expected):
    assert extract_volume(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I need a pin with a length of 0.330 in.",
        "I need a pin 0.5 mm long.",
        "I need a 2.54 mm pitch.",
        "I need 20 positions.",
        "I need a 20-position connector.",
        "Tell me about W018-584AC",
    ],
)
def test_volume_negative_cases(text):
    assert extract_volume(text) is None


def test_position_count_extracted_separately_from_volume():
    state = ProblemState()
    newly = extract_into_state("I need a 20-position connector.", state)
    assert newly.get("position_count") == 20
    assert state.position_count.value == 20
    assert state.volume is None
    assert extract_position_count("20 positions.") == 20


def test_length_bounds_and_ranges_convert_consistently():
    lower = extract_length_with_provenance("I need a pin over 10 mm long")
    assert lower["min"] == pytest.approx(round(10 / 25.4, 6))
    assert lower["max"] is None

    upper = extract_length_with_provenance("I need a pin under 0.5 in")
    assert upper["min"] is None
    assert upper["max"] == pytest.approx(0.5)

    between = extract_length_range("between 0.2 mm and 0.5 mm")
    assert between[0] == pytest.approx(round(0.2 / 25.4, 6))
    assert between[1] == pytest.approx(round(0.5 / 25.4, 6))


def test_diameter_in_millimetres_converts_to_inches():
    prov = extract_diameter_with_provenance("diameter of 0.254 mm")
    assert prov["unit"] == "mm"
    assert prov["min"] == pytest.approx(0.01, rel=1e-4)


def test_tubular_pin_maps_to_hollow_pin():
    assert extract_product_family("Actually, I need a tubular pin instead.") == "hollow_pin"


@pytest.mark.parametrize(
    "text,expected_in,unit,qualifier",
    [
        ("I need a pin 0.330\"", 0.330, "in", None),
        ("I need a pin half a millimetre long", round(0.5 / 25.4, 6), "mm", None),
        ("I need a pin exactly 0.5 in long", 0.5, "in", "exact"),
    ],
)
def test_length_quote_half_and_exact_forms(text, expected_in, unit, qualifier):
    prov = extract_length_with_provenance(text)
    assert prov is not None
    assert prov["min"] == pytest.approx(expected_in, rel=1e-5)
    assert prov["max"] == pytest.approx(expected_in, rel=1e-5)
    assert prov["unit"] == unit
    assert prov.get("qualifier") == qualifier


def test_approximate_length_uses_tolerance_band():
    prov = extract_length_with_provenance("I need a pin about 10 mm long")
    assert prov is not None
    assert prov["qualifier"] == "approximate"
    assert prov["min"] == pytest.approx(9 / 25.4, rel=1e-5)
    assert prov["max"] == pytest.approx(11 / 25.4, rel=1e-5)


def test_mixed_unit_range_converts_in_one_system():
    prov = extract_length_with_provenance("between 5 mm and 0.5 in")
    assert prov is not None
    assert prov["min"] == pytest.approx(5 / 25.4, rel=1e-5)
    assert prov["max"] == pytest.approx(0.5, rel=1e-5)


def test_length_prefixed_pitch_is_not_a_length():
    assert extract_length_with_provenance("length: 2.54 mm pitch") is None
    assert extract_length_with_provenance("about 2.54 mm pitch") is None


def test_source_phrase_is_retained_in_requirement_summary():
    problem = ProblemState()
    extract_into_state("I need a pin 0.330\" long", problem)
    assert problem.length_in_min.raw_value.startswith('0.330"')
