"""Chat API. Thin HTTP wrapper around app.services.conversation.engine."""
from email.message import EmailMessage
import json
import logging
import os
import re
import smtplib
import urllib.parse
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.conversation.engine import handle_turn
from app.services.llm import factory as llm_factory
from app.services.retrieval.product_search import PUBLIC_PRODUCT_FIELDS
from app.services.conversation.state import (
    ConversationState, get_or_create, all_sessions, _SESSIONS,
)

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_HEADER_UNSAFE_RE = re.compile(r"[\r\n]")

router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str
    state: Optional[dict] = None


class ProductInfo(BaseModel):
    item_number: str
    pin_type: Optional[str] = None
    material: Optional[str] = None
    end_type: Optional[str] = None
    feature_type: Optional[str] = None
    staking_end_type: Optional[str] = None
    contact_end_type: Optional[str] = None
    length_in: Optional[str] = None
    square_in: Optional[str] = None
    diameter_in: Optional[str] = None
    feature_width_in: Optional[str] = None
    feature_diameter_in: Optional[str] = None
    staking_diameter_in: Optional[str] = None
    contact_diameter_in: Optional[str] = None
    staking_hole_diameter_in: Optional[str] = None
    contact_hole_diameter_in: Optional[str] = None
    source_url: Optional[str] = None
    source_title: Optional[str] = None
    missing_fields: list[str] = []
    incomplete: bool = False


class EvidenceInfo(BaseModel):
    source_title: Optional[str] = None
    source_url: Optional[str] = None
    content_type: Optional[str] = None
    chunk_index: Optional[int] = None


class RfiSectionItem(BaseModel):
    text: str
    source: str
    field: Optional[str] = None


class RfiSection(BaseModel):
    title: str
    items: list[RfiSectionItem] = []


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    intent: Optional[str]
    state: dict
    rfi_sections: list[RfiSection] = []
    evidence: list[EvidenceInfo]
    products: list[ProductInfo]
    actions: list
    suggestions: list = []
    degraded: bool = False
    citations: str = ""
    llm_error: bool = False
    warnings: list[str] = []


class RfiRequest(BaseModel):
    contact_name: str = Field(..., min_length=1, max_length=120)
    contact_email: str = Field(..., min_length=3, max_length=254)
    company: Optional[str] = Field(default=None, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=40)
    notes: Optional[str] = Field(default=None, max_length=2000)
    summary: str = Field(..., min_length=1, max_length=4000)
    requirements: Optional[dict] = None
    session_id: Optional[str] = None


class RfiResponse(BaseModel):
    status: str
    submitted: bool
    reference_id: str
    recipient: str
    subject: str
    body: str
    mailto_url: str
    message: str


def _clean_text(value):
    if isinstance(value, (str, int, float, bool)):
        text = str(value).strip()
        return text or None
    return None


def _safe_http_url(value):
    text = _clean_text(value)
    if text and text.lower().startswith(("http://", "https://")):
        return text
    return None


def _normalize_products(raw_products):
    products = []
    warnings = []
    malformed = 0
    incomplete = []

    for raw in raw_products if isinstance(raw_products, list) else []:
        if not isinstance(raw, dict):
            malformed += 1
            continue
        item_number = _clean_text(raw.get("item_number"))
        if not item_number:
            malformed += 1
            continue
        data = {"item_number": item_number}
        for field in PUBLIC_PRODUCT_FIELDS:
            if field != "item_number":
                data[field] = _clean_text(raw.get(field))
        data["source_url"] = _safe_http_url(raw.get("source_url"))
        data["source_title"] = "Bead catalog: " + item_number
        missing = [field for field in ("pin_type", "material", "length_in", "diameter_in")
                   if data.get(field) is None]
        data["missing_fields"] = missing
        data["incomplete"] = bool(missing)
        if missing:
            incomplete.append(item_number)
        products.append(ProductInfo(**data))

    if malformed:
        warnings.append(str(malformed) + " malformed product record(s) were excluded.")
    if incomplete:
        warnings.append(
            "Some catalog records do not list all specifications; missing values are shown as 'Not listed'."
        )
    return products, warnings


def _normalize_evidence(raw_evidence):
    evidence = []
    for raw in raw_evidence if isinstance(raw_evidence, list) else []:
        if not isinstance(raw, dict):
            continue
        chunk_index = raw.get("chunk_index")
        evidence.append(EvidenceInfo(
            source_title=_clean_text(raw.get("source_title")),
            source_url=_safe_http_url(raw.get("source_url")),
            content_type=_clean_text(raw.get("content_type")),
            chunk_index=chunk_index if isinstance(chunk_index, int) else None,
        ))
    return evidence


def _rehydrate_state(session_id: Optional[str], state_dict: Optional[dict]):
    """
    Rebuild a ConversationState from a client-sent dict.
    This is the stateless-server pattern: the client holds state across turns,
    the server rebuilds it on each request.
    """
    embedded_sid = None
    if isinstance(state_dict, dict):
        raw_sid = state_dict.get("session_id")
        if isinstance(raw_sid, str) and raw_sid.strip():
            embedded_sid = raw_sid.strip()

    sid = (session_id.strip() if isinstance(session_id, str) and session_id.strip() else None) or embedded_sid or str(uuid.uuid4())
    state = ConversationState(session_id=sid)

    if isinstance(state_dict, dict):
        ap = state_dict.get("active_problem")
        if isinstance(ap, dict):
            valid_fields = set(state.active_problem.__dataclass_fields__.keys())
            for field_name, c in ap.items():
                if field_name not in valid_fields:
                    continue
                if field_name == "freeform_notes":
                    if isinstance(c, list):
                        state.active_problem.freeform_notes = c
                    continue
                if (isinstance(c, dict) and isinstance(c.get("value"), (str, int, float, bool))):
                    state.active_problem.set(
                        field_name,
                        c["value"],
                        source=c.get("source", "user_stated"),
                        confidence=c.get("confidence", "high"),
                        unit=c.get("unit"),
                        raw_value=c.get("raw_value"),
                        qualifier=c.get("qualifier"),
                    )
        if isinstance(state_dict.get("questions_asked"), list):
            state.questions_asked = state_dict["questions_asked"]
        if isinstance(state_dict.get("turn_count"), int):
            state.turn_count = state_dict["turn_count"]
        if isinstance(state_dict.get("previous_problems"), list):
            state.previous_problems = state_dict["previous_problems"]
        if isinstance(state_dict.get("current_intent"), str):
            state.current_intent = state_dict["current_intent"]

    _SESSIONS[sid] = state
    return state


