"""Regex-based constraint extraction. No LLM."""
import re

from app.services.catalog_codes import extract_item_number as extract_catalogue_item_number, strip_references

MM_PER_INCH = 25.4


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _normalize_unit(unit_str):
    if not unit_str:
        return None
    u = unit_str.strip().lower()
    if u in ("mm", "millimeter", "millimeters", "millimetre", "millimetres"):
        return "mm"
    if u in ("in", "inch", "inches", '"'):
        return "in"
    return None


def _to_inches(value, unit):
    if value is None:
        return None
    if unit == "mm":
        return round(value / MM_PER_INCH, 6)
    return value


def _qualifier(raw_value):
    raw = (raw_value or "").lower()
    if raw == "exactly":
        return "exact"
    if raw:
        return "approximate"
    return None


def _measurement_range(value, unit, raw_value):
    inc = _to_inches(value, unit)
    if inc is None or inc <= 0:
        return None, None, None
    qualifier = _qualifier(raw_value)
    if qualifier == "approximate":
        return round(inc * 0.9, 6), round(inc * 1.1, 6), qualifier
    return inc, inc, qualifier


# Item number pattern — used to strip item numbers from text before
# volume extraction (so "W016-129" doesn't produce volume=129)
_ITEM_NUMBER_RE = re.compile(r"\b[A-Z]\d{3}-\d{3,4}[A-Z]{0,3}\b")

_UNIT_PAT = r"(mm|millimeters?|millimetres?|in|inch|inches|\")"
_NUM_PAT = r"(\d+(?:\.\d+)?)"
_UNIT_END = r"(?!\w)"
_QUALIFIER_PAT = r"(?:exactly|approximately|about|roughly|around|~)"

MATERIAL_ALIASES = {
    "yellow brass": "BR",
    "brass": "BR",
}


def extract_item_number(text):
    return extract_catalogue_item_number(text)


def extract_product_family(text):
    t = text.lower()

    if "square end" in t or "square-end" in t or ("square" in t and "tandem" in t):
        return "square_end_to_end_pin"
    if "square wire" in t or "square-wire" in t:
        return "square_wire_pin"

    if "round end" in t or "round-end" in t or ("round" in t and "tandem" in t):
        return "round_end_to_end_pin"
    if "round wire" in t or "round-wire" in t:
        return "round_wire_pin"

    if "end to end" in t or "end-to-end" in t or "tandem" in t:
        return "end_to_end_pin"

    if "solid wire" in t or "solid-wire" in t:
        return "solid_wire_pin"

    if "hollow" in t or "tubular" in t:
        return "hollow_pin"

    if "pin assembly" in t or "pin assemblies" in t or ("assembly" in t and "pin" in t):
        return "pin_assembly"

    return None


def extract_pin_type(text):
    t = (text or "").lower()
    for cand in ["square tandem", "round tandem", "square wire", "round wire",
                 "square end", "round end", "square", "round", "hollow"]:
        if re.search(r"\b" + re.escape(cand) + r"\b", t):
            return cand.title()
    return None


_APPLICATION_ALIASES = [
    ("electrical connector", "connector"),
    ("medical", "medical"), ("automotive", "automotive"),
    ("car", "automotive"), ("vehicle", "automotive"),
    ("aerospace", "aerospace"), ("defense", "aerospace"),
    ("industrial connector", "industrial_connector"),
    ("industrial", "industrial"),
    ("pcb", "pcb"), ("board", "pcb"), ("overmold", "overmolded"),
    ("deutsch", "deutsch_compatible"), ("connector", "connector"),
    ("hvac", "hvac"), ("datacom", "communication"),
    ("communication", "communication"),
]


def extract_application_provenance(text):
    t = (text or "").lower()
    for key, value in _APPLICATION_ALIASES:
        if key in t:
            return {"value": value, "raw": key}
    return None


def extract_application(text):
    provenance = extract_application_provenance(text)
    return provenance["value"] if provenance else None


