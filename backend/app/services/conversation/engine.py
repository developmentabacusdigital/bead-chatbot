"""Main conversation turn handler."""
import copy
import logging
import re
from itertools import combinations

from app.services.conversation.state import get_or_create, save
from app.services.conversation.intents import classify, is_alternative_request
from app.services.conversation.constraints import (
    extract_into_state, extract_qualitative_into_state, extract_item_number,
    extract_product_family, extract_pin_type, extract_application, extract_material_alias,
)
from app.services.catalog_codes import find_references, primary_reference, resolve_reference
from app.services.conversation.questions import select_next_question, summary, rfi_sections
from app.services.retrieval.vector_store import search as vsearch, rerank, expand_query
from app.services.retrieval.product_search import (
    search_products, _load_products, _ci_match, _range_match, _to_float, _family_matches,
    catalog_has_position_counts, catalog_field_available, _parse_position_count,
    CATALOG_FIELD_FOR_CONSTRAINT,
)
from app.services.retrieval.answer import compose_qa_answer, compose_refusal

logger = logging.getLogger(__name__)


COMPARE_FIELDS = [
    ("item_number", "Item Number"),
    ("pin_type", "Pin Type"),
    ("material", "Material"),
    ("end_type", "End Type"),
    ("feature_type", "Feature Type"),
    ("staking_end_type", "Staking End Type"),
    ("contact_end_type", "Contact End Type"),
    ("length_in", "Length"),
    ("square_in", "Square"),
    ("diameter_in", "Diameter"),
    ("feature_width_in", "Feature Width"),
    ("feature_diameter_in", "Feature Diameter"),
    ("staking_diameter_in", "Staking Diameter"),
    ("contact_diameter_in", "Contact Diameter"),
    ("staking_hole_diameter_in", "Staking Hole Diameter"),
    ("contact_hole_diameter_in", "Contact Hole Diameter"),
]

# Attribute-specific words that indicate a technical question, not a
# "tell me about X" product lookup. If the message contains one of these
# AND an item number, route to Q&A instead of product card.
ATTRIBUTE_QUESTION_PATTERNS = [
    r"\b(temperature|temp|thermal|heat)\b",
    r"\b(voltage|volt|v\b|v rating|rated voltage)\b",
    r"\b(current|amp|amperage|a rating)\b",
    r"\b(resistance|ohm|impedance)\b",
    r"\b(datasheet|spec sheet|specification)\b",
    r"\b(certif|rohs|reach|ul\b|mil-spec|mil spec)\b",
    r"\b(plating|plated|gold|tin|nickel|silver)\b",
    r"\b(weight|mass|gram)\b",
    r"\b(mating cycles|durability|lifespan)\b",
    r"\b(compatible|compatibility|mate[sd]?)\b",
    r"\b(handle|support|withstand)\b",
    r"\b(what is|what's|how much|how many|is it|does it|can it)\b.{0,40}\b(of|for|with|at)\b",
]


def _is_attribute_question(text):
    t = text.lower()
    for p in ATTRIBUTE_QUESTION_PATTERNS:
        if re.search(p, t):
            return True
    return False


def _display(value):
    if value is None:
        return "Not listed"
    text = str(value).strip()
    return text or "Not listed"


def _format_product_cards(products):
    lines = []
    for p in products[:5]:
        line = (
            "  - " + _display(p.get("item_number"))
            + "  |  Type: " + _display(p.get("pin_type"))
            + "  |  Material: " + _display(p.get("material"))
            + "  |  L=" + _display(p.get("length_in"))
            + "  D=" + _display(p.get("diameter_in"))
        )
        if p.get("feature_type"):
            line += "  |  Feature: " + _display(p.get("feature_type"))
        for key, label in (
            ("contact_end_type", "Contact end"),
            ("contact_diameter_in", "Contact D"),
            ("contact_hole_diameter_in", "Contact hole"),
        ):
            if p.get(key):
                line += "  |  " + label + ": " + _display(p.get(key))
        lines.append(line)
    return "\n".join(lines)


def _format_requirement_summary(problem):
    return "Requirement Summary\n" + summary(problem)


COMMERCIAL_QA_RE = re.compile(
    r"\b(lead time|delivery time|sample|samples|quote|quotation|pricing|price|"
    r"custom (?:contact )?(?:product|pin|design|feasibility)|tooling cost|stock availability)\b",
    re.IGNORECASE,
)


def _commercial_rfi_response(state, text):
    note = "Commercial enquiry captured; pricing, availability and lead times require Bead confirmation."
    if note not in state.active_problem.freeform_notes:
        state.active_problem.freeform_notes.append(note)
    save(state)
    return _response(state,
        "For samples, quotations, custom products, stock or lead-time questions, I don't make "
        "commercial commitments. I can prepare an RFI with your requirements so Bead can confirm.\n\n"
        + _format_requirement_summary(state.active_problem)
        + "\n\nYou can submit this to Bead via the contact page.",
        [], actions=[{"type": "rfi_prefill"}],
        suggestions=["Prepare an RFI", "What materials does Bead work with?"])


def _has_meaningful_constraints(problem):
    return any([
        problem.material, problem.pin_type, problem.end_type, problem.product_family,
        problem.item_number, problem.length_in_min, problem.length_in_max,
        problem.diameter_in_min, problem.diameter_in_max, problem.position_count,
    ])


_CONSTRAINT_ATTRIBUTES = {
    "item_number": ("item_number",),
    "material": ("material",),
    "product_family": ("product_family",),
    "pin_type": ("pin_type",),
    "end_type": ("end_type",),
    "length": ("length_in_min", "length_in_max"),
    "square": ("square_in_min", "square_in_max"),
    "diameter": ("diameter_in_min", "diameter_in_max"),
    "position_count": ("position_count",),
}

_CONSTRAINT_LABELS = {
    "item_number": "item number",
    "material": "material",
    "product_family": "pin family",
    "pin_type": "pin type",
    "end_type": "end type",
    "length": "length",
    "square": "square size",
    "diameter": "diameter",
    "position_count": "connector positions",
    "application": "application",
    "mounting": "mounting",
}

