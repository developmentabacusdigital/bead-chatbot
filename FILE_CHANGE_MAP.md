# FILE CHANGE MAP

| File | Change | Reason | Related defect |
|---|---|---|---|
| `backend/app/services/retrieval/product_search.py` | Modified | Unwrap `Constraint` objects, validate/clean catalogue records, reject missing dimensions and unknown families, add `PUBLIC_PRODUCT_FIELDS`, tolerance for exact dimensions, explicit position-count filter with `catalog_has_position_counts()` | C1, C5, Product integrity |
| `backend/app/services/conversation/constraints.py` | Modified | Fix length extraction and mm-to-inch conversion with provenance, add quoted inches/half-measurements/exact/approximate qualifiers/mixed-unit ranges, prevent decimal measurements/positions from becoming volume, guard pitch/diameter contexts, add `position_count`, map `tubular` to `hollow_pin` | C2, C2b, C4, C5, Dimensions |
| `backend/app/services/conversation/state.py` | Modified | Add `unit`/`raw_value` provenance, `position_count`, and family-aware `archive_and_reset(..., preserve_fields=...)` | C2, C3, C4, C5 |
| `backend/app/services/conversation/questions.py` | Modified | Include `position_count`, dimension units, raw user phrasing, and freeform notes in `summary()` | C2, C5, RFI |
| `backend/app/services/conversation/engine.py` | Modified | Directional family switch preserving family-independent constraints, full-reset path, position-count filtering/honest no-data response, commercial RFI routing, public-only evidence, comparison "Not listed"/unknown counts, exact/partial/approximate alternative labels, corrected numeric spec lookup, bare-"instead" guard | C4, C5, C6, C9, RAG/Conversation |
| `backend/app/services/conversation/intents.py` | Modified | Classify lead-time, availability, custom-product, tooling-cost, and quotation enquiries as RFI | Commercial routing |
| `backend/app/services/llm/provider.py` | Modified | Define structured `LLMError`, `LLMAuthError`, `LLMRateLimitError`, `LLMUnavailableError`, `LLMGenerationError` | C6 |
| `backend/app/services/llm/openrouter_provider.py` | Modified | Classify HTTP/auth/rate-limit/network errors, mark auth-failed provider unavailable | C6 |
| `backend/app/services/llm/gemini_provider.py` | Modified | Classify auth/quota/network errors, mark auth-failed provider unavailable | C6 |
| `backend/app/services/llm/ollama_provider.py` | Modified | Support `BEAD_OLLAMA_URL`/`BEAD_OLLAMA_MODEL` env vars and classify errors | C6 |
| `backend/app/services/llm/factory.py` | Modified | Remove duplicate `load_dotenv`, add deterministic `complete_with_fallback()` across priority order | C6 |
| `backend/app/services/retrieval/answer.py` | Modified | Add `validate_evidence_relevance()`, source-tier context, citation/commitment validation, commercial-answer refusal, and honest degraded fallback messaging | C6, C7, RAG |
| `backend/app/knowledge/store.py` | Modified | Atomic writes (`write_products`, `write_chunks`, `build_vector_store`) and `write_corpus()` with `ast.parse` validation | C8 |
| `backend/app/knowledge/run_ingest.py` | Modified | Call `write_corpus()` during ingestion | C8 |
| `backend/app/services/retrieval/vector_store.py` | Modified | Load `content_chunks.jsonl` with `corpus.py` fallback, `reload()`, `get_vectorizer()`, and `corpus_status()` diagnostics | C8 |
| `backend/app/knowledge/embed.py` | Modified | Use `get_vectorizer()` so runtime embeddings track `vector_store.reload()` | C8 |
| `backend/app/main.py` | Modified | Configure safe CORS allowlist + Vercel preview regex without wildcard credentials | Vercel |
| `backend/requirements.txt` | Modified | Add missing `fastapi`, `uvicorn`, `pydantic`, `scipy` with bounded versions | C12 |
| `backend/requirements-dev.txt` | Created | Separate dev/test dependency (`pytest`) | C12 |
| `backend/pyproject.toml` | Modified | Align dependencies and optional `[dev]` extras with `requirements.txt` | C12 |
| `frontend/index.html` | Modified | Load `config.js` before `app.js`, align welcome suggestions | C11 |
| `frontend/app.js` | Modified | Consume `window.BEAD_API_BASE`, RFI contact form + `/api/rfi`, normalized products/evidence/warnings, safe URLs/HTML, "Not listed" rendering, numbered citations, fixed errors, RFI phase states, degraded-answer badge, safe clipboard, `position_count` label | C6, C11, C14, Frontend integrity |
| `frontend/style.css` | Modified | Apply Official Bead Electronics Brand Identity (`#0166FE`, `#004EC2`, `#18181B`, `#FFFFFF`, `#FAFAFA`) and styles for incomplete products, missing specs, unknown comparisons, warnings, errors, and RFI states | Brand UI |
| `README.md` | Modified | Update setup, test, and ingestion instructions | C12 |
| `backend/app/api/chat.py` | Modified | Embedded-session restoration, honest RFI endpoint, structured requirements only in SMTP body, `ProductInfo`/`EvidenceInfo`/`warnings` response normalization, safe URLs, health provider status, `degraded`/`citations`/`llm_error` fields | C3, C6, C10, C14, API integrity |
| `openapi.yaml` | Created | OpenAPI 3.1 specification matching implemented FastAPI routes and schemas, including degraded QA fields, typed products/evidence, and warnings | Docs |
| `vercel.json` | Modified | Add `$schema`; route frontend to `/(.*)` and backend to `/api/(.*)`, `/openapi.json`, `/docs`, and `/docs/oauth2-redirect` | C12 / Vercel |
| `VERCEL_DEPLOYMENT_GUIDE.md` | Created | Vercel deployment, env vars, verification, and rollback guide | Vercel |
| `TAKEOVER_CHECKLIST.md` | Created | Final issue-by-issue C1-C14 status and cross-cutting verification | Docs |
| `REMEDIATION_REPORT.md` | Created | Final report: takeover, implementation, testing, Vercel readiness, risks, Git status | Docs |
| `BASELINE_TEST_REPORT.md` | Created | Read-only baseline audit of original defects, environment, and acceptance evidence before remediation | Docs |
| `backend/tests/conftest.py` | Created | Test isolation fixture (session/LLM reset) | Testing |
| `backend/tests/test_product_search.py` | Created | Regression tests for C1 | Testing |
| `backend/tests/test_constraints.py` | Created | Regression tests for C2, C2b, C4, C5 | Testing |
| `backend/tests/test_conversation.py` | Created | Regression tests for C3, C4, C5, C9 | Testing |
| `backend/tests/test_llm_and_retrieval.py` | Created | Regression tests for C6, C7 | Testing |
| `backend/tests/test_ingestion.py` | Created | Regression tests for C8 | Testing |
| `backend/tests/test_api.py` | Created | Regression tests for API routes, RFI, and CORS | Testing |
| `backend/tests/test_frontend.py` | Created | Static/syntax/brand checks for frontend | Testing |
| `backend/app/services/retrieval/answer.py` | Modified (final review) | Strip single/grouped source markers after validation, remove raw degraded excerpts, expose `source_refs` | Citation quality |
| `frontend/app.js` | Modified (final review) | Defensive answer cleanup, `mailto:`-aware RFI URL handling, "Prepare RFI" wording, L093 spec rows | RFI/citation/product integrity |
| `backend/app/knowledge/extract.py` | Modified (final review) | Extract OAL/CLW/CLD/SD/CD/hole-diameter and staking/contact end headers | L093 data integrity |
| `backend/app/data/products.json` | Modified (final review) | Add source-confirmed L093-* specs; keep unlisted fields null | L093 data integrity |
| `backend/app/services/retrieval/product_search.py` | Modified (final review) | Public allowlist for new L093 fields | API integrity |
| `backend/app/api/chat.py` | Modified (final review) | `ProductInfo` fields for new L093 specs | API integrity |
| `backend/app/services/conversation/engine.py` | Modified (final review) | Missing-dimension alternatives are partial; comparison/product cards show new specs | Product/conversation honesty |
| `backend/app/services/conversation/intents.py` | Modified (final review) | Generic solid-vs-hollow questions route to Q&A unless item numbers are present | Intent routing |
| `openapi.yaml` | Modified (final review) | Document new product spec fields | Docs |
| `backend/tests/test_llm_and_retrieval.py` | Modified (final review) | Regression tests for grouped markers and no raw degraded text | Testing |
| `backend/tests/test_conversation.py` | Modified (final review) | Regression tests for missing-dimension alternatives and generic comparison intent | Testing |
| `backend/tests/test_ingestion.py` | Modified (final review) | Regression test for L093 header extraction without invented fields | Testing |
| `backend/tests/test_frontend.py` | Modified (final review) | Regression checks for answer cleanup and RFI wording | Testing |