def extract_mounting(text):
    t = text.lower()
    if "through-hole" in t or "through hole" in t or "throughhole" in t:
        return "through_hole"
    if "smd" in t or "surface mount" in t or "smt" in t:
        return "smd"
    if "press fit" in t or "press-fit" in t:
        return "press_fit"
    return None


def extract_material(text):
    t = (text or "").lower()
    for alias, code in MATERIAL_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", t):
            return code
    m = re.search(r"\b([CK]\d{5})\b", text.upper())
    return m.group(1) if m else None


def extract_material_alias(text):
    """Return (friendly name, catalogue code) for a recognised material alias."""
    t = (text or "").lower()
    for alias, code in MATERIAL_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", t):
            return alias, code
    return None


def extract_position_count(text):
    """Extract connector position count (e.g. '20-position connector', '20 positions')."""
    t = text.lower()
    m = re.search(r"\b(\d+)\s*[-\s]?(?:positions?|pos)\b", t)
    if m:
        try:
            v = int(m.group(1))
            if v >= 1:
                return v
        except ValueError:
            return None
    m = re.search(r"\b(\d+)\s*[-\s]?pin\s+connector\b", t)
    if m:
        try:
            v = int(m.group(1))
            if v >= 1:
                return v
        except ValueError:
            return None
    return None


_NON_LENGTH_CONTEXT_BEFORE = re.compile(
    r"(?:diameter|dia\.?|pitch|square|sq\.?|width|thickness)\s*(?:of|is|:|=)?\s*$"
)
_NON_LENGTH_CONTEXT_AFTER = re.compile(
    r"^\s*(?:(?:in|of)\s+)?(?:diameter|dia\.?|pitch|square|sq\.?|width|thickness)\b"
)