_RELAXATION_ORDER = (
    "product_family", "pin_type", "end_type", "diameter", "material", "length", "square",
)


def _active_search_constraints(problem):
    return tuple(
        name for name, attrs in _CONSTRAINT_ATTRIBUTES.items()
        if any(getattr(problem, attr, None) is not None for attr in attrs)
    )


def _copy_without_constraints(problem, drop_names):
    relaxed = copy.copy(problem)
    for name in drop_names:
        for attr in _CONSTRAINT_ATTRIBUTES.get(name, ()):
            setattr(relaxed, attr, None)
    return relaxed


def _relaxed_discovery_search(problem, limit=5):
    """Use the existing product search with progressively relaxed constraints."""
    active = _active_search_constraints(problem)
    droppable = [name for name in _RELAXATION_ORDER if name in active]
    drop_sets = [(name,) for name in droppable]
    drop_sets.extend(combinations(droppable, 2))

    for drops in drop_sets:
        retained = tuple(name for name in active if name not in drops)
        if not retained:
            continue
        results = search_products(_copy_without_constraints(problem, drops), limit=limit)
        if results:
            return results, tuple(drops), retained
    return [], (), active


def _relaxed_search(problem, limit=5):
    results, _, _ = _relaxed_discovery_search(problem, limit=limit)
    return results


def _unavailable_specs(problem):
    unavailable = []
    for name in ("application", "mounting"):
        constraint = getattr(problem, name, None)
        if constraint is not None:
            stated = getattr(constraint, "raw_value", None) or str(constraint.value)
            unavailable.append(
                _CONSTRAINT_LABELS[name] + " (" + str(stated) + "): "
                "the current catalogue extract has no " + _CONSTRAINT_LABELS[name] + " field"
            )
    for name in _active_search_constraints(problem):
        if not catalog_field_available(name):
            unavailable.append(
                _CONSTRAINT_LABELS[name] + ": the current catalogue extract has no matching field"
            )
    return unavailable


def _approximate_specs(problem):
    notes = []
    for name in ("length", "square", "diameter"):
        seen = False
        for attr in _CONSTRAINT_ATTRIBUTES[name]:
            constraint = getattr(problem, attr, None)
            if constraint is not None and getattr(constraint, "qualifier", None) == "approximate":
                raw = getattr(constraint, "raw_value", None) or _CONSTRAINT_LABELS[name]
                notes.append(_CONSTRAINT_LABELS[name] + " " + str(raw) + " (kept as an approximate range)")
                seen = True
                break
        if seen:
            continue
    return notes


def _material_alias_note(text, problem):
    alias = extract_material_alias(text)
    material = getattr(problem, "material", None)
    if not alias or material is None:
        return None
    if str(material.value).upper() != str(alias[1]).upper():
        return None
    return "'" + alias[0] + "' was mapped to catalogue material code '" + str(alias[1]) + "'."


def _clarification_tail(state, explicit_cmd):
    if explicit_cmd:
        return ""
    next_q = select_next_question(state.active_problem, state.questions_asked)
    if not next_q:
        return ""
    state.questions_asked.append(next_q["field"])
    save(state)
    return "\n\nTo narrow this down: " + next_q["prompt"]


def _match_notes(text, problem, relaxed_fields, unavailable):
    notes = []
    alias_note = _material_alias_note(text, problem)
    if alias_note:
        notes.append(alias_note)
    notes.extend(_approximate_specs(problem))
    if unavailable:
        notes.append("Unavailable specifications: " + "; ".join(unavailable) + ".")
    if relaxed_fields:
        notes.append(
            "I relaxed " + ", ".join(_CONSTRAINT_LABELS.get(name, name) for name in relaxed_fields)
            + " to find partial matches."
        )
    notes.append("Displayed values come directly from the catalogue extract; confirm tolerances with Bead before selection.")
    return "\n".join("- " + note for note in notes)


def _discovery_action(match_type, matched_fields, relaxed_fields, unavailable):
    return [{
        "type": "product_matches",
        "match_type": match_type,
        "matched_constraints": list(matched_fields),
        "relaxed_constraints": list(relaxed_fields),
        "unavailable_specs": list(unavailable),
        "catalogue_fields": {
            name: CATALOG_FIELD_FOR_CONSTRAINT.get(name) for name in matched_fields
        },
    }]


def _find_product(item_number):
    reference = primary_reference(item_number)
    if reference is not None:
        product = resolve_reference(reference)
        return dict(product) if product else None
    catalog = _load_products()
    num_upper = str(item_number).upper()
    for p in catalog:
        if p.get("item_number", "").upper() == num_upper:
            return dict(p)
    return None


def _relaxed_search(problem, limit=5):
    import copy
    drop_order = ["application", "end_type", "mounting"]

    def try_search(drop_fields):
        p = copy.copy(problem)
        for field in drop_fields:
            setattr(p, field, None)
        return search_products(p, limit=limit)

    direct = try_search([])
    if direct:
        return direct
    for i in range(1, len(drop_order) + 1):
        results = try_search(drop_order[:i])
        if results:
            return results
    return []


def _comparison_candidate(base, catalog):
    base_num = base.get("item_number")
    scored = []
    for product in catalog:
        if product.get("item_number") == base_num:
            continue
        if base.get("material") and product.get("material") != base.get("material"):
            continue
        if base.get("source_url") and product.get("source_url") != base.get("source_url"):
            continue
        differences = 0
        unknown = 0
        for key, _ in COMPARE_FIELDS:
            if key == "item_number":
                continue
            a_known = _known(base.get(key))
            b_known = _known(product.get(key))
            if not a_known or not b_known:
                unknown += 1
            elif str(base.get(key)).strip().lower() != str(product.get(key)).strip().lower():
                differences += 1
        if not differences:
            continue
        score = differences * 2 - unknown
        if base.get("pin_type") == product.get("pin_type") and _known(base.get("pin_type")):
            score += 3
        scored.append((score, dict(product)))
    if not scored:
        return None
    scored.sort(key=lambda entry: (-entry[0], str(entry[1].get("item_number") or "")))
    return scored[0][1]


