"""Question selection. Priority-ordered. Max 4 questions.

The RFI summary lives here so the chat reply, the sidebar, the copied RFI and
the email handoff all render the same structured requirements.
"""
from app.services.conversation.state import ProblemState

QUESTION_PRIORITY = [
    ("product_family", "What type of pin are you looking for - solid wire, hollow, end-to-end (Tandem Pin), or a pin assembly?"),
    ("application", "What is the application or industry? (e.g., medical, automotive, industrial, PCB)"),
    ("mounting", "Do you need through-hole, surface-mount, or press-fit mounting?"),
    ("pin_type", "Is the pin shape square, round, or something else?"),
    ("material", "Do you have a material preference, or should I show all available materials?"),
]

MAX_QUESTIONS = 4
STOP_THRESHOLD = 3


RFI_SECTION_PRODUCT = "Product"
RFI_SECTION_APPLICATION = "Application"
RFI_SECTION_ENVIRONMENTAL = "Environmental requirements"
RFI_SECTION_DIMENSIONAL = "Dimensional requirements"
RFI_SECTION_ENGINEERING = "Engineering confirmation"
RFI_SECTION_COMMERCIAL = "Commercial enquiry"
RFI_SECTION_ADDITIONAL = "Additional requirements"

RFI_SECTION_ORDER = (
    RFI_SECTION_PRODUCT,
    RFI_SECTION_APPLICATION,
    RFI_SECTION_ENVIRONMENTAL,
    RFI_SECTION_DIMENSIONAL,
    RFI_SECTION_ENGINEERING,
    RFI_SECTION_COMMERCIAL,
    RFI_SECTION_ADDITIONAL,
)

AWAITING_SPECIFICATION = "Awaiting specification"
ENGINEERING_CONFIRMATION = "Performance requirements require Bead engineering confirmation."
COMMERCIAL_CONFIRMATION = "Pricing, stock and lead time require Bead confirmation."

_PRODUCT_FAMILY_LABELS = {
    "hollow_pin": "Hollow pin",
    "solid_wire_pin": "Solid wire pin",
    "square_wire_pin": "Square wire pin",
    "round_wire_pin": "Round wire pin",
    "square_end_to_end_pin": "Square end-to-end (tandem) pin",
    "round_end_to_end_pin": "Round end-to-end (tandem) pin",
    "end_to_end_pin": "End-to-end (tandem) pin",
    "pin_assembly": "Pin assembly",
}

_APPLICATION_LABELS = {
    "industrial_connector": "Industrial connector",
    "industrial": "Industrial",
    "medical": "Medical",
    "automotive": "Automotive",
    "aerospace": "Aerospace",
    "pcb": "PCB",
    "overmolded": "Overmolded",
    "deutsch_compatible": "Deutsch-compatible",
    "connector": "Connector",
    "hvac": "HVAC",
    "communication": "Communication",
}

_MOUNTING_LABELS = {
    "through_hole": "Through-hole",
    "smd": "Surface mount",
    "press_fit": "Press fit",
}

# Notes are written by the conversation layer with a leading label; the label
# decides which RFI section the note belongs to.
_NOTE_PREFIX_SECTIONS = (
    ("commercial enquiry", RFI_SECTION_COMMERCIAL),
    ("pricing", RFI_SECTION_COMMERCIAL),
    ("stock", RFI_SECTION_COMMERCIAL),
    ("lead time", RFI_SECTION_COMMERCIAL),
    ("dimensional requirement", RFI_SECTION_DIMENSIONAL),
    ("environmental requirement", RFI_SECTION_ENVIRONMENTAL),
    ("temperature limit", RFI_SECTION_ENVIRONMENTAL),
    ("catalogue status", RFI_SECTION_ENGINEERING),
    ("unconfirmed requirement", RFI_SECTION_ENGINEERING),
    ("performance requirement", RFI_SECTION_ENGINEERING),
    ("requested action", RFI_SECTION_ENGINEERING),
    ("product type", RFI_SECTION_PRODUCT),
    ("custom requirement", RFI_SECTION_PRODUCT),
    ("application", RFI_SECTION_APPLICATION),
    ("mounting", RFI_SECTION_APPLICATION),
)

