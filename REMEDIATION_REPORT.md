# REMEDIATION REPORT - Bead Electronics Chatbot

## A. Changes implemented

- Takeover repository: `C:\Projects\Bead-chatbot`, branch `main`, tracking `origin/main`, HEAD `a7ca8f8`.
- Baseline suite at original takeover: `python -m pytest -q` → `1 failed, 48 passed, 1 warning in 69.09s`.
- Final suite after expanded remediation: `python -m pytest -q` → `90 passed, 1 warning` (Starlette `anyio.abc.BlockingPortal` deprecation only).
- No destructive Git commands, commits, pushes, deploys, `.env` reads, or secret values were used or printed.
- Implemented the original C1-C14 remediation plus the expanded follow-up: RAG source tiers and answer validation, commercial enquiry routing, public-only evidence, product-record validation, stricter dimension parsing, honest comparisons, exact/partial/approximate alternatives, normalized API responses, safer frontend rendering, RFI state feedback, and Vercel docs routing.
- Preserved pre-existing audit artefacts: `BASELINE_TEST_REPORT.md` and `investigate_bead.py`.

## B. LLM/RAG improvements

- `backend/app/services/retrieval/answer.py` now builds LLM context with numbered source blocks, source URLs, and `source_tier()` labels such as "verified Bead documentation" and "Bead-published engineering context, not a product specification".
- The synthesis prompt requires inline `[Source n]` citations, labels general engineering as "In general", and forbids unsupported prices, lead times, availability, custom feasibility, certifications, or exact specifications.
- `_answer_is_supported()` rejects unsupported commercial commitments, invalid source numbers, and uncited Bead-specific claims.
- Unsupported or non-compliant LLM answers return the standard related-topic refusal with `llm_error=True` instead of being presented as verified answers.
- `backend/app/services/conversation/engine.py` adds `_public_evidence()` so raw retrieved chunk text stays server-side; the client receives citation metadata only.
- Degraded answers no longer claim to be a "verified excerpt". They explicitly say the model is unavailable and direct users to the linked source for exact wording.
- Commercial questions containing lead time, samples, pricing, custom feasibility, tooling cost, availability, or delivery time route to the RFI flow instead of being answered from marketing snippets.

## C. Product/conversation fixes

- `product_search.py` validates `products.json` shape, skips malformed records, normalizes blank strings to `None`, keeps internal numeric fields out of public responses, and fails closed on unknown product families.
- `constraints.py` adds `"` as inches, millimetre spellings, half-measurements, exact/approx qualifiers, mixed-unit ranges, boundary-safe unit matching, and pitch/diameter guards so `length: 2.54 mm pitch` is not treated as a length.
- `_range_match()` uses a small tolerance so exact catalogue values do not fail on floating-point noise.
- Comparisons use "Not listed" for missing fields, never count missing fields as matches, and expose `matches`, `differences`, and `unknown` counts.
- Alternatives are classified as `exact`, `partial`, or `approximate`; incompatible products are excluded, and `_numeric_spec()` now maps to the actual catalog keys `_length_num`, `_square_num`, and `_diameter_num`.
- Bare "instead" no longer forces a family switch unless a new family, pin type, or item number is actually present.
- Requirement summaries retain raw user phrasing via `raw_value` and include freeform notes such as the commercial-enquiry capture note.
- Connector position count remains explicitly marked as an RFI note because the current catalogue extract has no position-count field.

## D. Frontend improvements

- `frontend/app.js` now normalizes all API arrays, escapes quotes/backticks in HTML, converts missing values to "Not listed", validates URLs, and skips malformed product records.
- Product cards show readable labels, incomplete-record notes, and missing-field hints instead of blank `undefined` values.
- Comparison tables render the API's `unknown` rows with a separate legend entry and "Not listed" values.
- Sources render as numbered links and fall back to `citations` when structured evidence is unavailable; raw chunk text is never rendered.
- API warnings are displayed in the message, and network errors use a fixed user-facing message instead of server internals.
- RFI feedback now distinguishes `prepared`, `copied`, `preparing`, `handoff`, `submitted`, and `failed` states, and prevents duplicate submissions.
- The customer-facing RFI response body contains no structured JSON; structured requirements remain in the SMTP email body only.
- `/api/health` reports the active provider; the frontend status indicator can show this without exposing keys.
- `frontend/style.css` keeps the official palette (`#0166FE`, `#004EC2`, `#18181B`, `#FFFFFF`, `#FAFAFA`) and adds styles for incomplete products, missing specs, unknown comparison rows, warnings, errors, and RFI states.
- Browser acceptance was exercised in headless Chrome via CDP; all nine flows passed, including L093 product display, RFI handoff, and desktop/mobile layout.

## E. Regression testing

- Backend: `cd backend && python -m pytest -q` → `90 passed, 1 warning`.
- Python compilation: `python -m compileall -q backend/app backend/tests` passed.
- Frontend syntax: `node --check frontend/app.js` and `node --check frontend/config.js` passed via `node --check frontend/app.js; if ($?) { node --check frontend/config.js }`.
- HTTP/TestClient coverage includes chat lifecycle, response normalization, public-only evidence, malformed client state, OpenAPI schema fields, RFI validation, SMTP success/failure, CORS, and degraded QA state.
- Live local uvicorn smoke on port 8012 returned `health=ok`, active provider reported, `/openapi.json` served, and `/api/chat` returned two normalized products for a comparison request.
- Secret-like pattern scan across 520 text files: `suspicious=0`. No API keys, tokens, or passwords were printed.
- `git diff --check` reported only known LF→CRLF working-copy warnings; no whitespace errors.