_EXPLICIT_ITEM_RE = re.compile(r"\b[A-Z]\d{3}-\d{3,4}[A-Z]{0,3}\b")


def _explicit_item_numbers(text):
    """Item identifiers the customer typed explicitly, in the order written."""
    unique = []
    for match in _EXPLICIT_ITEM_RE.finditer((text or "").upper()):
        item_number = match.group(0)
        if item_number not in unique:
            unique.append(item_number)
    return unique


def _requested_comparison_products(text):
    """Resolve exactly the products a comparison request names.

    Explicitly typed item numbers take precedence over automatic candidate
    selection and keep their written order. Other catalogue references (series
    or family codes) are only added where they are not already covered.
    Returns (products, family_notes, unresolved_item_numbers).
    """
    upper = (text or "").upper()
    entries = {}
    unresolved = []
    for item_number in _explicit_item_numbers(text):
        product = _find_product(item_number)
        if product is None:
            unresolved.append(item_number)
            continue
        key = str(product.get("item_number") or item_number).upper()
        if key in entries:
            continue
        entries[key] = (upper.find(item_number), dict(product), None)

    for reference in find_references(text):
        product = resolve_reference(reference)
        if not product:
            continue
        key = str(product.get("item_number") or "").upper()
        if not key or key in entries:
            continue
        note = None
        if reference.kind == "family" and len(reference.products) > 1:
            note = (
                str(reference.raw) + " is a catalogue series with "
                + str(len(reference.products)) + " variants; using "
                + str(product.get("item_number")) + " as the representative item."
            )
        entries[key] = (upper.find(str(reference.raw).upper()), dict(product), note)

    ordered = sorted(
        entries.values(), key=lambda entry: (entry[0], str(entry[1].get("item_number") or "")),
    )
    products = [entry[1] for entry in ordered]
    family_notes = [entry[2] for entry in ordered if entry[2]]
    return products, family_notes, unresolved


def _handle_compare(state, text):
    resolved, family_notes, unresolved = _requested_comparison_products(text)
    auto_selected = False

    if len(resolved) < 2:
        if unresolved:
            # The customer named a product that is not in the catalogue extract.
            # Report it rather than silently swapping in a different product.
            save(state)
            return _response(
                state,
                "I couldn't find " + ", ".join(unresolved) + " in the current catalogue "
                "extract, so I have not substituted a different product. Please check the "
                "item number, or tell me which catalogue product you would like to compare with.",
                [],
                suggestions=[
                    "Compare W018-584AC and W020-431AC",
                    "Show me alternatives to W018-584AC",
                ],
            )
        if len(resolved) == 1:
            candidate = _comparison_candidate(resolved[0], _load_products())
            if candidate:
                resolved.append(candidate)
                auto_selected = True

    if not resolved:
        return _response(state,
            "I can compare two Bead products if you give me an item number or catalogue code. "
            "For example: 'compare W018-584AC and W020-431AC'.",
            [],
            suggestions=["Compare W018-584AC and W020-431AC", "Compare W025-048AC and W025-051AC"])
    if len(resolved) < 2:
        reference = primary_reference(text)
        name = reference.raw if reference else "that product"
        return _response(
            state,
            "I found " + name + " in the catalogue, but I couldn't select a second product with "
            "enough published specifications for a meaningful comparison. Would you like me to "
            "broaden the comparison to other product families?",
            [],
            suggestions=["Broaden the comparison", "Show me alternatives to " + name],
        )

    a, b = resolved[0], resolved[1]
    a_num, b_num = a.get("item_number"), b.get("item_number")
    rows = []
    differences = 0
    matches = 0
    unknown = 0
    unavailable_fields = []
    for key, label in COMPARE_FIELDS:
        raw_a, raw_b = a.get(key), b.get(key)
        a_known = raw_a is not None and str(raw_a).strip() != ""
        b_known = raw_b is not None and str(raw_b).strip() != ""
        av = str(raw_a).strip() if a_known else "Not listed"
        bv = str(raw_b).strip() if b_known else "Not listed"
        is_unknown = not a_known or not b_known
        same = (not is_unknown and av.lower() == bv.lower())
        if key != "item_number":
            if is_unknown:
                unknown += 1
                unavailable_fields.append(label)
            elif same:
                matches += 1
            else:
                differences += 1
        rows.append({
            "field": key, "label": label, "a": av, "b": bv,
            "same": same, "unknown": is_unknown,
        })

    lines = [
        "Comparing " + str(a_num) + " and " + str(b_num) + ":",
        "",
        "  - " + str(matches) + " published field(s) match",
        "  - " + str(differences) + " published field(s) differ",
        "  - " + str(unknown) + " field(s) are not listed in the catalogue extract",
    ]
    if auto_selected:
        lines.append("  - " + str(b_num) + " was selected from the catalogue because it shares the "
                     "same published material and catalogue category and has published differences.")
    for note in family_notes:
        lines.append("  - " + note)
    meaningful = [r for r in rows if not r["same"] and not r["unknown"] and r["field"] != "item_number"]
    if meaningful:
        lines.append("")
        lines.append("Key differences:")
        for r in meaningful[:6]:
            lines.append("  - " + r["label"] + ":  " + a_num + " = " + str(r["a"])
                         + "   |   " + b_num + " = " + str(r["b"]))
    lines.append("")
    lines.append("Unavailable specifications: mounting options are not present in the catalogue extract.")
    if unavailable_fields:
        lines.append("Not listed for one or both products: " + ", ".join(sorted(set(unavailable_fields))) + ".")
    lines.append("I'm comparing published catalogue fields only; suitability depends on your application "
                 "and should be confirmed with Bead.")

    save(state)
    return _response(state, "\n".join(lines), [], products=[a, b],
        actions=[{
            "type": "comparison", "rows": rows, "a": a, "b": b,
            "counts": {"matches": matches, "differences": differences, "unknown": unknown},
            "auto_selected": auto_selected,
            "unavailable_specs": ["mounting options"] + sorted(set(unavailable_fields)),
        }],
        suggestions=[
            "Show me alternatives to " + str(a_num),
            "Compare " + str(a_num) + " with another product",
        ])


