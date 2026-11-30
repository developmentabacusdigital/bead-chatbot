import json

from app.services.conversation.state import Constraint, ProblemState
from app.services.retrieval import product_search
from app.services.retrieval.product_search import (
    catalog_has_position_counts, search_products, _parse_position_count, _to_float,
)


def test_to_float_unwraps_constraint_and_dict():
    assert _to_float(Constraint(value=0.010)) == 0.010
    assert _to_float({"value": "0.330"}) == 0.330
    assert _to_float(0.5) == 0.5
    assert _to_float(None) is None
    assert _to_float(True) is None
    assert _to_float("not-a-number") is None


def test_diameter_filter_excludes_missing_dimensions():
    p = ProblemState()
    p.set("diameter_in_min", 0.010)
    p.set("diameter_in_max", 0.010)
    results = search_products(p, limit=20)
    assert len(results) > 0
    for item in results:
        assert item.get("diameter_in") is not None
        assert "0.010" in str(item["diameter_in"])


def test_length_filter_matches_valid_catalogue_product():
    p = ProblemState()
    p.set("length_in_min", 0.330)
    p.set("length_in_max", 0.330)
    results = search_products(p, limit=20)
    assert len(results) > 0
    item_nums = {r["item_number"] for r in results}
    assert "W018-584AC" in item_nums
    for item in results:
        assert item.get("length_in") is not None


def test_impossible_diameter_returns_empty():
    p = ProblemState()
    p.set("diameter_in_min", 5.0)
    p.set("diameter_in_max", 5.0)
    assert search_products(p, limit=10) == []


def test_impossible_length_returns_empty():
    p = ProblemState()
    p.set("length_in_min", 99.0)
    p.set("length_in_max", 99.0)
    assert search_products(p, limit=10) == []


def test_position_count_filter_does_not_ignore_missing_catalog_metadata():
    assert _parse_position_count("20 positions") == 20
    assert _parse_position_count(0) is None
    assert catalog_has_position_counts() is False

    p = ProblemState()
    p.set("position_count", 20)
    assert search_products(p, limit=10) == []


def test_part_number_and_family_and_material_search():
    p_item = ProblemState()
    p_item.set("item_number", "W018-584AC")
    res_item = search_products(p_item, limit=5)
    assert len(res_item) == 1
    assert res_item[0]["item_number"] == "W018-584AC"

    p_fam = ProblemState()
    p_fam.set("product_family", "solid_wire_pin")
    p_fam.set("material", "C26000")
    res_fam = search_products(p_fam, limit=10)
    assert len(res_fam) > 0
    for r in res_fam:
        assert any(
            pattern in r.get("source_url", "")
            for pattern in ("square-wire-pins", "round-wire-pins", "solid-wire-pins")
        )
        assert "C26000" in str(r.get("material", ""))

    p_hollow = ProblemState()
    p_hollow.set("product_family", "hollow_pin")
    res_hollow = search_products(p_hollow, limit=10)
    assert len(res_hollow) > 0
    for r in res_hollow:
        assert "hollow-contact-pins" in r.get("source_url", "")


def test_unknown_family_fails_closed():
    p = ProblemState()
    p.set("product_family", "not_a_real_family")
    assert search_products(p, limit=10) == []


def test_malformed_and_blank_catalog_records_are_skipped(monkeypatch, tmp_path):
    records = [
        {"item_number": "A001-001", "material": "C26000", "length_in": "  0.100  ", "source_url": None},
        {"item_number": "   ", "material": "C26000"},
        {"material": "C26000"},
        "not-a-record",
    ]
    (tmp_path / "products.json").write_text(json.dumps(records), encoding="utf-8")
    monkeypatch.setattr(product_search, "DATA_DIR", tmp_path)
    product_search._load_products.cache_clear()
    try:
        assert product_search.total_count() == 1
        p = ProblemState()
        p.set("item_number", "A001-001")
        results = search_products(p, limit=10)
        assert len(results) == 1
        assert results[0]["length_in"] == "0.100"
        assert results[0]["source_url"] is None
        assert not any(k.startswith("_") for k in results[0])
    finally:
        product_search._load_products.cache_clear()
