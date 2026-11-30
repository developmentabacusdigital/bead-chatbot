"""Main conversation turn handler."""
import logging
import re

from app.services.conversation.state import get_or_create, save
from app.services.conversation.intents import classify
from app.services.conversation.constraints import (
    extract_into_state, extract_item_number, extract_product_family, extract_pin_type,
    extract_application,
)
from app.services.conversation.questions import select_next_question, summary
from app.services.retrieval.vector_store import search as vsearch, rerank
from app.services.retrieval.product_search import (
    search_products, _load_products, _ci_match, _range_match, _to_float, _family_matches,
    catalog_has_position_counts, _parse_position_count,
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
    r"custom (?:product|pin|design|feasibility)|tooling cost|stock availability)\b",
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


def _find_product(item_number):
    catalog = _load_products()
    num_upper = item_number.upper()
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


def _handle_compare(state, text):
    item_nums = re.findall(r"\b([A-Z]\d{3}-\d{3,4}[A-Z]{0,3})\b", text.upper())
    if len(item_nums) < 2:
        return _response(state,
            "I can compare two Bead products if you give me their item numbers. "
            "For example: 'compare W018-584AC and W020-431AC'.",
            [],
            suggestions=["Compare W018-584AC and W020-431AC", "Compare W025-048AC and W025-051AC"])

    seen, unique = set(), []
    for n in item_nums:
        if n not in seen:
            seen.add(n)
            unique.append(n)
    if len(unique) < 2:
        return _response(state, "I need two different item numbers to compare.", [])

    a_num, b_num = unique[0], unique[1]
    a, b = _find_product(a_num), _find_product(b_num)

    if a is None and b is None:
        return _response(state, "I couldn't find " + a_num + " or " + b_num + " in the Bead catalog.", [])
    if a is None:
        return _response(state, "I found " + b_num + " but not " + a_num + " in the Bead catalog.", [])
    if b is None:
        return _response(state, "I found " + a_num + " but not " + b_num + " in the Bead catalog.", [])

    rows = []
    differences = 0
    matches = 0
    unknown = 0
    for key, label in COMPARE_FIELDS:
        raw_a, raw_b = a.get(key), b.get(key)
        a_known = raw_a is not None and str(raw_a).strip() != ""
        b_known = raw_b is not None and str(raw_b).strip() != ""
        av = str(raw_a).strip() if a_known else "Not listed"
        bv = str(raw_b).strip() if b_known else "Not listed"
        is_unknown = not a_known or not b_known
        same = (not is_unknown and av.lower() == bv.lower())
        # Skip item_number entirely from counts - it's an identity field,
        # not a spec. Missing specs are never counted as matches.
        if key != "item_number":
            if is_unknown:
                unknown += 1
            elif same:
                matches += 1
            else:
                differences += 1
        rows.append({
            "field": key, "label": label, "a": av, "b": bv,
            "same": same, "unknown": is_unknown,
        })

    lines = [
        "Comparing " + a_num + " and " + b_num + ":",
        "",
        "  - " + str(matches) + " published field(s) match",
        "  - " + str(differences) + " published field(s) differ",
        "  - " + str(unknown) + " field(s) are not listed in the catalog extract",
    ]
    meaningful = [r for r in rows if not r["same"] and not r["unknown"] and r["field"] != "item_number"]
    if meaningful:
        lines.append("")
        lines.append("Key differences:")
        for r in meaningful[:6]:
            lines.append("  - " + r["label"] + ":  " + a_num + " = " + str(r["a"])
                         + "   |   " + b_num + " = " + str(r["b"]))

    save(state)
    return _response(state, "\n".join(lines), [], products=[a, b],
        actions=[{
            "type": "comparison", "rows": rows, "a": a, "b": b,
            "counts": {"matches": matches, "differences": differences, "unknown": unknown},
        }],
        suggestions=[
            "Show me alternatives to " + a_num,
            "Request a quote for " + a_num,
            "Compare " + a_num + " with another product",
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


def _numeric_spec(product, field):
    key = {
        "length_in": "_length_num",
        "square_in": "_square_num",
        "diameter_in": "_diameter_num",
    }.get(field)
    return product.get(key) if key else None


def _match_kind(product, base, hc):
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

    numeric_fields = (
        ("length_in", hc["length_lo"] is not None or hc["length_hi"] is not None),
        ("square_in", hc["square_lo"] is not None or hc["square_hi"] is not None),
        ("diameter_in", hc["dia_lo"] is not None or hc["dia_hi"] is not None),
    )
    for field, has_hard_bound in numeric_fields:
        if not _known(base.get(field)):
            continue
        if not _known(product.get(field)):
            return "partial"
        saw_shared = True
        pv = _numeric_spec(product, field)
        bv = _numeric_spec(base, field)
        if pv is None or bv is None:
            continue
        if abs(pv - bv) < 1e-9:
            exact_fields += 1
        elif not has_hard_bound and bv and abs(pv - bv) / abs(bv) <= 0.10:
            approximate = True
        else:
            return "partial"

    if approximate:
        return "approximate"
    if saw_shared and exact_fields:
        return "exact"
    return "partial"


def _handle_alternatives(state, text):
    item_num = extract_item_number(text)
    base = None
    if item_num:
        base = _find_product(item_num)
    if base is None and state.active_problem.item_number is not None:
        base = _find_product(state.active_problem.item_number.value)
    if base is None:
        return _response(state,
            "Which product should I find alternatives for? Give me an item number like W018-584AC.",
            [],
            suggestions=["Alternatives to W018-584AC", "Alternatives to W020-431AC"])

    # Extract any new constraints from the current message (e.g. "alternatives in C26000")
    extract_into_state(text, state.active_problem)
    hc = _active_hard_constraints(state.active_problem)

    catalog = _load_products()

    def score(p):
        if p.get("item_number") == base.get("item_number"):
            return -1
        if not _satisfies_hard_constraints(p, hc):
            return -1
        s = 0
        if p.get("pin_type") and base.get("pin_type") and p["pin_type"] == base["pin_type"]:
            s += 10
        if p.get("material") and base.get("material") and p["material"] == base["material"]:
            s += 5
        if p.get("end_type") and base.get("end_type") and p["end_type"] == base["end_type"]:
            s += 2
        if p.get("square_in") and base.get("square_in") and p["square_in"] == base["square_in"]:
            s += 1
        if p.get("diameter_in") and base.get("diameter_in") and p["diameter_in"] == base["diameter_in"]:
            s += 1
        return s

    scored = []
    for p in catalog:
        s = score(p)
        if s < 0:
            continue
        public = {k: v for k, v in p.items() if not k.startswith("_")}
        scored.append((s, _match_kind(p, base, hc), public))

    rank = {"exact": 0, "partial": 1, "approximate": 2}
    scored.sort(key=lambda x: (rank[x[1]], -x[0], x[2].get("item_number", "")))
    top = [entry[2] for entry in scored[:5]]
    kind_counts = {
        "exact": sum(1 for entry in scored if entry[1] == "exact"),
        "partial": sum(1 for entry in scored if entry[1] == "partial"),
        "approximate": sum(1 for entry in scored if entry[1] == "approximate"),
        "incompatible": 0,
    }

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
        reason = (" matching your active constraints (" + ", ".join(active_desc) + ")") if active_desc else ""
        save(state)
        return _response(
            state,
            "I couldn't find compatible alternatives to " + base["item_number"] + reason
            + ". I'm not offering approximate matches that would violate your stated requirements.",
            [],
            actions=[{"type": "rfi_prefill", "match_counts": kind_counts}],
        )

    reply = (
        "Here are compatible alternatives to " + base["item_number"] + " ("
        + _display(base.get("pin_type")) + ", " + _display(base.get("material"))
        + "):\n\n" + _format_product_cards(top)
        + "\n\nMatch labels: " + str(kind_counts["exact"]) + " exact, "
        + str(kind_counts["partial"]) + " partial, "
        + str(kind_counts["approximate"]) + " approximate. "
        + "Incompatible products are excluded. Approximate here means close dimensional "
        "similarity with no explicit conflicting requirement. Please confirm exact "
        "specifications with Bead before selection."
    )

    save(state)
    return _response(state, reply, [], products=top,
        actions=[{
            "type": "alternatives_summary",
            "compatibility": "compatible",
            "constraints": [k for k, v in hc.items() if v is not None],
            "match_counts": kind_counts,
            "product_match_kinds": {entry[2]["item_number"]: entry[1] for entry in scored[:5]},
        }],
        suggestions=[
            "Compare " + base["item_number"] + " and " + top[0]["item_number"],
            "Show me products like " + top[0]["item_number"],
        ])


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

    if intent == "discover" and re.search(r"\b(similar|alternatives?|like)\b", text.lower()):
        return _handle_alternatives(state, text)

    extract_into_state(text, state.active_problem)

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
            qvec = _embed([text])[0]
            raw = vsearch(qvec, top_k=8)
            evidence = rerank(text, raw, top_k=4)
            evidence = [e for e in evidence if e["_rerank_score"] > 0.35]
        except Exception as exc:
            logger.exception("QA retrieval failed: %s", exc)
            evidence = []

        if not evidence:
            return _response(state, compose_refusal("related"), [], suggestions=[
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

        products = search_products(state.active_problem, limit=5)
        if products:
            save(state)
            heading = "I found " + str(len(products)) + " product(s) matching your requirements:"
            body = _format_product_cards(products)
            tail = ""
            if not explicit_cmd:
                next_q = select_next_question(state.active_problem, state.questions_asked)
                if next_q:
                    tail = "\n\nTo narrow this down: " + next_q["prompt"]
                    state.questions_asked.append(next_q["field"])
                    save(state)
            if (state.active_problem.position_count is not None
                    and not catalog_has_position_counts()):
                tail += "\n\n(Note: connector position count is saved for your RFI summary; the current catalog extract does not include that field.)"

            product_suggestions = []
            if len(products) >= 2:
                product_suggestions.append(
                    "Compare " + products[0]["item_number"] + " and " + products[1]["item_number"])
            product_suggestions.append("Show me alternatives to " + products[0]["item_number"])
            product_suggestions.append("Request a quote for " + products[0]["item_number"])

            return _response(state, heading + "\n" + body + tail, [],
                             products=products, suggestions=product_suggestions)

        relaxed = _relaxed_search(state.active_problem, limit=5)
        if relaxed:
            save(state)
            heading = "I relaxed some filters to find these products:"
            return _response(state,
                heading + "\n" + _format_product_cards(relaxed) + "\n\nYou can refine this or request an RFI.",
                [], products=relaxed,
                suggestions=[
                    "Show me alternatives to " + relaxed[0]["item_number"],
                    "Request a quote for " + relaxed[0]["item_number"],
                ])

    if explicit_cmd:
        return _response(state,
            "I couldn't find products matching that description in the Bead catalog. "
            "Try being more specific, or tell me the pin family (hollow, solid wire, "
            "end-to-end, or pin assembly).",
            [],
            suggestions=[
                "Show me hollow pin products",
                "Show me square tandem pins",
                "Show me end-to-end pins",
            ])

    next_q = select_next_question(state.active_problem, state.questions_asked)
    if next_q:
        state.questions_asked.append(next_q["field"])
        save(state)
        return _response(state, next_q["prompt"], [])

    save(state)
    return _response(state,
        "I've captured these requirements but couldn't find a match.\n\n"
        + _format_requirement_summary(state.active_problem),
        [],
        actions=[{"type": "rfi_prefill"}])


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
        "evidence": evidence or [],
        "products": products or [],
        "actions": actions or [],
        "suggestions": suggestions or [],
        "degraded": bool(degraded),
        "citations": citations or "",
        "llm_error": bool(llm_error),
    }