def _active_hard_constraints(problem):
    """Return dict of active hard constraints from ProblemState (excluding item_number)."""
    def cv(name):
        c = getattr(problem, name, None)
        return c.value if c is not None else None

    return {
        "material": cv("material"),
        "product_family": cv("product_family"),
        "pin_type": cv("pin_type"),
        "end_type": cv("end_type"),
        "length_lo": _to_float(getattr(problem, "length_in_min", None)),
        "length_hi": _to_float(getattr(problem, "length_in_max", None)),
        "square_lo": _to_float(getattr(problem, "square_in_min", None)),
        "square_hi": _to_float(getattr(problem, "square_in_max", None)),
        "dia_lo": _to_float(getattr(problem, "diameter_in_min", None)),
        "dia_hi": _to_float(getattr(problem, "diameter_in_max", None)),
        "position_count": cv("position_count"),
    }


def _satisfies_hard_constraints(p, hc):
    if hc["material"] and not _ci_match(p.get("material"), hc["material"]):
        return False
    if hc["product_family"] and not _family_matches(p.get("source_url", ""), hc["product_family"]):
        return False
    if hc["pin_type"] and not hc["product_family"]:
        if not _ci_match(p.get("pin_type"), hc["pin_type"]):
            return False
    if hc["end_type"] and not _ci_match(p.get("end_type"), hc["end_type"]):
        return False
    if not _range_match(p.get("_length_num"), hc["length_lo"], hc["length_hi"]):
        return False
    if not _range_match(p.get("_square_num"), hc["square_lo"], hc["square_hi"]):
        return False
    if not _range_match(p.get("_diameter_num"), hc["dia_lo"], hc["dia_hi"]):
        return False
    if hc["position_count"] is not None:
        expected = _parse_position_count(hc["position_count"])
        if expected is None or p.get("_position_count") != expected:
            return False
    return True


def _known(value):
    return value is not None and str(value).strip() != ""


# Attributes that define a pin's design. Two records that share none of these
# are not alternatives to each other, even when an incidental value such as one
# hole diameter happens to be identical.
DESIGN_FIELDS = (
    "pin_type", "product_family", "material", "feature_type", "end_type",
    "staking_end_type", "contact_end_type",
)


ALTERNATIVE_FIELDS = (
    ("pin_type", "pin type"),
    ("material", "material"),
    ("feature_type", "feature type"),
    ("end_type", "end type"),
    ("staking_end_type", "staking end type"),
    ("contact_end_type", "contact end type"),
    ("length_in", "length"),
    ("square_in", "square"),
    ("diameter_in", "diameter"),
    ("feature_width_in", "feature width"),
    ("feature_diameter_in", "feature diameter"),
    ("staking_diameter_in", "staking diameter"),
    ("contact_diameter_in", "contact diameter"),
    ("staking_hole_diameter_in", "staking hole diameter"),
    ("contact_hole_diameter_in", "contact hole diameter"),
)

# Every published numeric dimension takes part in the evidence, so a
# classification can never understate a difference the customer is shown. The
# list is derived from the compared fields so the two cannot drift apart.
NUMERIC_COMPARE_FIELDS = tuple(
    field for field, _ in ALTERNATIVE_FIELDS if field.endswith("_in")
)

_NUMERIC_VALUE_RE = re.compile(r"(-?\d+(?:\.\d+)?)")


def _numeric_value(product, field):
    """Published numeric value for a field, or None when it is not listed."""
    cached = {
        "length_in": "_length_num",
        "square_in": "_square_num",
        "diameter_in": "_diameter_num",
    }.get(field)
    if cached and product.get(cached) is not None:
        return product[cached]
    value = product.get(field)
    if value is None or isinstance(value, bool):
        return None
    match = _NUMERIC_VALUE_RE.search(str(value))
    return float(match.group(1)) if match else None


def _shared_design_fields(product, base):
    shared = []
    for field in DESIGN_FIELDS:
        base_value = base.get(field)
        if not _known(base_value):
            continue
        value = product.get(field)
        if not _known(value):
            continue
        if str(value).strip().lower() == str(base_value).strip().lower():
            shared.append(field)
    return shared


def _match_kind(product, base, hc):
    """Classify how much *published* evidence supports a candidate.

    Relevance policy (applied in this order):
      * "weak" - shares no design-defining attribute with the reference, so
        coincidental numeric overlaps are not presented as similarity.
      * "exact" - every attribute published on the reference is published on
        the candidate and equal.
      * "approximate" - every published attribute is present, design attributes
        are equal, and numeric differences are within 10%.
      * "partial" - design attributes are shared, but published values differ or
        reference attributes are missing (not listed) on the candidate.

    Missing values are never treated as matches, and no value is inferred.
    """
    if [f for f in DESIGN_FIELDS if _known(base.get(f))] and not _shared_design_fields(product, base):
        return "weak"

    exact_fields = 0
    saw_shared = False
    approximate = False
    for field in ("pin_type", "material", "end_type", "feature_type"):
        if not _known(base.get(field)):
            continue
        if not _known(product.get(field)):
            return "partial"
        saw_shared = True
        if str(product[field]).strip().lower() != str(base[field]).strip().lower():
            return "partial"
        exact_fields += 1

    hard_bounds = {
        "length_in": hc["length_lo"] is not None or hc["length_hi"] is not None,
        "square_in": hc["square_lo"] is not None or hc["square_hi"] is not None,
        "diameter_in": hc["dia_lo"] is not None or hc["dia_hi"] is not None,
    }
    for field in NUMERIC_COMPARE_FIELDS:
        if not _known(base.get(field)):
            continue
        if not _known(product.get(field)):
            return "partial"
        saw_shared = True
        pv = _numeric_value(product, field)
        bv = _numeric_value(base, field)
        if pv is None or bv is None:
            continue
        if abs(pv - bv) < 1e-9:
            exact_fields += 1
        elif not hard_bounds.get(field, False) and bv and abs(pv - bv) / abs(bv) <= 0.10:
            approximate = True
        else:
            return "partial"

    if approximate:
        return "approximate"
    if saw_shared and exact_fields:
        return "exact"
    return "partial"


