"""Rule-based intent classifier."""
import re

from app.services.catalog_codes import has_reference

INTENTS = ["discover", "qa", "compare", "rfi", "escalate", "off_topic"]

PATTERNS = {
    "compare": [
        r"\bcompare\b", r"\bversus\b", r"\bvs\.?\b",
        r"difference between", r"which one (is|would)",
    ],
    "rfi": [
        r"\b(rfq|rfi|quote|quotation|sample|samples|order)\b",
        r"\b\d{3,}\s*(pieces|units|pcs|parts)\b",
        r"\bvolume\b",
        r"how much (would|does|do)",
        r"\bpricing\b", r"\bprice\b",
        r"\b(lead time|delivery time|availability|available from stock|stock availability)\b",
        r"\bcustom (?:contact )?(?:quote|product|pin|design|feasibility)\b",
        r"\btooling (?:cost|charge)\b",
    ],
    "escalate": [
        # explicit human-request phrases
        r"\bspeak to (a )?(human|person|someone|engineer|sales|rep|representative)\b",
        r"\btalk to (a )?(human|person|someone|engineer|sales|rep|representative)\b",
        r"\bcontact (a )?(human|person|someone|engineer|sales|rep|representative)\b",
        # direct contact intent
        r"\bi want to (contact|reach|talk to|speak to|get in touch)\b",
        r"\bi('?d| would) like to (contact|reach|talk to|speak to|get in touch)\b",
        r"\bhow (do|can) i (contact|reach|talk to|speak to|get in touch)\b",
        r"\b(contact|reach) (you|bead|sales|support|your team|us)\b",
        r"\bget in touch\b",
        r"\bhow to (contact|reach)\b",
        r"\bcustomer service\b",
        r"\b(a )?(human|real person|representative|rep)\b",
        r"\bemail (address|contact)\b",
        r"\bphone (number)?\b",
        r"\b(contact|support) (info|information)\b",
    ],
    "qa": [
        r"^(what|which|who|when|where|why|how|does|do|can|is|are|will|would)\b",
        r"\?$",
        r"\btell me about\b",
        r"\bexplain\b",
    ],
    "discover": [
        r"\bi (need|want|am looking for|'m looking for|require)\b",
        r"\bfind (me|a|an)\b",
        r"\bshow me\b",
        r"\blooking for\b",
        r"\bsearch(ing)? for\b",
        r"\bdo you (have|make|offer|sell|carry)\b",
        r"\bhelp me (find|choose|pick)\b",
    ],
    "off_topic": [
        r"\b(weather|stock price|revenue|politics|sports|recipe)\b",
        r"\b(your|the) (company'?s?|bead'?s) revenue\b",
        r"\bhow much (money|profit|revenue)\b",
    ],
}

BEAD_KEYWORDS = [
    "pin", "connector", "contact", "terminal", "material",
    "tandem", "hollow", "solid", "square", "round",
    "medical", "automotive", "hollow", "overmold", "pcb",
]

ITEM_NUMBER_RE = re.compile(r"\b[A-Z]\d{3}-\d{3,4}[A-Z]{0,3}\b")

CUSTOM_INQUIRY_PATTERNS = [
    r"\bcustom (?:contact )?(?:pin|product|part|component|design)\b",
    r"\b(?:no|without|haven'?t found|can'?t find|couldn'?t find)\b.{0,50}\bexact (?:catalog(?:ue)? )?match\b",
    r"\b(?:organi[sz]e|prepare|compile|create|submit)\b.{0,80}\b(?:requirements?|inquiry|enquiry|rfi|rfq)\b",
    r"\bsales or engineering team\b",
]


# Natural-language ways of asking for alternative products. These are detected
# separately from the coarse intent label because requests such as "I'd like to
# explore other similar options - can you suggest alternatives?" read as
# questions (they end with "?") yet must reach the catalogue alternative search.
ALTERNATIVE_PATTERNS = [
    r"\balternatives?\b",
    r"\b(?:other|more|additional|similar|comparable|equivalent|closest|nearest)\s+"
    r"(?:[a-z0-9-]+\s+){0,3}(?:options?|products?|parts?|pins?|choices?|candidates?|items?|matches?)\b",
    r"\b(?:products?|parts?|pins?|options?|items?|something|anything|others?)\s+"
    r"(?:that\s+(?:are|is)\s+)?(?:like|similar\s+to)\b",
    r"\bsimilar\s+to\b",
    r"\bcomparables?\b",
    r"\bequivalents?\b",
    r"\bvariants?\b",
    r"\bexplore\s+(?:the\s+)?(?:other\s+)?(?:options?|alternatives?|products?|parts?|range)\b",
    r"\b(?:close|similar|nearest)\s+matches?\b",
]


def is_alternative_request(text):
    """True when the message asks for catalogue alternatives to a product."""
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    return any(re.search(pattern, lowered) for pattern in ALTERNATIVE_PATTERNS)


def classify(text):

    if not text or not text.strip():
        return "off_topic"
    lowered = text.lower().strip()

    # Off-topic first
    for pattern in PATTERNS["off_topic"]:
        if re.search(pattern, lowered):
            return "off_topic"

    # Escalate (contact/support) — checked before others to catch "I want to contact you"
    for pattern in PATTERNS["escalate"]:
        if re.search(pattern, lowered):
            return "escalate"

    if any(re.search(pattern, lowered) for pattern in CUSTOM_INQUIRY_PATTERNS):
        return "rfi"

    compare_requested = any(re.search(pattern, lowered) for pattern in PATTERNS["compare"])
    if compare_requested and (has_reference(text) or bool(ITEM_NUMBER_RE.search(text.upper()))):
        return "compare"

    # Product discovery must win over generic question markers such as a
    # trailing "?"; otherwise catalogue requests are diverted into Q&A.
    for pattern in PATTERNS["discover"]:
        if re.search(pattern, lowered):
            return "discover"

    # Then all other intents in pattern order
    for intent, regexes in PATTERNS.items():
        if intent == "off_topic":
            continue
        if intent == "escalate":
            continue  # already checked
        if intent == "compare" and not has_reference(text):
            continue
        for pattern in regexes:
            if re.search(pattern, lowered):
                return intent

    # Safe default
    if any(w in lowered for w in BEAD_KEYWORDS):
        return "discover"

    return "discover"
