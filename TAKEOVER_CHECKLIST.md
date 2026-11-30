# TAKEOVER CHECKLIST

Branch: `main` | HEAD at takeover: `a7ca8f8` | Working tree: uncommitted remediation preserved and extended.

Status values: **Verified**, **Implemented / not verified**, **Partial**, **Not implemented**, **Blocked**.

| ID | Status | Evidence |
|---|---|---|
| C1 Product dimension filtering | Verified | `Constraint` unwrapping, missing-dimension rejection, catalogue validation, unknown-family fail-closed, and tolerance tests pass. |
| C2 Length extraction / units | Verified | Quoted inches, millimetre spellings, half-measurements, exact/approx qualifiers, mixed-unit ranges, pitch/diameter guards, and provenance tests pass. |
| C3 Session restoration | Verified | Embedded `session_id`/`state` restoration, stateless follow-up, malformed-state safety, and session endpoint tests pass. |
| C4 Product-family switching | Verified | Directional family switch preserves family-independent constraints; full reset clears all; bare "instead" is not a switch. |
| C5 Connector position count | Verified | Captured, scoped into RFI summaries, honestly reported as unverifiable because the catalog extract has no position counts. |
| C6 LLM provider failure handling | Verified | Typed errors, auth classification, fallback, degraded QA metadata, source-tier context, and unsupported-answer refusal tests pass. |
| C7 Evidence quality | Verified | Weak/irrelevant evidence, exact part-spec mismatch, public-only evidence, and citation validation tests pass. |
| C8 Knowledge ingestion/runtime | Verified | Atomic ingestion, corpus/jsonl sync, invalid artefact diagnostics, and bundled-corpus retrieval tests pass. |
| C9 Alternative compatibility | Verified | Incompatible products excluded; exact/partial/approximate labels and numeric classification tests pass. |
| C10 RFI handoff | Verified | Validation, header sanitisation, SMTP success/failure, `mailto:` handoff, and client-facing JSON exclusion tests pass. |
| C11 Frontend configuration | Verified | `config.js` order, API base, syntax, brand palette, normalized rendering, sources, warnings, and RFI phase tests/checks pass. |
| C12 Dependencies / deployment | Verified by inspection + tests | Dependencies aligned, Python bounded, OpenAPI generated, Vercel docs/API routing tested. No deployment performed. |
| C13 Windows SciPy issue | Verified in current environment | SciPy/SciPy submodules and scikit-learn import successfully; documented as a local environment risk only. |
| C14 Customer contact information | Verified | RFI requires name/email, validates email, includes optional company/phone/notes, and keeps structured requirements server-side only. |
| R1 RAG grounding | Verified | Source tiers injected into context; unsupported commitments, invalid citations, and uncited claims refused. |
| R2 Commercial enquiries | Verified | Lead time, availability, samples, custom feasibility, tooling, and pricing route to RFI without commitments. |
| R3 Product display integrity | Verified | Malformed records skipped, blank values omitted, "Not listed" shown, safe URLs, warnings surfaced. |
| R4 Comparison honesty | Verified | Missing specs are unknown, never counted as matches, and rendered with a separate legend state. |
| R5 Alternatives transparency | Verified | Exact/partial/approximate counts exposed and incompatible products explicitly excluded. |
| R6 Vercel docs routing | Verified | `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, and `/api/(.*)` rewrite to backend in config test. |
| R7 Citation display | Verified | Single and grouped `[Source n]` markers are stripped after validation; degraded answers never paste raw excerpts. |
| R8 L093 product data | Verified | Source-confirmed OAL/CLW/CLD/SD/CD and hole diameters are extracted and displayed; unlisted `pin_type`/generic `diameter_in` remain "Not listed". |
| R9 RFI honesty | Verified | Browser-confirmed "Prepare RFI" → "Prepared for Email Handoff"; no submitted state without SMTP success. |
| R10 Browser/LLM integration | Verified | Nine headless Chrome flows and six live OpenRouter-backed API requests passed; no credentials printed. |

## Cross-cutting verification

- Backend tests: `python -m pytest -q` in `backend` → `90 passed, 1 warning`.
- Python compilation: `python -m compileall -q backend/app backend/tests` passed.
- Frontend syntax: `node --check frontend/app.js` and `node --check frontend/config.js` pass.
- FastAPI/TestClient: `/api/health`, `/openapi.json`, `/api/chat`, `/api/session/{id}`, `/api/reset/{id}`, `/api/rfi` return expected statuses.
- Live local uvicorn smoke: health, OpenAPI, and chat comparison request returned successful normalized responses.
- Secret-like scan: 520 text files scanned, `suspicious=0`; no keys or passwords printed.
- Docs reconciled: README, Vercel guide, FILE_CHANGE_MAP, `REMEDIATION_REPORT.md` (A-H), and this checklist updated.
- Preserved audit artefacts: `BASELINE_TEST_REPORT.md`, `investigate_bead.py` left untouched.
- Browser acceptance was exercised in headless Chrome via CDP across nine flows; no push, commit, or deployment was performed.
- Final pre-push scan: `node --check`, `compileall`, and `git diff --check` passed (CRLF warnings only); secret-like scan `files_scanned=65`, `suspicious=0`.