# Weights for ranking catalogue candidates by how much published data they
# share with the reference product. Higher = more design-defining attribute.
ALTERNATIVE_SCORE_WEIGHTS = {
    "pin_type": 10,
    "material": 5,
    "feature_type": 4,
    "end_type": 3,
    "staking_end_type": 3,
    "contact_end_type": 3,
    "diameter_in": 2,
    "contact_diameter_in": 2,
    "contact_hole_diameter_in": 2,
    "staking_hole_diameter_in": 2,
    "feature_diameter_in": 2,
    "staking_diameter_in": 2,
    "square_in": 2,
    "feature_width_in": 1,
    "length_in": 1,
}

ALTERNATIVE_KIND_LABELS = {
    "exact": "exact match",
    "partial": "partial match",
    "approximate": "approximate match",
}


def _alternative_base(state, text):
    """Resolve the product an alternative request is about.

    An identifier the customer typed wins, then another catalogue code in the
    message, then the product already established in the conversation.
    """
    item_num = extract_item_number(text)
    if item_num:
        product = _find_product(item_num)
        if product:
            return product
    reference = primary_reference(text)
    if reference is not None:
        product = resolve_reference(reference)
        if product:
            return product
    if state.active_problem.item_number is not None:
        return _find_product(state.active_problem.item_number.value)
    return None


def _alternative_comparison(product, base):
    """Compare published catalogue values only; never infer a value."""
    shared, different, missing = [], [], []
    for field, label in ALTERNATIVE_FIELDS:
        base_value = base.get(field)
        if not _known(base_value):
            continue
        value = product.get(field)
        if not _known(value):
            missing.append(label)
        elif str(value).strip().lower() == str(base_value).strip().lower():
            shared.append(label)
        else:
            different.append(
                label + " " + str(value).strip() + " vs " + str(base_value).strip()
            )
    return shared, different, missing


def _alternative_detail_lines(entry, base_num):
    product = entry["product"]
    lines = [
        "  - " + _display(product.get("item_number")) + " - "
        + ALTERNATIVE_KIND_LABELS.get(entry["kind"], "partial match"),
    ]
    if entry["shared"]:
        lines.append("      Shares with " + base_num + ": " + ", ".join(entry["shared"][:6]))
    else:
        lines.append("      Shares no published attribute with " + base_num)
    if entry["different"]:
        lines.append("      Different: " + "; ".join(entry["different"][:4]))
    if entry["missing"]:
        lines.append(
            "      Not listed for this item (not compared): " + ", ".join(entry["missing"][:5])
        )
    return lines


