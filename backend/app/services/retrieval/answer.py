"""Compose grounded answers from retrieval evidence. Never invents facts."""
import logging
import re

from app.services.llm.factory import complete_with_fallback
from app.services.llm.provider import LLMError

logger = logging.getLogger(__name__)

_ITEM_NUM_RE = re.compile(r"\b([A-Z]\d{3}-\d{3,4}[A-Z]{0,3})\b")
_EXACT_SPEC_RE = re.compile(
    r"\b(contact resistance|resistance|ohm|impedance|voltage|volt|current|amp|amperage|"
    r"temperature|temp|thermal|mating cycles|durability|ul\b|rohs|reach|mil-spec|"
    r"certif\w*|weight|mass|plating|datasheet)\b",
    re.IGNORECASE,
)
_SOURCE_REF_RE = re.compile(r"\[Source\s+(\d+(?:\s*,\s*Source\s*\d+)*)\]", re.IGNORECASE)
_SOURCE_MARKER_RE = re.compile(r"\s*\[Source\s+\d+(?:\s*,\s*Source\s*\d+)*\]\s*", re.IGNORECASE)
_SOURCE_BLOCK_RE = re.compile(r"\n\s*(?:sources?|references?)\s*:.*\Z", re.IGNORECASE | re.DOTALL)
_COMMITMENT_RE = re.compile(
    r"\b(we can (?:deliver|ship|supply)|lead time is|available from stock|"
    r"guarantee(?:d)?|within \d+ (?:days|weeks)|price is|costs? \$)\b",
    re.IGNORECASE,
)

REFUSAL_UNSUPPORTED = (
    "I couldn't verify that from the Bead Electronics technical resources I can access. "
    "You can ask about Bead's swaging process, contact pin families, or materials, "
    "or share your specific pin requirements if you'd like to explore options."
)
REFUSAL_OFF_TOPIC = (
    "That's outside what I can help with here. I'm focused on Bead Electronics "
    "contact pins, connector applications, and technical specifications. "
    "Is there something in that area I can help with?"
)
REFUSAL_RELATED_OUT_OF_SCOPE = (
    "I don't have that specific information in the Bead resources I can access, "
    "but I can capture your requirement and route it to a Bead engineer who can confirm it."
)
REFUSAL_AMBIGUOUS = (
    "I want to make sure I answer the right question - are you asking about a "
    "specific part, or about Bead's general capabilities?"
)


def validate_evidence_relevance(question, evidence):
    """Validate that retrieved evidence actually supports answering the question."""
    if not evidence:
        return False, "no_evidence"

    # If the question asks for a specific technical attribute of a specific part number,
    # general educational blog chunks that never mention that part number cannot answer it.
    item_match = _ITEM_NUM_RE.search((question or "").upper())
    if item_match and _EXACT_SPEC_RE.search(question or ""):
        item_num = item_match.group(1).lower()
        mentions_item = any(item_num in (e.get("text") or "").lower() for e in evidence)
        if not mentions_item:
            return False, "exact_spec_missing"

    # Require minimum relevance score on the top chunk
    top = evidence[0]
    if "_rerank_score" in top:
        if float(top["_rerank_score"]) < 0.35:
            return False, "weak_evidence"
    elif "score" in top:
        if float(top["score"]) < 0.10:
            return False, "weak_evidence"

    return True, "ok"


def _trim_to_first_paragraphs(text, max_chars=400):
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cleaned = []
    skip_prefixes = (
        "Request a Quote", "Capabilities", "Solid Pin Configurator",
        "800.", "QUICK LINKS", "Build Your Pins", "All Categories",
        "Products", "Applications", "Markets", "Resources", "Company",
    )
    for ln in lines:
        if any(ln.startswith(p) for p in skip_prefixes):
            continue
        if len(ln) < 25 and ln.isupper():
            continue
        if len(ln) < 3:
            continue
        if not cleaned and ln and ln[0].islower():
            continue
        cleaned.append(ln)
        if sum(len(x) for x in cleaned) >= max_chars:
            break
    if not cleaned and lines:
        return lines[0][:max_chars]
    return "\n".join(cleaned)


def _extract_source_refs(text):
    refs = []
    for group in _SOURCE_REF_RE.findall(text or ""):
        refs.extend(int(n) for n in re.findall(r"\d+", group))
    return sorted(set(refs))


def _strip_source_markers(text):
    cleaned = _SOURCE_BLOCK_RE.sub("", text or "")
    return _SOURCE_MARKER_RE.sub(" ", cleaned).strip()


def _degraded_answer(reason):
    if reason == "llm_unavailable":
        return (
            "I couldn't generate an AI-synthesized answer right now because the language model "
            "is unavailable. I found relevant Bead material; open the linked source below for "
            "the exact wording."
        )
    return (
        "I'm in retrieval-only mode, so I won't paste raw document text. Open the linked "
        "source below for the exact wording."
    )