def extract_length_with_provenance(text):
    """Extract length range in canonical inches, with unit and raw provenance."""
    t = strip_references(text).lower()

    # Spoken half-measurements: "half a millimetre", "half an inch".
    m = re.search(rf"\b(?:half\s+(?:a|an)?\s*|a\s+half\s+){_UNIT_PAT}{_UNIT_END}", t)
    if m:
        unit = _normalize_unit(m.group(1))
        inc = _to_inches(0.5, unit)
        return {"min": inc, "max": inc, "unit": unit, "raw": m.group(0).strip()}

    # Qualified exact/approximate measurements.
    for m in re.finditer(
        rf"\b(?P<qual>{_QUALIFIER_PAT})\s*{_NUM_PAT}\s*{_UNIT_PAT}{_UNIT_END}",
        t,
    ):
        before = t[:m.start()]
        after = t[m.end():]
        if _NON_LENGTH_CONTEXT_BEFORE.search(before) or _NON_LENGTH_CONTEXT_AFTER.search(after):
            continue
        v = _num(m.group(2))
        unit = _normalize_unit(m.group(3))
        lo, hi, qualifier = _measurement_range(v, unit, m.group(1))
        if lo is not None:
            return {
                "min": lo,
                "max": hi,
                "unit": unit,
                "raw": m.group(0).strip(),
                "qualifier": qualifier,
            }

    # 1. Range: "between X [unit] and Y [unit]"
    m = re.search(
        rf"\bbetween\s+{_NUM_PAT}\s*{_UNIT_PAT}?\s+and\s+{_NUM_PAT}\s*{_UNIT_PAT}{_UNIT_END}",
        t,
    )
    if m:
        v1 = _num(m.group(1))
        u1 = _normalize_unit(m.group(2))
        v2 = _num(m.group(3))
        u2 = _normalize_unit(m.group(4))
        unit = u2 or u1
        if v1 is not None and v2 is not None:
            lo = _to_inches(v1, u1 or unit)
            hi = _to_inches(v2, u2 or unit)
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
            return {
                "min": lo,
                "max": hi,
                "unit": unit,
                "raw": m.group(0).strip(),
            }

    # 2. Upper bound: "under / less than / below X [unit]"
    m = re.search(rf"\b(?:under|less than|below)\s+{_NUM_PAT}\s*{_UNIT_PAT}?{_UNIT_END}", t)
    if m:
        before = t[:m.start()]
        after = t[m.end():]
        if not _NON_LENGTH_CONTEXT_BEFORE.search(before) and not _NON_LENGTH_CONTEXT_AFTER.search(after):
            v = _num(m.group(1))
            unit = _normalize_unit(m.group(2))
            if v is not None:
                return {"min": None, "max": _to_inches(v, unit), "unit": unit, "raw": m.group(0).strip()}

    # 3. Lower bound: "over / more than / greater than / above X [unit]"
    m = re.search(rf"\b(?:over|more than|greater than|above)\s+{_NUM_PAT}\s*{_UNIT_PAT}?{_UNIT_END}", t)
    if m:
        before = t[:m.start()]
        after = t[m.end():]
        if not _NON_LENGTH_CONTEXT_BEFORE.search(before) and not _NON_LENGTH_CONTEXT_AFTER.search(after):
            v = _num(m.group(1))
            unit = _normalize_unit(m.group(2))
            if v is not None:
                return {"min": _to_inches(v, unit), "max": None, "unit": unit, "raw": m.group(0).strip()}

    # 4. Explicit length prefix: "length of 0.330 in", "length: 0.330 inches", "length is 1.25 millimeters"
    m = re.search(rf"\b(?:length|l)\s*(?:of|is|should be|must be|needs to be|:|=)?\s*{_NUM_PAT}\s*{_UNIT_PAT}?{_UNIT_END}", t)
    if m:
        before = t[:m.start()]
        after = t[m.end():]
        if not _NON_LENGTH_CONTEXT_BEFORE.search(before) and not _NON_LENGTH_CONTEXT_AFTER.search(after):
            v = _num(m.group(1))
            unit = _normalize_unit(m.group(2))
            if v is not None and v > 0:
                inc = _to_inches(v, unit)
                return {"min": inc, "max": inc, "unit": unit, "raw": m.group(0).strip()}

    # 5. Number + unit + length/long: "0.5 mm long", "0.5 inches long", "0.330 in long", "0.5 mm length"
    m = re.search(rf"\b{_NUM_PAT}\s*{_UNIT_PAT}?\s*(?:long|length|l\b)", t)
    if m:
        v = _num(m.group(1))
        unit = _normalize_unit(m.group(2))
        if v is not None and v > 0:
            inc = _to_inches(v, unit)
            return {"min": inc, "max": inc, "unit": unit, "raw": m.group(0).strip()}

    # 6. Standalone number + unit (e.g. "0.5 mm") when NOT in pitch/diameter/square context
    for m in re.finditer(rf"(?<!\w){_NUM_PAT}\s*{_UNIT_PAT}{_UNIT_END}", t):
        before = t[:m.start()]
        after = t[m.end():]
        if _NON_LENGTH_CONTEXT_BEFORE.search(before) or _NON_LENGTH_CONTEXT_AFTER.search(after):
            continue
        v = _num(m.group(1))
        unit = _normalize_unit(m.group(2))
        if v is not None and v > 0:
            inc = _to_inches(v, unit)
            return {"min": inc, "max": inc, "unit": unit, "raw": m.group(0).strip()}

    return None


def extract_length_range(text):
    res = extract_length_with_provenance(text)
    if not res:
        return None
    return (res["min"], res["max"])