def _handle_alternatives(state, text):
    base = _alternative_base(state, text)
    if base is None:
        item_num = extract_item_number(text)
        if item_num:
            # The customer named a product that is not in the catalogue extract.
            # Report it instead of searching for something they did not ask about.
            save(state)
            return _response(state,
                "I couldn't find " + item_num + " in the current catalogue extract, so I have not "
                "substituted a different product. Please check the item number, or tell me which "
                "catalogue product you would like alternatives for.",
                [],
                suggestions=[
                    "Alternatives to W018-584AC",
                    "Show me products like W018-584AC",
                ])
        return _response(state,
            "Which product should I find alternatives for? Give me an item number like W018-584AC.",
            [],
            suggestions=["Alternatives to W018-584AC", "Alternatives to W020-431AC"])

    # Extract any new constraints from the current message (e.g. "alternatives in C26000")
    extract_into_state(text, state.active_problem)
    extract_qualitative_into_state(text, state.active_problem)
    hc = _active_hard_constraints(state.active_problem)

    catalog = _load_products()

    def score(p):
        s = 0
        for field, weight in ALTERNATIVE_SCORE_WEIGHTS.items():
            if not (_known(p.get(field)) and _known(base.get(field))):
                continue
            if str(p[field]).strip().lower() == str(base[field]).strip().lower():
                s += weight
        return s

    base_item = str(base.get("item_number"))
    scored = []
    incompatible = 0
    weak = 0
    for p in catalog:
        if str(p.get("item_number")) == base_item:
            continue
        if not _satisfies_hard_constraints(p, hc):
            incompatible += 1
            continue
        kind = _match_kind(p, base, hc)
        if kind == "weak":
            weak += 1
            continue
        shared, different, missing = _alternative_comparison(p, base)
        scored.append({
            "score": score(p),
            "kind": kind,
            "product": {k: v for k, v in p.items() if not k.startswith("_")},
            "shared": shared,
            "different": different,
            "missing": missing,
        })

    # Evidence tier first, then how much published data the candidate shares,
    # then a stable item-number tie-break.
    kind_rank = {"exact": 0, "approximate": 1, "partial": 2}
    scored.sort(key=lambda entry: (
        kind_rank[entry["kind"]],
        -entry["score"],
        entry["product"].get("item_number", ""),
    ))
    top = scored[:5]
    kind_counts = {
        "exact": sum(1 for entry in scored if entry["kind"] == "exact"),
        "partial": sum(1 for entry in scored if entry["kind"] == "partial"),
        "approximate": sum(1 for entry in scored if entry["kind"] == "approximate"),
        "incompatible": incompatible,
        "weak": weak,
        "considered": len(scored),
    }
    base_num = str(base.get("item_number"))
    base_missing = [
        label for field, label in ALTERNATIVE_FIELDS if not _known(base.get(field))
    ]
    unavailable_specs = base_missing + ["mounting options"]

    if not top:
        active_desc = []
        if hc["material"]:
            active_desc.append("material=" + str(hc["material"]))
        if hc["product_family"]:
            active_desc.append("family=" + str(hc["product_family"]))
        if hc["end_type"]:
            active_desc.append("end_type=" + str(hc["end_type"]))
        if hc["length_lo"] is not None or hc["length_hi"] is not None:
            active_desc.append("length")
        if hc["dia_lo"] is not None or hc["dia_hi"] is not None:
            active_desc.append("diameter")
        if hc["position_count"] is not None:
            active_desc.append("position_count=" + str(hc["position_count"]))
        reason = (", matching your active constraints (" + ", ".join(active_desc) + ")") if active_desc else ""
        save(state)
        return _response(
            state,
            "I couldn't find compatible alternatives to " + base_num + reason
            + " across the " + str(len(catalog)) + " catalogue records I can search. I'm not "
            "offering approximate matches that would violate your stated requirements. "
            "That reflects what the catalogue extract can establish, not a statement that "
            "Bead has no similar product."
            + ((" " + str(weak) + " catalogue record(s) shared no design-defining attribute "
                "with " + base_num + " and were not treated as alternatives.") if weak else ""),
            [],
            actions=[{
                "type": "rfi_prefill",
                "match_counts": kind_counts,
                "unavailable_specs": unavailable_specs,
            }],
            suggestions=[
                "Prepare an RFI for " + base_num,
                "Show me other product options",
            ],
        )

    # Sharing one published attribute never establishes compatibility. Only a
    # candidate whose published specifications all match (exactly, or within the
    # approximate dimensional tolerance) supports specification-match wording.
    specification_match = any(entry["kind"] in ("exact", "approximate") for entry in top)
    heading = (
        ("Here are catalogue alternatives to " + base_num
         + " with the closest published specifications"
         if specification_match else
         "These are the closest catalogue matches to " + base_num
         + "; they share published characteristics only")
        + " (" + _display(base.get("pin_type")) + ", "
        + _display(base.get("material")) + "):"
    )

    lines = [heading, "", _format_product_cards([entry["product"] for entry in top]), ""]
    lines.append("How each alternative compares:")
    for entry in top:
        lines.extend(_alternative_detail_lines(entry, base_num))

    lines.append("")
    lines.append(
        "Match labels: " + str(kind_counts["exact"]) + " exact, "
        + str(kind_counts["partial"]) + " partial, "
        + str(kind_counts["approximate"]) + " approximate. "
        + "Incompatible products are excluded."
        + (" Approximate means every published dimension is within 10% with no explicit "
           "conflicting requirement." if kind_counts["approximate"] else "")
    )
    if incompatible:
        lines.append(
            str(incompatible) + " catalogue record(s) conflicted with a requirement you stated "
            "and were excluded."
        )
    if weak:
        lines.append(
            str(weak) + " catalogue record(s) share no design-defining attribute with "
            + base_num + " and were not treated as alternatives."
        )
    if specification_match:
        lines.append(
            "These labels describe published catalogue data only; fit, mating and performance "
            "are not established by it and should be confirmed with Bead."
        )
    else:
        lines.append(
            "Sharing published characteristics does not establish compatibility with " + base_num
            + ": no candidate matches all of its published specifications. Fit, mating and "
            "performance should be confirmed with Bead."
        )
    if base_missing:
        lines.append(
            "Unavailable specifications: the catalogue does not list "
            + ", ".join(base_missing[:8]) + (" and " + str(len(base_missing) - 8) + " more" if len(base_missing) > 8 else "")
            + " for " + base_num + "."
        )
    lines.append(
        "Values marked not listed were not published for that item, so they were not compared "
        "and were not assumed to match; values under Different were compared and differ."
    )
    lines.append(
        "Mounting options are not present in the catalogue extract. Missing catalogue data "
        "does not prove that no similar part exists; please confirm specifications with Bead "
        "before selection."
    )

    save(state)
    return _response(
        state,
        "\n".join(lines),
        [],
        products=[entry["product"] for entry in top],
        actions=[{
            "type": "alternatives_summary",
            "compatibility": (
                "published_specification_match" if specification_match else "unconfirmed"
            ),
            "compatibility_basis": (
                "every published reference specification matches on at least one candidate"
                if specification_match else
                "shares published characteristics only; compatibility is not established"
            ),
            "constraints": [k for k, v in hc.items() if v is not None],
            "match_counts": kind_counts,
            "product_match_kinds": {
                entry["product"]["item_number"]: entry["kind"] for entry in top
            },
            "candidates": [
                {
                    "item_number": entry["product"].get("item_number"),
                    "match_kind": entry["kind"],
                    "shared": entry["shared"],
                    "different": entry["different"],
                    "not_listed": entry["missing"],
                }
                for entry in top
            ],
            "unavailable_specs": unavailable_specs,
        }],
        suggestions=[
            "Compare " + base_num + " and " + top[0]["product"]["item_number"],
            "Show me products like " + top[0]["product"]["item_number"],
            "Prepare an RFI for " + base_num,
        ],
    )

FULL_RESET_PATTERNS = [
    r"\bactually\b.{0,30}\bforget\b",
    r"\bforget (that|it|the|this)\b",
    r"\bnew (question|requirement|request)\b",
    r"\bstart over\b",
    r"\bnever ?mind\b",
]

DIRECTIONAL_SWITCH_PATTERNS = [
    r"\binstead\b",
    r"\bswitch(?:ing)? to\b",
    r"\bchange(?:d|ing)? to\b",
    r"\brather than\b",
    r"\bactually\b.{0,40}\b(?:need|want|looking for)\b",
]

FAMILY_INDEPENDENT_FIELDS = ("application", "mounting", "volume", "position_count")


def _is_full_reset(text):
    t = (text or "").lower()
    return any(re.search(p, t) for p in FULL_RESET_PATTERNS)