def _format_citations(evidence):
    seen = set()
    lines = []
    for e in evidence:
        url = e.get("source_url")
        title = e.get("source_title", url)
        if url in seen:
            continue
        seen.add(url)
        lines.append("  - " + str(title) + "\n    " + str(url))
    return "\n".join(lines) if lines else "  (no sources)"


def source_tier(item):
    content_type = str(item.get("content_type") or "").lower()
    url = str(item.get("source_url") or "").lower()
    if content_type in ("main_site", "category") or "catalog.beadelectronics.com" in url:
        return "verified Bead documentation"
    if content_type == "blog" or "/blog/" in url:
        return "Bead-published engineering context, not a product specification"
    return "Bead-published resource"


def _build_context(evidence):
    blocks = []
    for i, item in enumerate(evidence, 1):
        blocks.append(
            "[Source " + str(i) + "] " + str(item.get("source_title") or "Untitled source")
            + "\nURL: " + str(item.get("source_url") or "not supplied")
            + "\nSource type: " + source_tier(item)
            + "\n" + str(item.get("text") or "")
        )
    return "\n\n---\n\n".join(blocks)


def _answer_is_supported(answer, evidence_count):
    if _COMMITMENT_RE.search(answer):
        return False
    refs = _extract_source_refs(answer)
    if not refs and "in general" not in answer.lower():
        return False
    return all(1 <= n <= evidence_count for n in refs)


def compose_qa_answer(question, evidence, use_llm=True):
    is_relevant, reason = validate_evidence_relevance(question, evidence)
    if not is_relevant:
        refusal = REFUSAL_RELATED_OUT_OF_SCOPE if reason == "exact_spec_missing" else REFUSAL_UNSUPPORTED
        return {
            "answer": refusal,
            "citations": "",
            "evidence": [],
            "source_refs": [],
            "refused": True,
            "degraded": False,
        }

    citations = _format_citations(evidence)

    if not use_llm:
        return {
            "answer": _degraded_answer("retrieval_only"),
            "citations": citations,
            "evidence": evidence,
            "source_refs": [],
            "refused": False,
            "degraded": True,
        }

    context = _build_context(evidence)

    system = (
        "You are a technical assistant for Bead Electronics, a custom contact pin manufacturer. "
        "For Bead-specific claims, use only the supplied sources and their source type. "
        "You may explain general engineering principles in your own words, but introduce them "
        "with 'In general' and never attribute them to Bead unless a source supports that. "
        "Never state prices, firm lead times, sample availability, custom feasibility, "
        "certifications, or exact product specifications unless the supplied source explicitly "
        "states them. If the supplied sources only cover part of the question, answer only "
        "the supported portion with inline citations and clearly state which part is not "
        "covered in the available Bead resources without inventing specifications or "
        "manufacturing details. For commercial requests, recommend an RFI instead of making a commitment. "
        "Write naturally: a short question gets a concise answer, a comparison gets structure. "
        "Cite source-supported claims inline like [Source 1], one marker per claim. "
        "Do not group citations and do not add a Sources list; the UI shows links."
    )
    user = "Question: " + question + "\n\nSources:\n" + context + "\n\nAnswer:"

    llm_failed = False
    try:
        answer = complete_with_fallback(system=system, user=user, temperature=0.2, max_tokens=400)
    except LLMError as exc:
        logger.warning("QA answer synthesis failed: %s", type(exc).__name__)
        answer = ""
        llm_failed = True
    except Exception as exc:
        logger.warning("Unexpected error during QA synthesis: %s", type(exc).__name__)
        answer = ""
        llm_failed = True

    if not answer or len(answer.strip()) < 20:
        return {
            "answer": _degraded_answer("llm_unavailable"),
            "citations": citations,
            "evidence": evidence,
            "source_refs": [],
            "refused": False,
            "degraded": True,
            "llm_error": llm_failed,
        }

    cleaned = answer.strip()
    if not _answer_is_supported(cleaned, len(evidence)):
        return {
            "answer": compose_refusal("related"),
            "citations": "",
            "evidence": [],
            "source_refs": [],
            "refused": True,
            "degraded": False,
            "llm_error": True,
        }

    source_refs = _extract_source_refs(cleaned)
    return {
        "answer": _strip_source_markers(cleaned),
        "citations": citations,
        "evidence": evidence,
        "source_refs": source_refs,
        "refused": False,
        "degraded": False,
    }


def compose_refusal(kind="unsupported"):
    if kind == "off_topic":
        return REFUSAL_OFF_TOPIC
    if kind == "related":
        return REFUSAL_RELATED_OUT_OF_SCOPE
    if kind == "ambiguous":
        return REFUSAL_AMBIGUOUS
    return REFUSAL_UNSUPPORTED
