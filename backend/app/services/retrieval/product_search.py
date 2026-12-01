"""Deterministic product search over products.json."""
import json
import math
import re
from functools import lru_cache
from pathlib import Path

from app.config import DATA_DIR

_NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)")

PUBLIC_PRODUCT_FIELDS = (
    "item_number", "pin_type", "material", "end_type", "feature_type",
    "staking_end_type", "contact_end_type", "length_in", "square_in", "diameter_in",
    "feature_width_in", "feature_diameter_in", "staking_diameter_in",
    "contact_diameter_in", "staking_hole_diameter_in", "contact_hole_diameter_in",
    "source_url",
)

FAMILY_URL_PATTERNS = {
    "hollow_pin": ("hollow-contact-pins",),
    "solid_wire_pin": ("square-wire-pins", "round-wire-pins", "solid-wire-pins"),
    "end_to_end_pin": ("end-to-end-pins",),
    "pin_assembly": ("pin-assemblies",),
    "square_end_to_end_pin": ("square-end-to-end-pins",),
    "round_end_to_end_pin": ("round-end-to-end-pins",),
    "square_wire_pin": ("square-wire-pins",),
    "round_wire_pin": ("round-wire-pins",),
}

SEARCHABLE_CONSTRAINT_FIELDS = (
    "item_number", "material", "product_family", "pin_type", "end_type",
    "length", "square", "diameter", "position_count",
)

CATALOG_FIELD_FOR_CONSTRAINT = {
    "item_number": "item_number",
    "material": "material",
    "product_family": "source_url",
    "pin_type": "pin_type",
    "end_type": "end_type",
    "length": "length_in",
    "square": "square_in",
    "diameter": "diameter_in",
    "position_count": "_position_count",
}


def _parse_inches(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = _NUM_RE.search(str(s))
    return float(m.group(1)) if m else None


def _parse_position_count(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    m = re.search(r"\b(\d+)\b", str(value))
    if not m:
        return None
    count = int(m.group(1))
    return count if count >= 1 else None


@lru_cache(maxsize=1)
def _load_products():
    path = DATA_DIR / "products.json"
    if not path.exists():
        raise FileNotFoundError("products.json missing.")
    raw_products = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_products, list):
        raise ValueError("products.json must contain a list of product records.")

    products = []
    for record in raw_products:
        if not isinstance(record, dict):
            continue
        p = {}
        for key, value in record.items():
            if isinstance(value, str):
                value = value.strip()
                if not value:
                    value = None
            p[key] = value
        item_number = p.get("item_number")
        if not isinstance(item_number, str) or not item_number:
            continue
        p["item_number"] = item_number
        p["_length_num"] = _parse_inches(p.get("length_in"))
        p["_square_num"] = _parse_inches(p.get("square_in"))
        p["_diameter_num"] = _parse_inches(p.get("diameter_in"))
        raw_positions = next(
            (p[key] for key in ("position_count", "positions", "number_of_positions") if key in p),
            None,
        )
        p["_position_count"] = _parse_position_count(raw_positions)
        products.append(p)
    return products


def catalog_has_position_counts():
    """True when at least one catalog record carries explicit position metadata."""
    return any(p.get("_position_count") is not None for p in _load_products())


def catalog_field_available(constraint_name):
    """True when the catalogue extract can search the named request constraint."""
    catalog_key = CATALOG_FIELD_FOR_CONSTRAINT.get(constraint_name)
    if catalog_key is None:
        return False
    return any(p.get(catalog_key) not in (None, "") for p in _load_products())


def _ci_match(value, target):
    if target is None:
        return True
    if value is None:
        return False
    return str(target).lower() in str(value).lower()


def _range_match(value, lo, hi):
    if lo is None and hi is None:
        return True
    if value is None:
        return False
    tolerance = 1e-9
    if lo is not None and value < lo - tolerance:
        return False
    if hi is not None and value > hi + tolerance:
        return False
    return True


def _to_float(c):
    if c is None:
        return None
    if isinstance(c, dict):
        v = c.get("value")
    elif hasattr(c, "value"):
        v = c.value
    else:
        v = c
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _family_matches(product_url, family_value):
    if not family_value:
        return True
    if not product_url:
        return False
    patterns = FAMILY_URL_PATTERNS.get(str(family_value))
    if not patterns:
        return False
    if isinstance(patterns, str):
        patterns = (patterns,)
    return any(pat in product_url for pat in patterns)


def search_products(problem, limit=10):
    products = _load_products()
    scored = []

    def cv(name):
        c = getattr(problem, name, None)
        return c.value if c is not None else None

    item_number = cv("item_number")
    material = cv("material")
    pin_type = cv("pin_type")
    end_type = cv("end_type")
    product_family = cv("product_family")

    length_lo = _to_float(getattr(problem, "length_in_min", None))
    length_hi = _to_float(getattr(problem, "length_in_max", None))
    square_lo = _to_float(getattr(problem, "square_in_min", None))
    square_hi = _to_float(getattr(problem, "square_in_max", None))
    dia_lo = _to_float(getattr(problem, "diameter_in_min", None))
    dia_hi = _to_float(getattr(problem, "diameter_in_max", None))
    position_count = _parse_position_count(cv("position_count"))

    family_active = bool(product_family)

    for p in products:
        if item_number and p.get("item_number", "").lower() != str(item_number).lower():
            continue
        if material and not _ci_match(p.get("material"), material):
            continue

        # pin_type filter: skip if product_family is set. The user's
        # natural-language pin_type descriptors (e.g. "Round Wire") rarely
        # match the product data's pin_type values (e.g. "Round"), and the
        # family filter already captures the same intent.
        if pin_type and not family_active:
            product_pt = p.get("pin_type")
            if product_pt is not None:
                if not _ci_match(product_pt, pin_type):
                    continue
            else:
                continue

        if end_type and not _ci_match(p.get("end_type"), end_type):
            continue
        if not _family_matches(p.get("source_url", ""), product_family):
            continue
        if not _range_match(p.get("_length_num"), length_lo, length_hi):
            continue
        if not _range_match(p.get("_square_num"), square_lo, square_hi):
            continue
        if not _range_match(p.get("_diameter_num"), dia_lo, dia_hi):
            continue
        if position_count is not None and p.get("_position_count") != position_count:
            continue

        score = sum([
            1 if item_number else 0,
            1 if material else 0,
            1 if pin_type else 0,
            1 if end_type else 0,
            1 if product_family else 0,
            1 if (length_lo is not None or length_hi is not None) else 0,
            1 if (square_lo is not None or square_hi is not None) else 0,
            1 if (dia_lo is not None or dia_hi is not None) else 0,
            1 if position_count is not None else 0,
        ])

        p_clean = {k: v for k, v in p.items() if not k.startswith("_")}
        scored.append((score, p_clean))

    scored.sort(key=lambda sp: (-sp[0], sp[1].get("item_number", "")))
    return [p for _, p in scored[:limit]]


def total_count():
    return len(_load_products())