def _is_directional_switch(text, state=None):
    t = (text or "").lower()
    if state is None or not state.active_problem.known_fields():
        return False
    if not any(re.search(p, t) for p in DIRECTIONAL_SWITCH_PATTERNS):
        return False

    new_family = extract_product_family(text)
    if new_family:
        return True
    new_pin_type = extract_pin_type(text)
    cur_pin_type = state.active_problem.pin_type
    if new_pin_type and cur_pin_type is not None:
        return str(cur_pin_type.value).lower() != str(new_pin_type).lower()
    new_item_number = extract_item_number(text)
    cur_item_number = state.active_problem.item_number
    if new_item_number and cur_item_number is not None:
        return str(cur_item_number.value).upper() != new_item_number.upper()
    return False


def _is_context_switch(text, state=None):
    return _is_full_reset(text) or _is_directional_switch(text, state)


EXPLICIT_COMMAND_PATTERNS = [
    r"^\s*(show|find|list|give)\s+me\b",
    r"^\s*(show|find|list|give)\s+(all|the|any)\b",
    r"^\s*what\s+(pins|products|parts|contact)",
    r"^\s*i\s+(want|need)\s+to\s+see\b",
]


def _is_explicit_command(text):
    t = text.lower()
    return any(re.search(p, t) for p in EXPLICIT_COMMAND_PATTERNS)


def _family_conflicts_with_state(state, text):
    new_family = extract_product_family(text)
    new_pin_type = extract_pin_type(text)
    new_application = extract_application(text)

    cur_family = state.active_problem.product_family
    cur_pin_type = state.active_problem.pin_type
    cur_application = state.active_problem.application

    if new_family and cur_family and cur_family.value != new_family:
        return True
    if new_pin_type and cur_pin_type:
        if str(cur_pin_type.value).lower() != str(new_pin_type).lower():
            return True
    if new_application and cur_application and cur_application.value != new_application:
        return True
    return False