## F. Remaining issues

- `GET /api/session/{id}` and `POST /api/reset/{id}` still use process-local `_SESSIONS`; they are not durable across serverless instances. Chat continuity itself is client-held and production-safe.
- No `SMTP_HOST` means RFI delivery remains a manual `mailto:` handoff; automated delivery requires configured SMTP credentials and outbound access.
- The current catalogue extract has no connector position-count field, so position constraints are saved for RFI but cannot produce verified catalog matches.
- Exact part-number technical specifications still require product-level evidence; weak blog-only evidence is refused by design.
- TF-IDF vectorisation is fitted at import. The corpus is small today, but cold starts are not zero-cost.
- Local headless Chrome CDP acceptance passed nine flows; deployed/browser behaviour after Vercel release remains unverified.
- No Vercel deployment was performed; production behaviour remains to be verified by a deliberate manual deployment.

## G. Vercel readiness

- `vercel.json` uses documented Services routing and now sends `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, and `/api/(.*)` to the FastAPI backend, with `/(.*)` going to the static frontend.
- `frontend/config.js` uses same-origin `/api` on non-localhost origins; backend CORS allows localhost, `BEAD_CORS_ORIGINS`, and `*.vercel.app` preview origins without credentialed wildcards.
- Python is bounded to `>=3.12,<3.14`, matching the documented Vercel-supported 3.12/3.13 runtimes checked from Vercel documentation.
- Knowledge artefacts are bundled; ingestion remains a local/CI step. Runtime does not require essential writes.
- Environment variables, verification steps, and rollback instructions are documented in `VERCEL_DEPLOYMENT_GUIDE.md`.
- Configuration is ready for manual deployment, but deployment and deployed-runtime behaviour are unverified.

## H. Git status

- Branch: `## main...origin/main`; HEAD remains `a7ca8f8`; no commits made; staged changes: none.
- Modified tracked files (27): `README.md`, `backend/app/api/chat.py`, `backend/app/data/products.json`, `backend/app/knowledge/embed.py`, `backend/app/knowledge/extract.py`, `backend/app/knowledge/run_ingest.py`, `backend/app/knowledge/store.py`,
 `backend/app/main.py`, `backend/app/services/conversation/constraints.py`, `backend/app/services/conversation/engine.py`, `backend/app/services/conversation/intents.py`, `backend/app/services/conversation/questions.py`, `backend/app/services/conversation/state.py`, `backend/app/services/llm/factory.py`, `backend/app/services/llm/gemini_provider.py`, `backend/app/services/llm/ollama_provider.py`, `backend/app/services/llm/openrouter_provider.py`, `backend/app/services/llm/provider.py`, `backend/app/services/retrieval/answer.py`, `backend/app/services/retrieval/product_search.py`, `backend/app/services/retrieval/vector_store.py`, `backend/pyproject.toml`, `backend/requirements.txt`, `frontend/app.js`, `frontend/index.html`, `frontend/style.css`, `vercel.json`.
- Untracked: `BASELINE_TEST_REPORT.md`, `FILE_CHANGE_MAP.md`, `REMEDIATION_REPORT.md`, `TAKEOVER_CHECKLIST.md`, `VERCEL_DEPLOYMENT_GUIDE.md`, `backend/requirements-dev.txt`, `backend/tests/`, `openapi.yaml`.
- No destructive Git commands were run. No push. No deployment. No secrets committed.

## I. Final pre-push review

- Issues found and fixed: grouped `[Source 1, Source 2]` markers leaked into answers; degraded answers pasted raw catalog/blog excerpts; RFI `mailto:` updates were rejected by the frontend URL validator; the RFI button implied automated submission; L093-* records lacked available catalog dimensions because the extractor ignored `OAL`/`CLW`/`CLD`/`SD`/`CD`/hole-diameter headers; candidates missing a base dimension could be labelled `exact`; generic solid-vs-hollow questions were misclassified as product comparisons.
- Fixes: source markers are validated then stripped before display (including grouped markers); degraded answers point to linked sources without raw text; frontend defensively strips markers; RFI uses a `mailto:`-aware validator and "Prepare RFI" wording; L093-* records now carry source-confirmed specs while still showing "Not listed" for `pin_type` and generic `diameter_in`; `_match_kind()` returns `partial` when a required base field is missing; comparison/product cards expose staking/contact end and diameter fields; generic comparisons route to Q&A unless item numbers are present.
- Real configured-provider LLM integration: six live OpenRouter-backed `/api/chat` requests returned HTTP 200 with no source markers; swaging, solid-vs-hollow, Bead materials, and multi-source questions returned cited answers; unavailable exact spec and unrelated question were refused without citations. No key or credential was printed.
- Browser acceptance: nine headless Chrome CDP flows passed at `http://127.0.0.1:5173` against local uvicorn on port 8000: discovery, L093 product display, swaging Q&A, comparison, alternatives, RFI preparation/handoff, unavailable exact spec, desktop layout, and mobile layout. RFI remained "Prepared for Email Handoff", never "Submitted".
- Full regression after final fixes: `python -m pytest -q` → `90 passed, 1 warning`; `node --check` and `compileall` passed; `git diff --check` showed only known LF→CRLF warnings; final secret-like scan `files_scanned=65`, `suspicious=0` (venv and dummy test key excluded).