_NOTE_KEYWORD_SECTIONS = (
    (RFI_SECTION_COMMERCIAL, (
        "pricing", "price", "quote", "quotation", "stock", "lead time", "delivery",
        "availability", "tooling", "order", "moq",
    )),
    (RFI_SECTION_DIMENSIONAL, (
        "diameter", "length", "dimension", "width", "thickness", "square",
    )),
    (RFI_SECTION_ENVIRONMENTAL, (
        "vibration", "temperature", "thermal", "humidity", "moisture", "corrosion",
        "salt", "ingress", "chemical",
    )),
    (RFI_SECTION_ENGINEERING, (
        "engineering", "confirmation", "performance", "tolerance", "certification",
        "rohs", "catalogue match",
    )),
    (RFI_SECTION_APPLICATION, ("application", "connector", "mounting")),
)

# Labels that only repeat the section heading once the note is grouped.
_NOTE_PREFIXES_TO_STRIP = {
    RFI_SECTION_ENVIRONMENTAL: ("environmental requirement",),
    RFI_SECTION_ENGINEERING: ("unconfirmed requirement", "catalogue status"),
    RFI_SECTION_COMMERCIAL: ("commercial enquiry captured",),
    RFI_SECTION_DIMENSIONAL: ("dimensional requirement",),
}


def _is_filled(problem, field_name):
    return getattr(problem, field_name, None) is not None


def _filled_count(problem):
    return sum(1 for f, _ in QUESTION_PRIORITY if _is_filled(problem, f))


def select_next_question(problem, asked):
    if len(asked) >= MAX_QUESTIONS:
        return None
    if _filled_count(problem) >= STOP_THRESHOLD:
        return None
    for field_name, prompt in QUESTION_PRIORITY:
        if field_name in asked:
            continue
        if not _is_filled(problem, field_name):
            return {"field": field_name, "prompt": prompt}
    return None


def _humanize(value):
    text = str(value or "").strip().replace("_", " ")
    return text[:1].upper() + text[1:] if text else ""


def _provenance_marker(constraint, include_raw=True):
    marker = ""
    if constraint.source != "user_stated":
        marker += " (" + str(constraint.source) + " - please confirm)"
    raw = getattr(constraint, "raw_value", None)
    if include_raw and raw:
        marker += " (as stated: " + str(raw) + ")"
    return marker