def handle_turn(session_id, message):
    state = get_or_create(session_id)
    state.bump()

    text = (message or "").strip()
    if not text:
        return _response(state, "I didn't catch that. Could you rephrase?", [])

    explicit_cmd = _is_explicit_command(text)

    if _is_full_reset(text):
        if state.active_problem.known_fields():
            state.archive_and_reset("user initiated full reset")
        state._just_switched = True
    elif _is_directional_switch(text, state):
        if state.active_problem.known_fields():
            state.archive_and_reset(
                "user switched product family",
                preserve_fields=FAMILY_INDEPENDENT_FIELDS,
            )
        state._just_switched = True
    elif explicit_cmd and _family_conflicts_with_state(state, text):
        state.archive_and_reset(
            "implicit context switch: new product family",
            preserve_fields=FAMILY_INDEPENDENT_FIELDS,
        )
        state._just_switched = True

    intent = classify(text)
    state.current_intent = intent

    # Alternative discovery is routed on the alternative phrasing itself, not on
    # the coarse intent label: natural-language requests such as "I'd like to
    # explore other similar options - can you suggest alternatives?" classify as
    # questions (trailing "?") and used to fall through to the Q&A branch, which
    # answers from marketing snippets and cannot search the catalogue.
    if is_alternative_request(text) and intent in ("discover", "qa"):
        # A question naming two products is about those two, not a request for
        # a ranked list of alternatives to the first one.
        names_one_product = len(_explicit_item_numbers(text)) < 2
        if names_one_product and (
            extract_item_number(text)
            or primary_reference(text) is not None
            or state.active_problem.item_number is not None
        ):
            return _handle_alternatives(state, text)

    extract_into_state(text, state.active_problem)
    extract_qualitative_into_state(text, state.active_problem)

    # Product info lookup: only when the message is NOT asking about a specific
    # attribute. Attribute questions route to Q&A.
    if intent in ("qa", "discover"):
        item_num = extract_item_number(text)
        wants_product_card = (
            item_num
            and re.search(r"\b(tell|show|about|describe|details?|specs?)\b", text.lower())
            and not _is_attribute_question(text)
        )
        if wants_product_card:
            product = _find_product(item_num)
            if product:
                save(state)
                reply = "Here's what I have for " + item_num + ":\n\n" + _format_product_cards([product])
                return _response(state, reply, [], products=[product],
                    suggestions=[
                        "Show me alternatives to " + item_num,
                        "Request a quote for " + item_num,
                        "Compare " + item_num + " with another product",
                    ])

    if intent == "off_topic":
        return _response(state, compose_refusal("off_topic"), [])

    if intent == "escalate":
        save(state)
        reply = (
            "You can reach Bead Electronics directly:\n\n"
            "  - Phone: 800.297.4851\n"
            "  - Email: info@beadelectronics.com\n"
            "  - Contact form: https://beadelectronics.com/company/contact-us\n"
            "\nIf you'd like, I can prepare a summary of your requirements "
            "so the Bead team has full context when you reach out.\n\n"
        )
        if state.active_problem.known_fields():
            reply += _format_requirement_summary(state.active_problem)
        return _response(state, reply, [], actions=[{"type": "rfi_prefill"}],
            suggestions=["What materials does Bead work with?", "What is the swaging process?"])

    if intent == "rfi":
        return _commercial_rfi_response(state, text)

    # Commercial questions must not be answered from marketing snippets as if
    # they were firm commitments.
    if COMMERCIAL_QA_RE.search(text):
        return _commercial_rfi_response(state, text)

    # QA path: runs on either QA intent OR attribute questions with item numbers
    if intent == "qa" or (extract_item_number(text) and _is_attribute_question(text)):
        try:
            from app.knowledge.embed import load_pretrained, embed_texts as _embed
            load_pretrained()
            qvec = _embed([expand_query(text)])[0]
            raw = vsearch(qvec, top_k=15)
            evidence = rerank(text, raw, top_k=4)
            evidence = [e for e in evidence if e["_rerank_score"] > 0.35]
        except Exception as exc:
            logger.exception("QA retrieval failed: %s", exc)
            evidence = []

        if not evidence:
            refusal_kind = "related" if (extract_item_number(text) and _is_attribute_question(text)) else "unsupported"
            return _response(state, compose_refusal(refusal_kind), [], suggestions=[
                "What is the swaging process?",
                "What materials does Bead work with?",
            ])
        result = compose_qa_answer(text, evidence, use_llm=True)
        return _response(
            state,
            result["answer"],
            _public_evidence(result["evidence"]),
            degraded=result.get("degraded", False),
            citations=result.get("citations", ""),
            llm_error=result.get("llm_error", False),
        )

    if intent == "compare":
        return _handle_compare(state, text)

    if _has_meaningful_constraints(state.active_problem):
        position_constraint = state.active_problem.position_count
        if position_constraint is not None and not catalog_has_position_counts():
            save(state)
            return _response(
                state,
                "I saved the requirement for " + str(position_constraint.value)
                + " connector positions, but the current Bead catalog extract does not include "
                "position counts, so I can't verify a product match from that requirement. "
                "I've included it in the RFI summary for Bead to confirm.",
                [],
                actions=[{"type": "rfi_prefill"}],
                suggestions=["Show me other product options", "Prepare an RFI with this requirement"],
            )

        active = _active_search_constraints(state.active_problem)
        unavailable = _unavailable_specs(state.active_problem)
        products = search_products(state.active_problem, limit=5)
        if products:
            save(state)
            approximate = bool(_approximate_specs(state.active_problem))
            heading = (
                "I found " + str(len(products)) + " catalogue product(s) matching every "
                + ("searchable requirement within the approximate ranges you gave:"
                   if approximate else "searchable requirement:")
            )
            categories = (
                "Match categories: exact " + str(len(products)) + ", partial 0, unavailable "
                + str(len(unavailable)) + "."
            )
            notes = _match_notes(text, state.active_problem, (), unavailable)
            tail = _clarification_tail(state, explicit_cmd)
            reply = "\n".join([
                heading,
                _format_product_cards(products),
                categories,
                notes,
            ]) + tail

            product_suggestions = []
            if len(products) >= 2:
                product_suggestions.append(
                    "Compare " + products[0]["item_number"] + " and " + products[1]["item_number"])
            product_suggestions.append("Show me alternatives to " + products[0]["item_number"])
            product_suggestions.append("Request a quote for " + products[0]["item_number"])

            return _response(
                state, reply, [], products=products, suggestions=product_suggestions,
                actions=_discovery_action("exact", active, (), unavailable),
            )

        relaxed, dropped, retained = _relaxed_discovery_search(state.active_problem, limit=5)
        if relaxed:
            save(state)
            heading = "I relaxed some filters to find partial catalogue matches:"
            categories = (
                "Match categories: exact 0, partial " + str(len(relaxed)) + ", unavailable "
                + str(len(unavailable)) + "."
            )
            notes = _match_notes(text, state.active_problem, dropped, unavailable)
            tail = _clarification_tail(state, explicit_cmd)
            reply = "\n".join([
                heading,
                _format_product_cards(relaxed),
                categories,
                notes,
            ]) + tail
            return _response(
                state, reply, [], products=relaxed,
                suggestions=[
                    "Show me alternatives to " + relaxed[0]["item_number"],
                    "Request a quote for " + relaxed[0]["item_number"],
                ],
                actions=_discovery_action("partial", retained, dropped, unavailable),
            )

    unavailable = _unavailable_specs(state.active_problem)
    active = _active_search_constraints(state.active_problem)
    lines = ["I couldn't establish a useful catalogue match from the requirements I could search."]
    if active:
        lines.append(
            "Searchable requirements checked: "
            + ", ".join(_CONSTRAINT_LABELS.get(name, name) for name in active) + "."
        )
    if unavailable:
        lines.append(
            "Unavailable specifications: " + "; ".join(unavailable)
            + ". Missing catalogue data does not prove that no suitable part exists."
        )
    alias_note = _material_alias_note(text, state.active_problem)
    if alias_note:
        lines.append(alias_note)
    lines.extend(_approximate_specs(state.active_problem))
    tail = _clarification_tail(state, explicit_cmd)
    if tail:
        lines.append(tail.strip())
        lines.append("If the geometry is fixed, I can also prepare an RFI for Bead confirmation.")
    else:
        lines.append(
            "If this is a custom requirement or needs Bead confirmation, I can prepare an RFI "
            "with your requirements."
        )

    save(state)
    return _response(
        state,
        "\n".join(lines) + "\n\n" + _format_requirement_summary(state.active_problem),
        [],
        actions=[{
            "type": "rfi_prefill",
            "unavailable_specs": unavailable,
            "searchable_requirements_checked": list(active),
        }],
        suggestions=["Show me other product options", "Prepare an RFI with this requirement"],
    )


def _public_evidence(evidence):
    """Expose citation metadata only; raw chunk text stays server-side."""
    return [{
        "source_title": item.get("source_title") or "Bead source",
        "source_url": item.get("source_url"),
        "content_type": item.get("content_type"),
        "chunk_index": item.get("chunk_index"),
    } for item in (evidence or []) if isinstance(item, dict)]


def _response(
    state,
    reply,
    evidence,
    products=None,
    actions=None,
    suggestions=None,
    degraded=False,
    citations="",
    llm_error=False,
):
    if getattr(state, "_just_switched", False):
        reply = "Got it - starting fresh.\n\n" + (reply or "")
        state._just_switched = False
    return {
        "session_id": state.session_id,
        "reply": reply,
        "intent": state.current_intent,
        "state": state.to_dict(),
        "rfi_sections": rfi_sections(state.active_problem),
        "evidence": evidence or [],
        "products": products or [],
        "actions": actions or [],
        "suggestions": suggestions or [],
        "degraded": bool(degraded),
        "citations": citations or "",
        "llm_error": bool(llm_error),
    }