@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="message cannot be empty")

    # Client-held state: rebuild session on the fly when state is supplied,
    # or reuse/create session by session_id without clobbering existing state.
    effective_sid = req.session_id
    if req.state is not None:
        rehydrated = _rehydrate_state(req.session_id, req.state)
        effective_sid = rehydrated.session_id

    result = dict(handle_turn(effective_sid, req.message))
    products, warnings = _normalize_products(result.get("products"))
    result["products"] = products
    result["evidence"] = _normalize_evidence(result.get("evidence"))
    result["warnings"] = warnings
    return result


@router.get("/session/{session_id}")
def get_session(session_id: str):
    sessions = all_sessions()
    if session_id not in sessions:
        raise HTTPException(status_code=404, detail="session not found")
    return sessions[session_id].to_dict()


@router.post("/reset/{session_id}")
def reset_session(session_id: str):
    sessions = all_sessions()
    if session_id in sessions:
        del sessions[session_id]
    new_state = get_or_create()
    return {"new_session_id": new_state.session_id}


@router.post("/rfi", response_model=RfiResponse)
def submit_rfi(req: RfiRequest):
    name = _HEADER_UNSAFE_RE.sub(" ", req.contact_name).strip()
    email = _HEADER_UNSAFE_RE.sub("", req.contact_email).strip()
    company = _HEADER_UNSAFE_RE.sub(" ", req.company).strip() if req.company else ""
    phone = _HEADER_UNSAFE_RE.sub(" ", req.phone).strip() if req.phone else ""
    summary_text = req.summary.strip()
    notes_text = (req.notes or "").strip()

    if not name:
        raise HTTPException(status_code=422, detail="contact_name is required")
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="contact_email must be a valid email address")
    if not summary_text:
        raise HTTPException(status_code=422, detail="summary is required")

    recipient = os.environ.get("BEAD_RFI_RECIPIENT", "info@beadelectronics.com").strip()
    if not _EMAIL_RE.match(recipient):
        recipient = "info@beadelectronics.com"

    ref_id = "RFI-" + str(uuid.uuid4())[:8].upper()
    subject = f"Bead Electronics RFI ({ref_id}) - {name}" + (f" ({company})" if company else "")

    mailto_lines = [
        f"Reference: {ref_id}",
        f"Contact Name: {name}",
        f"Contact Email: {email}",
    ]
    if company:
        mailto_lines.append(f"Company: {company}")
    if phone:
        mailto_lines.append(f"Phone: {phone}")
    mailto_lines.extend(["", "Captured Requirements:", summary_text])
    if notes_text:
        mailto_lines.extend(["", "Additional Notes:", notes_text])
    mailto_lines.extend(["", "(Generated by the Bead Electronics Product Assistant)"])
    mailto_body = "\n".join(mailto_lines)

    body = mailto_body
    if req.requirements:
        try:
            requirements_text = json.dumps(req.requirements, sort_keys=True, default=str)[:1200]
        except (TypeError, ValueError):
            requirements_text = str(req.requirements)[:1200]
        body += "\n\nStructured Requirements (server-side only):\n" + requirements_text

    mailto_url = (
        f"mailto:{recipient}?subject="
        + urllib.parse.quote(subject)
        + "&body="
        + urllib.parse.quote(mailto_body)
    )

    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_port_raw = os.environ.get("SMTP_PORT", "587").strip()
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASSWORD", "").strip()
    smtp_from = os.environ.get("SMTP_FROM", smtp_user or recipient).strip()

    if not smtp_host:
        return RfiResponse(
            status="prepared",
            submitted=False,
            reference_id=ref_id,
            recipient=recipient,
            subject=subject,
            body=mailto_body,
            mailto_url=mailto_url,
            message=(
                "RFI prepared for manual email handoff. Automated server-side email "
                "delivery is not configured (missing SMTP_HOST)."
            ),
        )

    try:
        smtp_port = int(smtp_port_raw)
    except ValueError:
        smtp_port = 587

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_from
    msg["To"] = recipient
    msg["Reply-To"] = email
    msg.set_content(body)

    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                server.starttls()
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
    except Exception as exc:
        logger.error("RFI SMTP delivery failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail="Automated RFI email delivery failed; please use the manual email handoff link.",
        ) from exc

    return RfiResponse(
        status="submitted",
        submitted=True,
        reference_id=ref_id,
        recipient=recipient,
        subject=subject,
        body=mailto_body,
        mailto_url=mailto_url,
        message=f"RFI {ref_id} submitted to {recipient}.",
    )


@router.get("/health")
def health():
    try:
        provider = llm_factory.provider_name()
    except Exception:
        provider = "unavailable"
    return {"status": "ok", "provider": provider}