def extract_diameter_with_provenance(text):
    """Extract diameter range in canonical inches, with unit and raw provenance."""
    t = strip_references(text).lower()
    if "diameter" not in t and "dia" not in t:
        return None

    patterns = (
        rf"\b(?:diameter|dia\.?)\s*(?:of|is|should be|must be|needs to be|:|=)?\s*(?:(?P<qual>{_QUALIFIER_PAT})\s*)?"
        rf"(?P<num>{_NUM_PAT.strip('()')})\s*(?P<unit>{_UNIT_PAT.strip('()')})?{_UNIT_END}",
        rf"\b(?:(?P<qual>{_QUALIFIER_PAT})\s*)?(?P<num>{_NUM_PAT.strip('()')})\s*"
        rf"(?P<unit>{_UNIT_PAT.strip('()')})?\s*(?:in\s+)?(?:diameter|dia\.?)\b",
    )
    for pattern in patterns:
        m = re.search(pattern, t)
        if not m:
            continue
        lo, hi, qualifier = _measurement_range(
            _num(m.group("num")), _normalize_unit(m.group("unit")), m.group("qual")
        )
        if lo is not None:
            return {
                "min": lo,
                "max": hi,
                "unit": _normalize_unit(m.group("unit")),
                "raw": m.group(0).strip(),
                "qualifier": qualifier,
            }
    return None


def extract_diameter_range(text):
    res = extract_diameter_with_provenance(text)
    if not res:
        return None
    return (res["min"], res["max"])


def extract_volume(text):
    cleaned = strip_references(text).upper()
    cleaned_lower = cleaned.lower().replace(",", "")

    # Strip decimal measurements, unit-bearing dimensions, pitch, and position counts
    # so "0.330 in", "0.5 mm", "2.54 mm pitch", "20 positions" never become volume
    cleaned_lower = re.sub(r"\b\d+\.\d+\b", " ", cleaned_lower)
    cleaned_lower = re.sub(rf"(?<!\w)\d+\s*{_UNIT_PAT}{_UNIT_END}", " ", cleaned_lower)
    cleaned_lower = re.sub(r"\b\d+\s*[-\s]?(?:positions?|pos)\b", " ", cleaned_lower)
    cleaned_lower = re.sub(r"\b(?:pitch)\s*(?:of|is|:)?\s*\d+\b", " ", cleaned_lower)

    # Explicit volume with unit ("10,000 pieces", "5000 units", "need 500 pieces")
    m = re.search(r"\b(\d{2,})\s*(pieces|units|pcs|parts|ea|each)\b", cleaned_lower)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None

    # Explicit quantity/volume keyword ("quantity 2000", "qty: 500")
    m = re.search(r"\b(?:quantity|qty|volume)\s*(?:of|is|:|=)?\s*(\d{2,})\b", cleaned_lower)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None

    # Bare large number fallback — only if there's clear commercial intent
    if any(word in cleaned_lower for word in ["need", "want", "order", "buy", "quote", "rfi", "rfq"]):
        m = re.search(r"\b(\d{3,})\b", cleaned_lower)
        if m:
            try:
                v = int(m.group(1))
                if v >= 100:
                    return v
            except ValueError:
                return None

    return None


def extract_into_state(text, state):
    newly_set = {}
    for field_name, extractor in [
        ("item_number", extract_item_number),
        ("product_family", extract_product_family),
        ("pin_type", extract_pin_type),
        ("application", extract_application),
        ("mounting", extract_mounting),
        ("material", extract_material),
        ("position_count", extract_position_count),
        ("volume", extract_volume),
    ]:
        value = extractor(text)
        if value is not None:
            raw_value = None
            if field_name == "material":
                alias = extract_material_alias(text)
                if alias:
                    raw_value = alias[0]
            elif field_name == "application":
                application = extract_application_provenance(text)
                if application:
                    raw_value = application["raw"]
            state.set(
                field_name,
                value,
                source="user_stated",
                confidence="high",
                raw_value=raw_value,
            )
            newly_set[field_name] = value

    lr = extract_length_with_provenance(text)
    if lr:
        lo, hi = lr["min"], lr["max"]
        if lo is not None:
            state.set(
                "length_in_min", lo, source="user_stated", unit=lr["unit"],
                raw_value=lr["raw"], qualifier=lr.get("qualifier"),
            )
            newly_set["length_in_min"] = lo
        if hi is not None:
            state.set(
                "length_in_max", hi, source="user_stated", unit=lr["unit"],
                raw_value=lr["raw"], qualifier=lr.get("qualifier"),
            )
            newly_set["length_in_max"] = hi

    dr = extract_diameter_with_provenance(text)
    if dr:
        lo, hi = dr["min"], dr["max"]
        if lo is not None:
            state.set(
                "diameter_in_min", lo, source="user_stated", unit=dr["unit"],
                raw_value=dr["raw"], qualifier=dr.get("qualifier"),
            )
            newly_set["diameter_in_min"] = lo
        if hi is not None:
            state.set(
                "diameter_in_max", hi, source="user_stated", unit=dr["unit"],
                raw_value=dr["raw"], qualifier=dr.get("qualifier"),
            )
            newly_set["diameter_in_max"] = hi

    return newly_set


