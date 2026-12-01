"""Regression tests for the structured RFI summary."""
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.conversation.engine import handle_turn
from app.services.conversation.questions import (
    AWAITING_SPECIFICATION,
    rfi_sections,
    summary,
)
from app.services.conversation.state import ProblemState, get_or_create

client = TestClient(app)

REPO_ROOT = Path(__file__).resolve().parents[2]

CUSTOM_PROMPT = (
    "I'm looking for a custom contact pin for an industrial connector application. I need a "
    "specific pin diameter and length, and the component must withstand vibration and elevated "
    "operating temperatures. I haven't found an exact match in the catalogue. Can you help me "
    "organise these requirements into an inquiry for your sales or engineering team?"
)


def _sections(result):
    return {
        section["title"]: [item["text"] for item in section["items"]]
        for section in result["rfi_sections"]
    }


def test_chat_summary_uses_structured_sections_instead_of_repeated_notes():
    reply = handle_turn(None, CUSTOM_PROMPT)["reply"]

    for heading in (
        "Product:",
        "Application:",
        "Environmental requirements:",
        "Dimensional requirements:",
        "Engineering confirmation:",
        "Commercial enquiry:",
    ):
        assert heading in reply

    assert "Note:" not in reply
    assert "Industrial connector" in reply
    assert "Component must withstand vibration" in reply
    assert "Component must withstand elevated operating temperatures" in reply
    assert "Diameter: " + AWAITING_SPECIFICATION in reply
    assert "Length: " + AWAITING_SPECIFICATION in reply
    assert "Bead engineering confirmation" in reply
    assert "Bead confirmation" in reply
    # A prepared RFI is never reported as submitted.
    assert "submitted" not in reply.lower()


def test_sections_group_requirements_under_customer_readable_headings():
    sections = _sections(handle_turn(None, CUSTOM_PROMPT))

    assert sections["Product"] == [
        "Product type: Contact pin",
        "Custom requirement: customer requested a custom contact pin",
    ]
    assert sections["Application"] == ["Industrial connector"]
    assert sections["Environmental requirements"] == [
        "Component must withstand vibration",
        "Component must withstand elevated operating temperatures",
    ]
    assert sections["Dimensional requirements"] == [
        "Diameter: " + AWAITING_SPECIFICATION,
        "Length: " + AWAITING_SPECIFICATION,
    ]
    assert "Bead engineering confirmation" in " ".join(sections["Engineering confirmation"])
    assert "Bead confirmation" in " ".join(sections["Commercial enquiry"])

    flat = [text for items in sections.values() for text in items]
    assert len(flat) == len(set(flat))


def test_duplicate_notes_are_consolidated():
    problem = ProblemState()
    problem.set("application", "industrial_connector")
    problem.add_note("Environmental requirement: component must withstand vibration")
    problem.add_note("Environmental requirement: component must withstand vibration.")

    sections = {section["title"]: [i["text"] for i in section["items"]]
                for section in rfi_sections(problem)}

    assert sections["Environmental requirements"] == ["Component must withstand vibration"]
    assert summary(problem).count("must withstand vibration") == 1


def test_chat_summary_and_structured_sections_share_the_same_text():
    result = handle_turn(None, CUSTOM_PROMPT)
    state = get_or_create(result["session_id"])
    chat_summary = summary(state.active_problem)

    assert chat_summary.strip() in result["reply"]

    # The same text the sidebar, copied RFI and email handoff render.
    rendered = "\n\n".join(
        section["title"] + ":\n"
        + "\n".join("  - " + item["text"] for item in section["items"])
        for section in result["rfi_sections"]
    )
    assert rendered == chat_summary


def test_supplied_dimensions_replace_the_awaiting_specification_placeholders():
    first = handle_turn(None, CUSTOM_PROMPT)
    second = handle_turn(
        first["session_id"],
        "Diameter should be 1.5 mm, length 12 mm, material brass, "
        "and operating temperature up to 150C.",
    )

    dimensions = _sections(second)["Dimensional requirements"]
    assert not any(AWAITING_SPECIFICATION in text for text in dimensions)
    assert any(text.startswith("Diameter:") and "as stated:" in text and "1.5 mm" in text
               for text in dimensions)
    assert any(text.startswith("Length:") and "as stated:" in text and "12 mm" in text
               for text in dimensions)


def test_api_chat_exposes_structured_rfi_sections():
    data = client.post("/api/chat", json={"message": CUSTOM_PROMPT}).json()

    assert data["rfi_sections"]
    assert [section["title"] for section in data["rfi_sections"]][0] == "Product"
    assert all(
        item["text"] and item["source"]
        for section in data["rfi_sections"]
        for item in section["items"]
    )


def test_frontend_renders_the_shared_structured_sections():
    app_js = (REPO_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")

    assert "rfi_sections" in app_js
    assert "rfiSectionsText" in app_js
    assert "Note: " not in app_js
    # The RFI block, copied summary and email handoff share one summary text.
    assert app_js.count("rfiSectionsText(sections)") >= 1
    assert "summaryText" in app_js