def _format_inches(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = ("%.4f" % number).rstrip("0").rstrip(".")
    return text + " in"


def _dimension_item(problem, min_field, max_field, label):
    constraints = [
        c for c in (getattr(problem, min_field, None), getattr(problem, max_field, None))
        if c is not None
    ]
    if not constraints:
        return None
    values = []
    raw_values = []
    approximate = False
    inferred = False
    for constraint in constraints:
        value = _format_inches(constraint.value)
        if value not in values:
            values.append(value)
        raw = getattr(constraint, "raw_value", None)
        if raw and str(raw) not in raw_values:
            raw_values.append(str(raw))
        if getattr(constraint, "qualifier", None) == "approximate":
            approximate = True
        if constraint.source != "user_stated":
            inferred = True
    text = label + ": " + (" to ".join(values) if len(values) > 1 else values[0])
    if approximate:
        text += " (approximate range)"
    if raw_values:
        text += " (as stated: " + ", ".join(raw_values) + ")"
    if inferred:
        text += " (inferred - please confirm)"
    return text


def _note_section(note):
    lowered = str(note or "").strip().lower()
    for prefix, section in _NOTE_PREFIX_SECTIONS:
        if lowered.startswith(prefix):
            return section
    for section, keywords in _NOTE_KEYWORD_SECTIONS:
        if any(keyword in lowered for keyword in keywords):
            return section
    return RFI_SECTION_ADDITIONAL


def _note_text(note, section):
    text = " ".join(str(note or "").split())
    lowered = text.lower()
    for prefix in _NOTE_PREFIXES_TO_STRIP.get(section, ()):
        if lowered.startswith(prefix):
            remainder = text[len(prefix):].lstrip(" :;-")
            if remainder:
                text = remainder[0].upper() + remainder[1:]
            break
    return text


def _needs_confirmation(items, topic):
    return any(
        "confirmation" in item["text"].lower() and topic in item["text"].lower()
        for item in items
    )


def rfi_sections(problem):
    """Structured, customer-readable RFI sections for a captured problem.

    Each item carries the field and provenance the sidebar needs, and the same
    text the chat summary, copied RFI and email handoff display.
    """
    if problem is None:
        return []
    if not problem.known_fields() and not problem.freeform_notes:
        return []

    buckets = {title: [] for title in RFI_SECTION_ORDER}
    seen = set()

    def add(section, text, source="user_stated", field=None):
        text = " ".join(str(text or "").split())
        if not text:
            return
        key = text.lower().rstrip(".")
        if key in seen:
            return
        seen.add(key)
        buckets[section].append({"text": text, "source": source, "field": field})

    def constraint(name):
        return getattr(problem, name, None)

    family = constraint("product_family")
    if family is not None:
        add(
            RFI_SECTION_PRODUCT,
            "Product type: " + _PRODUCT_FAMILY_LABELS.get(str(family.value), _humanize(family.value)),
            family.source, "product_family",
        )
    item_number = constraint("item_number")
    if item_number is not None:
        add(RFI_SECTION_PRODUCT, "Item number: " + str(item_number.value), item_number.source, "item_number")
    pin_type = constraint("pin_type")
    if pin_type is not None:
        add(RFI_SECTION_PRODUCT, "Pin type: " + str(pin_type.value) + _provenance_marker(pin_type), pin_type.source, "pin_type")
    material = constraint("material")
    if material is not None:
        add(RFI_SECTION_PRODUCT, "Material: " + str(material.value) + _provenance_marker(material), material.source, "material")
    end_type = constraint("end_type")
    if end_type is not None:
        add(RFI_SECTION_PRODUCT, "End type: " + str(end_type.value) + _provenance_marker(end_type), end_type.source, "end_type")
    volume = constraint("volume")
    if volume is not None:
        add(RFI_SECTION_PRODUCT, "Estimated volume: " + str(volume.value) + _provenance_marker(volume), volume.source, "volume")

    application = constraint("application")
    if application is not None:
        label = _APPLICATION_LABELS.get(str(application.value), _humanize(application.value))
        add(RFI_SECTION_APPLICATION, label, application.source, "application")
    mounting = constraint("mounting")
    if mounting is not None:
        label = _MOUNTING_LABELS.get(str(mounting.value), _humanize(mounting.value))
        add(RFI_SECTION_APPLICATION, "Mounting: " + label, mounting.source, "mounting")

    for min_field, max_field, label in (
        ("diameter_in_min", "diameter_in_max", "Diameter"),
        ("length_in_min", "length_in_max", "Length"),
        ("square_in_min", "square_in_max", "Square"),
    ):
        text = _dimension_item(problem, min_field, max_field, label)
        if text:
            add(RFI_SECTION_DIMENSIONAL, text, "user_stated", min_field)
        elif label in ("Diameter", "Length"):
            add(
                RFI_SECTION_DIMENSIONAL,
                label + ": " + AWAITING_SPECIFICATION,
                "missing", min_field,
            )
    positions = constraint("position_count")
    if positions is not None:
        add(
            RFI_SECTION_DIMENSIONAL,
            "Connector positions: " + str(positions.value) + " (not a catalogue filter - Bead to confirm)",
            positions.source, "position_count",
        )

    for note in problem.freeform_notes:
        section = _note_section(note)
        if section == RFI_SECTION_DIMENSIONAL:
            # The dimensional placeholders above already state these gaps.
            continue
        add(section, _note_text(note, section))

    if not _needs_confirmation(buckets[RFI_SECTION_ENGINEERING], "engineering"):
        add(RFI_SECTION_ENGINEERING, ENGINEERING_CONFIRMATION, "standard")
    if not _needs_confirmation(buckets[RFI_SECTION_COMMERCIAL], "bead"):
        add(RFI_SECTION_COMMERCIAL, COMMERCIAL_CONFIRMATION, "standard")

    return [
        {"title": title, "items": buckets[title]}
        for title in RFI_SECTION_ORDER if buckets[title]
    ]


def summary(problem):
    sections = rfi_sections(problem)
    if not sections:
        return "  (nothing captured yet)"
    blocks = []
    for section in sections:
        lines = [section["title"] + ":"]
        lines.extend("  - " + item["text"] for item in section["items"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