_MISSING_DIAMETER_NOTE = "Dimensional requirement: pin diameter value not provided; confirm exact diameter."
_MISSING_LENGTH_NOTE = "Dimensional requirement: pin length value not provided; confirm exact length."


def extract_qualitative_into_state(text, state):
    lowered = (text or "").lower()
    added = []

    def add(note):
        if state.add_note(note):
            added.append(note)

    if re.search(r"\bcontact pins?\b", lowered):
        add("Product type: Contact pin")
    if re.search(r"\bcustom\b", lowered) and re.search(r"\b(pin|product|part|component|contact pin)\b", lowered):
        add("Custom requirement: customer requested a custom contact pin")
    if re.search(
        r"(?:no exact (?:catalog(?:ue)? )?match|haven'?t found an exact match|"
        r"can'?t find an exact match|couldn'?t find an exact match|exact match not found)",
        lowered,
    ):
        add("Catalogue status: Exact catalogue match not established; Bead confirmation required")
    if re.search(r"\bvibrat(?:ion|ing|e)\b", lowered):
        add("Environmental requirement: component must withstand vibration")
    temperature = re.search(
        r"\b(?:elevated|high|operating|increased)\s+(?:operating\s+)?temperatures?\b|"
        r"\btemperatures?\s+(?:limit|rating)\b",
        lowered,
    )
    if temperature:
        add("Environmental requirement: component must withstand elevated operating temperatures")
    temp_limit = re.search(
        r"(?:up to|max(?:imum)?|rated (?:to|for)|operating (?:temperature|temp)\s*(?:of|up to|:)?)\s*"
        r"[-+]?\d+(?:\.\d+)?\s*(?:°|deg(?:rees?)?\s*)?[cf]\b|"
        r"\b[-+]?\d+(?:\.\d+)?\s*(?:°\s*[cf]|deg(?:rees?)?\s*[cf])\b",
        lowered,
    )
    if temp_limit:
        add("Temperature limit: " + temp_limit.group(0).strip() + " (requires Bead engineering confirmation)")
    if re.search(r"\bdiameter\b", lowered):
        if extract_diameter_with_provenance(text):
            state.remove_note(_MISSING_DIAMETER_NOTE)
        else:
            add(_MISSING_DIAMETER_NOTE)
    if re.search(r"\blength\b", lowered):
        if extract_length_with_provenance(text):
            state.remove_note(_MISSING_LENGTH_NOTE)
        else:
            add(_MISSING_LENGTH_NOTE)
    if re.search(
        r"\b(?:organi[sz]e|prepare|compile|create|submit|gather)\b.{0,80}"
        r"\b(?:requirements?|inquiry|enquiry|rfi|rfq)\b|"
        r"\bsales or engineering team\b|\bengineering team\b",
        lowered,
    ):
        add("Requested action: Prepare an RFI for sales/engineering review")
    if "vibration" in lowered or "temperature" in lowered:
        add("Unconfirmed requirement: vibration and temperature performance require Bead engineering confirmation")
    return added
