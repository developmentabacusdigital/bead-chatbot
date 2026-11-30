# BASELINE TEST REPORT — Bead Electronics Chatbot

Date: 2026-11-27T15:03:57+05:30 (start) — audit performed read-only. No application, config, dependency, or data files were modified. Only this report and two temporary harness scripts outside the repo were created. The temporary uvicorn server started for testing was stopped afterwards; the final `git status --short` was empty.

## 1. Environment status

| Item | Result |
|---|---|
| Git branch | `main`, HEAD `a7ca8f8` ("Fix volume extraction: don't parse item number digits as quantity") |
| Working tree | Clean before, during and after the audit |
| Python (default) | 3.13.15 at `...\Python313\python.exe`; **no virtual environment** (`sys.prefix == sys.base_prefix`, `VIRTUAL_ENV` unset) |
| Other Python | 3.14.7 available via `py -3.14`, but has no project dependencies installed (no `scipy`, no `sklearn`) |
| pip | 26.2.1 |
| Relevant installed versions | `fastapi 0.141.1`, `starlette 1.6.0`, `uvicorn 0.53.0`, `pydantic 2.13.5`, `numpy 2.5.3`, `scipy 1.18.1`, `scikit-learn 1.9.1`, `httpx 0.28.1`, `beautifulsoup4 4.15.0`, `lxml 6.1.3`, `openai 3.24.0`, `google-generativeai 0.8.6`, `python-dotenv 1.2.3`, `pytest 9.1.1`, `requests 2.34.2` |
| Test files | **None found** (recursive search for `test`/`spec` filenames returned no files) |
| Env config | `.env.local` contains 1 key name; `backend/.env` contains 6 key names. Only key **names** were read; no values were printed, changed, or used in output. |
| Data | `products.json` = 291 products; `content_chunks.jsonl` = 53 chunks; `corpus.py` = 53 entries; vector matrix = `(53, 4096)` |

## 2. Backend startup result

**Result: STARTUP VERIFIED, but only after transient environment failures.**

- First attempts failed at `sklearn` import: `ImportError: DLL load failed while importing cython_special / _dierckx / _qmvnt_cy: An Application Control policy has blocked this file.` Root path: `app/main.py:5` → `api/chat.py:8` → `conversation/engine.py:12` → `retrieval/vector_store.py:15` → `sklearn` → `scipy.stats` compiled extensions. `import scipy` and `import scipy.linalg` alone succeeded.
- Repeated attempts subsequently succeeded with **no repairs, installs or code changes**: `import sklearn` OK, `from app.main import app` OK (title `Bead Electronics Assistant`), `vector_store` OK, `engine` OK, `chat` routes loaded, `scipy.stats/interpolate/special` OK.
- Uvicorn started successfully: `INFO: Started server process [5912]`, `Application startup complete`, listening on `127.0.0.1:8000`. Later stopped by the harness.
- Import timing: full app import ~1.94 s; vector store already warm on second import (0.0 s). Cold Vercel instances will pay the TF-IDF fit at module import (`vector_store.py:35-41`).
- LLM provider selected at startup: `openrouter` / `OpenRouterProvider`, `is_available() == True` (key presence only).

## 3. Endpoint verification table

Routes confirmed from source (`main.py:28`, `api/chat.py:59,72,80,89`) and from live `/openapi.json`.

| Method | Path | Request schema | Response schema | Expected | Actual |
|---|---|---|---|---|---|
| GET | `/` | none | `{service,status,docs}` | 200 | 200, `{"service":"bead-assistant","status":"ok","docs":"/docs"}` |
| GET | `/docs` | none | HTML | 200 | 200, `text/html` |
| GET | `/openapi.json` | none | JSON | 200 | 200; paths: `/`, `/api/chat`, `/api/health`, `/api/reset/{session_id}`, `/api/session/{session_id}` |
| GET | `/api/health` | none | `{status}` | 200 | 200, `{"status":"ok"}` |
| POST | `/api/chat` | `ChatRequest`: `message` required (str), `session_id` optional, `state` optional dict | `ChatResponse` required: `session_id`, `reply`, `intent`, `state`, `evidence`, `products`, `actions`; optional `suggestions` | 200 / 400 empty / 422 invalid body | 200 happy path; 400 `message cannot be empty`; 422 JSON decode error when harness sent malformed JSON |
| GET | `/api/session/{session_id}` | path id | state dict | 200 / 404 | 200 with full state for a known id; 404 `session not found` for unknown id |
| POST | `/api/reset/{session_id}` | path id | `{new_session_id}` | 200 / 404 | 200 with a new uuid for known id; 404 for unknown id |
| POST | `/api/rfi` | — | — | **Route does not exist** | 404 `Not Found` with valid JSON body |

Note: two early `curl` calls produced 422 `json_invalid`; this was a PowerShell quoting artifact in the harness, not an application defect. Re-run with piped JSON succeeded.

## 4. Product discovery test results

All API calls returned HTTP 200. Every returned product was compared field-by-field to `products.json`: **0 mismatches, 0 unknown part numbers** in all cases.

| ID | Input | Expected | Actual | Status |
|---|---|---|---|---|
| P4-1 | `Tell me about W018-584AC` | exact product card | `W018-584AC`, Square Tandem, C51000, `L=0.330 in`, `D=0.010 in`; intent `qa` | PASS |
| P4-2 | `Show me hollow pin products` | hollow family only | 5 results (`L093-001`, `L093-001S`, `L093-002`, `L093-002A`, `L093-002BS`), all from hollow catalog URLs | PASS |
| P4-3 | `Show me pins with diameter of 0.010 in` | only products with diameter 0.010 | 5 results: `BA-10-506`, `BA-16-79704801`, `BA-18-505A-T&R`, `BA-18-516A`, `BA-22-594A` — these have **no diameter field at all** in `products.json` | **FAIL (C1)** |
| P4-4 | `I need a square tandem pin for medical with material C51000` | square tandem + C51000 | 5 C51000 Square Tandem parts, correct specs | PASS |
| P4-5 | `Show me hollow pins with material C51000 and diameter of 5.0 in` | no products | no products; explicit no-match message | PASS (but dimension filter itself is broken — C1) |
| P4-6 | `I need a pin` | clarifying question, no products | asks product family question | PASS |
| P4-7 | `show me hollow pins` + `state` containing `end_type=999deg` and `product_family=hollow_pin`, **no `session_id`** | relaxed-search message after end-type filter fails | replied "I found 5 product(s)"; injected `end_type` was silently dropped | **FAIL (C3)** |
| P4-7b | same as P4-7 but **with** `session_id` | relaxed-search message | replied "I relaxed some filters to find these products"; `end_type=999deg` preserved | PASS; isolates C3 |

Direct component check: `search_products()` with `diameter=5.0` or `length=99.0` still returns `BA-10-506`, `BA-16-79704801`, `BA-18-505A-T&R` — confirming range constraints are ignored.

## 5. Constraint extraction results

| Input | Extracted fields | Expected | Status |
|---|---|---|---|
| `I need a pin 0.5 mm long.` | none | length ~0.5 mm, with unit retained | **FAIL (C2)** |
| `I need a pin 0.5 inches long.` | none | length 0.5 in | **FAIL (C2)** |
| `I need a pin with a length of 0.330 in.` | `volume=330` | length 0.330 in, no volume | **FAIL (C2 + C2b)** |
| `I need a 2.54 mm pitch.` | none | no supported pitch field; should not invent length | PASS (no assumption made) |
| `I need a 20-position connector.` | `application="connector"` | no position-count field; "connector" as application is weak but not fabricated | PASS with note (C5) |
| `I need a square tandem pin.` | `product_family="square_end_to_end_pin"`, `pin_type="Square Tandem"` | same | PASS |
| `The material should be C51000.` | `material="C51000"` | same | PASS |
| Extra probe: `I need a pin 0.5 mm length.` | `length_in_min=0.5`, `length_in_max=0.5` | 0.5 mm must not become 0.5 in | **FAIL (C2)** — no unit conversion, unit not stored |

## 6. Multi-turn conversation results

One session (`0995a9ff-2634-4f30-86f8-49bd0253d5d7`), client-supplied state on every turn; all HTTP 200.

| Turn | Input | Reply / state | Assessment |
|---|---|---|---|
| 1 | `I need contact pins for an automotive application.` | asks product family; `application=automotive`; `questions_asked=[product_family]`; turn 1 | PASS |
| 2 | `They should be through-hole.` | asks pin shape; `mounting=through_hole` added; `questions_asked=[product_family,pin_type]`; turn 2 | PASS — context preserved, no repeated question |
| 3 | `I need 2.54 mm pitch.` | asks material; no new field; `questions_asked` grows to include `material`; turn 3 | PASS — no fabricated constraint, no repeated question |
| 4 | `20 positions.` | "I've captured these requirements but couldn't find a match" + summary; action `rfi_prefill`; turn 4 | PASS for graceful stop; no position-count captured (C5) |
| 5 | `Actually, I need a tubular pin instead.` | same summary as turn 4; no "starting fresh", no archive, `previous_problems=[]`, old constraints retained | **FAIL (C4)** — context switch not detected; "tubular" also not a recognized family |

Frontend-supplied state was handled correctly when `session_id` was also present (turn_count incremented 1→5); when `state` was sent alone it was ignored (C3).

## 7. Retrieval and Q&A results

| ID | Input | Result | Status |
|---|---|---|---|
| P7-1 | `What is the swaging process?` | 4 evidence chunks from Bead blog URLs; reply begins `Here's what I found on this topic:` (deterministic excerpt fallback, not synthesized answer) | PARTIAL — retrieval correct, LLM path degraded (C6) |
| P7-2 | `What is the exact contact resistance of W018-584AC?` | 3 loosely related chunks; reply is a raw excerpt about PCB mounting; **no numeric resistance invented** | PARTIAL — safe but misleading (C6/C7) |
| P7-3 | `What is Bead's 2029 revenue forecast?` | `off_topic` refusal | PASS |
| P7-4 | `What is the voltage rating of W018-584AC?` | no evidence above threshold; safe refusal: "I don't have that specific information..." | PASS |
| P7-5 | `Is W018-584AC UL certified?` | same safe refusal | PASS |

Provider checks: selected provider `openrouter`; direct `complete()` returned `AuthenticationError: Error code: 401 ... API key expired.` `factory.py:61-67` still selects it because `openrouter_provider.py:26-27` only tests for a non-empty key. `answer.py:90-100` catches the exception and falls back to the first chunk. `MockProvider` builds and reports available; Gemini is configured (not exercised because OpenRouter was selected first).

Runtime corpus after ingestion: **not executed** (would overwrite knowledge files, forbidden). Static verification: `run_ingest.py:81-90` writes `content_chunks.jsonl`, `embeddings.npz`, `chunk_metadata.jsonl`, but no code anywhere writes `knowledge/corpus.py`, which is what `vector_store.py:17` reads. Therefore ingestion cannot update what Q&A searches. Classified as suspected/confirmed-by-inspection (C8), not execution-verified.

## 8. Comparison and alternatives results

| ID | Input | Result | Status |
|---|---|---|---|
| P8-1 | `Compare W018-584AC and W020-431AC` | 4 matches / 3 differences; feature type, length, square differences; products and table values match `products.json` | PASS |
| P8-2 | `Compare W018-584AC and Z999-999ZZ` | "I found W018-584AC but not Z999-999ZZ in the Bead catalog." | PASS |
| P8-3 | `Show me alternatives to W018-584AC` | 5 alternatives: `W020-431AC`, `W025-048AC`, `W025-051AC`, `W025-089AC`, `W025-106AC`; all verified against catalog | PASS |
| P8-4 | alternatives with state `material=ZZZZZ`, `item_number=W018-584AC` and `session_id` | material preserved in state, but alternatives ignore it and return the same C51000 parts | **FAIL (C9)** |

## 9. RFI results

| ID | Input | Result | Status |
|---|---|---|---|
| P9-1 | `I need 10,000 pieces of W018-584AC for medical` | intent `rfi`; summary includes application, item number, volume 10000; action `rfi_prefill` | Summary generated; RFI prepared |
| P9-2 | `Please quote 5000 hollow pins in C26000` | intent `rfi`; summary includes family, pin shape, material, volume 5000 | Summary generated; RFI prepared |

- Missing customer information: no name/email/company fields exist in `ProblemState` (`state.py:19-34`) or `ChatRequest` (`chat.py:16-19`). Cannot be collected.
- Invalid email input: no email input is accepted by the backend; frontend creates a `mailto:` URL (`app.js:186`) with no validation. Not testable as an input-validation case.
- Copy summary: `navigator.clipboard.writeText` (`app.js:197-204`) with no error handling; not browser-tested.
- Downstream submission: **never submitted by the app**. `POST /api/rfi` is 404; only a mailto link and clipboard copy exist. Clearly distinguish: summary generated = yes; RFI prepared = yes; RFI actually submitted = no/not configured.

## 10. Frontend results

| Check | Result |
|---|---|
| API base | `app.js:6-15` uses `http://127.0.0.1:8000` on localhost, relative `""` otherwise |
| `config.js` loaded/used | **No.** `index.html` loads only `style.css?v=10` and `app.js?v=10`; `window.BEAD_API_BASE` in `config.js:4` is never referenced |
| Chat rendering | `app.js:211-249` renders messages with HTML escaping, typing indicator, suggestions |
| Product cards | `app.js:71-89`, escaped fields; data verified against catalog in API tests |
| Comparison table | `app.js:91-124`; backend `comparison` action verified |
| Citations | `app.js:126-139` deduplicates by URL; backend evidence URLs verified |
| Loading/network errors | `app.js:251-266`, `313-364`; fetch failure shows "couldn't reach the assistant" |
| Session reset | `app.js:366-377` calls `/api/reset/{id}` only when a session id exists, then clears local state |
| CORS | `main.py:13-23` allows only localhost:5173, 127.0.0.1:5173, `https://bead-chatbot.vercel.app` |
| Browser runtime | Not exercised (no browser harness installed; no dependencies installed) |

## 11. Deployment risks

| Risk | Evidence | Status |
|---|---|---|
| Cold-start cost | `vector_store.py:35-41` fits TF-IDF at import; measured full app import ~1.94 s | Verified locally; Vercel impact not measured |
| Serverless state loss | `_SESSIONS` is a process-local dict (`state.py:95`); `/session` and `/reset` depend on it (`chat.py:72-86`) | Suspected; not deployed |
| CORS preview domains | `main.py:15-19` narrow allowlist | Verified in source |
| Read-only filesystem | `config.py:21-28` guards `mkdir`; ingestion writes are not safe in production | Verified in source |
| Env provider fallback | `.env` key names present; OpenRouter selected and expired, so Gemini/Ollama never tried | Verified locally |
| Stale knowledge on Vercel | `corpus.py` bundled at build; ingestion never regenerates it | Confirmed by inspection |
| `requirements.txt` incomplete | Missing `fastapi`, `uvicorn`, `pydantic`; README `README.md:29-30` installs from requirements then runs uvicorn; `pyproject.toml:5-17` has them | Verified in source |

## 12. Confirmed bugs (all verified during this audit unless noted)

| ID | Severity | Failed test(s) | Input | Expected | Actual | Location / error | Status |
|---|---|---|---|---|---|---|---|
| C1 | **P1** | P4-3, direct filter check | `diameter of 0.010 in`; direct `diameter=5.0`, `length=99.0` | Only matching products, or none | Products with no dimension fields returned; impossible filters ignored | `product_search.py:65-72` `_to_float()` doesn't unwrap `Constraint` objects (handles dict/raw only); used at `:98-103`, `:129-134` | Verified |
| C2 | **P1** | P5 rows 1,2,3,8 | multiple length messages | 0.5 mm / 0.330 in captured with correct units | Most phrasings yield no length; `0.5 mm length` stored as `0.5` with no unit; mm not converted | `constraints.py:90-105` | Verified |
| C2b | **P1** | P5 row 3 | `I need a pin with a length of 0.330 in.` | length 0.330 in, no volume | `volume=330` from the decimal fragment | `constraints.py:119-143`, fallback bare-number regex at `:133-141` | Verified |
| C3 | **P1** | P4-7 vs P4-7b | `state` sent without `session_id` | injected state used | state silently discarded; with `session_id` it works | `chat.py:65-68` calls `_rehydrate_state(...)` but then passes original `req.session_id` to `handle_turn` | Verified |
| C4 | **P2** | P6-5 | `Actually, I need a tubular pin instead.` | context switch, archive old constraints, acknowledge | no switch, no archive, stale summary repeated | `engine.py:240-251` switch patterns; `constraints.py:22-56` no "tubular" family | Verified |
| C5 | **P2** | P5 row 5, P6-4 | `20-position connector` / `20 positions.` | contact count captured or explicitly unsupported | no count field; `application=connector` only | `state.py:19-34`, `constraints.py:59-71` | Verified |
| C6 | **P2** | P7-1, provider test | normal Q&A | synthesized grounded answer | fallback raw excerpt; `AuthenticationError 401 API key expired` swallowed | `openrouter_provider.py:26-27`, `factory.py:61-67`, `answer.py:90-100` | Verified |
| C7 | **P2** | P7-2 | `exact contact resistance of W018-584AC` | state that the exact value is unavailable | loosely related excerpt returned as answer text | `engine.py:367` threshold, `answer.py:69-73/95-98` | Verified |
| C8 | **P2** | static ingestion check | re-ingestion | Q&A corpus updated | `corpus.py` never regenerated | `run_ingest.py:81-90`, `store.py:21-62`, `vector_store.py:17` | Verified by inspection; execution forbidden |
| C9 | **P2** | P8-4 | alternatives with incompatible material | incompatible constraints respected or rejected | constraints preserved but ignored by scorer | `engine.py:179-237` | Verified |
| C10 | **P3** | endpoint test | `POST /api/rfi` | route if expected by spec | 404 | `main.py:25`, `chat.py:59-91` | Verified absence |
| C11 | **P3** | frontend static | editing `config.js` | changes API base | no effect | `app.js:6`, `index.html:75` | Verified |
| C12 | **P3** | setup docs | `pip install -r requirements.txt` per README | uvicorn available | `fastapi`, `uvicorn`, `pydantic` missing from requirements | `requirements.txt:1-8`, `README.md:29-30`, `pyproject.toml:5-17` | Verified |
| C13 | **P3** | startup attempts | first `sklearn` import | clean startup | `DLL load failed ... Application Control policy has blocked this file` (cython_special/_dierckx/_qmvnt_cy); later attempts succeeded with no changes | environment, reached via `vector_store.py:15` | Verified transient |
| C14 | **P3** | RFI static | missing customer info / invalid email | collectable/validated | no fields, no validation | `state.py:19-34`, `chat.py:16-19`, `app.js:186-205` | Verified |

## 13. Suspected bugs (not execution-verified)

1. Serverless session endpoints may fail across lambda instances (`state.py:95`, `chat.py:72-86`); no Vercel deployment performed.
2. Preview/custom Vercel domains will be CORS-blocked (`main.py:15-19`); not tested in a browser.
3. Gemini/Ollama fallback quality is untested because OpenRouter (expired key) wins selection; only `MockProvider` construction was exercised.
4. Frontend copy-to-clipboard error handling and visual rendering not browser-tested (`app.js:197-204`).
5. Ingestion data drift: `corpus.py` currently matches `content_chunks.jsonl` exactly (53/53 texts and URLs verified by parsing both), but will drift on the next ingest (C8).

## 14. Blockers

| Blocker | Effect | Status |
|---|---|---|
| Initial Windows Application Control block on scipy compiled extensions | prevented backend startup on first attempts | Cleared spontaneously; no repair applied |
| Expired OpenRouter API key | blocks the intended LLM synthesis path; all Q&A answers fall back to raw excerpts | Still present; no key values printed or changed |
| No test suite in repo | no automated regression baseline | Confirmed |
| Rule forbidding ingestion | cannot execution-verify corpus regeneration | Static inspection only |
| No browser harness / no deployment | frontend runtime and Vercel behaviour not exercised | Static inspection only |

## 15. Recommended fix order (no fixes applied)

1. Fix range-filter unwrapping in `product_search.py:65-72` (C1, P1 — wrong product information).
2. Fix length/volume extraction in `constraints.py:90-143` (C2/C2b, P1 — wrong constraint data feeding RFI).
3. Fix state rehydration hand-off in `chat.py:65-68` (C3, P1 — silent loss of client state).
4. Fix provider selection/expired-key handling and surface LLM failures in `factory.py`/`answer.py` (C6/C7, P2).
5. Fix context-switch patterns and add "tubular" family mapping (`engine.py:240-251`, `constraints.py:22-56`) (C4, P2).
6. Make ingestion regenerate `knowledge/corpus.py` (C8, P2).
7. Make alternatives respect non-base constraints (`engine.py:179-237`) (C9, P2).
8. Align `requirements.txt` with README/pyproject, CORS allowlist, and serverless session strategy (C12, C13, suspected items).
9. UI polish: `config.js` usage, clipboard error handling, consistent welcome suggestions (C11, P3).

## Appendix A — Command log

All commands below were executed from `C:\Projects\Bead-chatbot` unless a different workdir is shown. Results are summarized; error output excerpts are quoted where relevant.

1. `Get-Date -Format o; git status --short; git branch --show-current; git log --oneline -5` → `2026-11-27T15:03:57+05:30`, clean tree, branch `main`, HEAD `a7ca8f8` and 4 preceding commits.
2. `python --version; python -c "import sys; ..."; python -c "import os; print('VIRTUAL_ENV_set=' + ...); py -0p` → Python 3.13.15, no venv, `VIRTUAL_ENV_set=False`; Python 3.14.7 also installed.
3. `python -m pip --version; python -m pip list --format=freeze | Select-String ...` → pip 26.2.1; versions listed in section 1.
4. `Get-ChildItem -Path . -Recurse -File | Where-Object { $_.Name -match 'test|spec' ... }` → no output (no test files).
5. Env key-name-only loop over `.env.local`, `backend\.env` → names listed in section 1; no values.
6. `py -3.14 -c "... import scipy.linalg"` and `py -3.14 -c "import sklearn"` → `ModuleNotFoundError: No module named 'scipy'` / `'sklearn'`.
7. `python -c "import fastapi; print(fastapi.__version__)"` (backend) → `0.141.1`.
8. `python -c "import scipy; print(scipy.__version__)"` (backend) → `1.18.1`.
9. `python -c "import scipy.linalg; print('scipy.linalg OK')"` (backend) → OK.
10. `python -c "import sklearn; print(...)"` (backend) → ImportError, `DLL load failed while importing cython_special: An Application Control policy has blocked this file`.
11. `python -c "from app.main import app; ..."` (backend) → same DLL error via chain `main.py:5 → chat.py:8 → engine.py:12 → vector_store.py:15`.
12. `python -c "from app.services.retrieval.vector_store import _MATRIX; ..."` (backend) → same DLL error, later variant `_qmvnt_cy`.
13. `python -c "from app.services.retrieval.product_search import _load_products, total_count; ..."` (backend) → `products OK 291 291`, keys include `_length_num`, `_square_num`, `_diameter_num`.
14. `python -c "from app.knowledge.corpus import CORPUS; ..."` (backend) → `corpus OK 53 1242`.
15. `python -c "from app.services.llm.factory import get_provider, provider_name; ..."` (backend) → `provider=openrouter available=True type=OpenRouterProvider`.
16. `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log` (backend, 12 s tool timeout) → no captured output; terminated by harness.
17. `Get-NetTCPConnection -LocalPort 8000 ...; Get-CimInstance Win32_Process ...` → no listener, no python process.
18. `python -X unbuffered -m uvicorn ... --log-level debug` (backend, 8 s timeout) → no captured output; terminated by harness.
19. `python -X unbuffered -c "import time; print('flush-check', flush=True); time.sleep(5); print('done', flush=True)"` → both lines printed; `python -m uvicorn --help | Select-Object -First 3; python -c "import uvicorn; print(uvicorn.__version__)"` (backend) → CLI help and `0.53.0`.
20. `Start-Process ... uvicorn ... -RedirectStandardOutput/Error ...; Start-Sleep 5; ...` (first attempt) → process alive but both logs empty; killed by harness.
21. `python -c "from uvicorn.config import Config; c=Config(...); print(c.load())"` (backend) → `loaded None`.
22. `python -c "from app.main import app; ..."; python -c "import sklearn; ..."` (backend) → `app import OK Bead Electronics Assistant`; `sklearn OK` — transient failure cleared without changes.
23. `python -c "from app.services.retrieval.vector_store import _MATRIX; ...; from app.services.conversation.engine import handle_turn; ...; from app.api.chat import router; ..."` (backend) → `vector_store OK (53, 4096)`, `engine OK`, chat routes `['/api/chat','/api/session/{session_id}','/api/reset/{session_id}','/api/health']`.
24. `python -c "import scipy.stats, scipy.interpolate, scipy.special; ..."` (backend) → all OK.
25. Second `Start-Process ... uvicorn ...` → tool warned `ChildProcess.kill`; process left running.
26. Log/listener/process check → stderr showed `Started server process [5912]`, `Application startup complete`, `Uvicorn running on http://127.0.0.1:8000`; listener PID 5912.
27. `curl.exe -s -i http://127.0.0.1:8000/api/health` → 200 `{"status":"ok"}`.
28. `curl.exe ... /docs`, `/openapi.json`, plus JSON path parse → both 200; paths listed in section 3.
29. First `curl` POST attempts with inline JSON → 422 `json_invalid` (PowerShell quoting artifact, not app behaviour); `/api/session/` and `/api/reset/` with empty id → 404; `/api/rfi` → 404; blank message → 422 artifact.
30. Pipeline attempt using `--data-binary @-` unquoted → PowerShell parser error `Unrecognized token in source text`.
31. Same with `'@-'` quoted → POST `/api/chat` 200, session id `bf42afc8-...`, reply asks product family; `GET /api/session/{id}` 200; `POST /api/reset/{id}` 200 with new uuid.
32. Correctly quoted blank message → 400 `message cannot be empty`; `POST /api/rfi` with valid JSON → 404; `GET /api/session/does-not-exist` → 404 `session not found`.
33. Created temp harness `...\Temp\opencode\baseline_constraints.py` (write tool) and ran it → `ModuleNotFoundError: No module named 'app'` because script dir was temp.
34. `$env:PYTHONPATH = "C:\Projects\Bead-chatbot\backend"; python ...baseline_constraints.py` → 8 JSON lines shown in section 5.
35. Created temp harness `...\Temp\opencode\baseline_api.py` (write tool) and ran it → all Phase 4/6/7/8/9 results shown above.
36. `python -c "import json; ... BA-10-506 / W018-584AC ..."` → BA part has only `item_number` and `source_url`; W018 has full specs.
37. `Select-String -Path backend\app\main.py,backend\app\api\chat.py -Pattern "@(app|router)\.(get|post|...)"` → 5 route decorators in section 3.
38. `Select-String -Path frontend\index.html,frontend\app.js,frontend\config.js -Pattern "config\.js|BEAD_API_BASE|API_BASE|fetch\(|navigator\.clipboard|mailto:"` → confirms `app.js` own API_BASE, no config.js reference, mailto/clipboard locations.
39. `python -c "from ... state import ProblemState; from ... product_search import search_products; ..."` (backend) → `diameter 5.0 results` and `length 99 results` both return BA parts — C1 confirmed.
40. `python -c "import httpx; ..."` with `session_id` + state → relaxation message appears, `end_type` preserved; alternatives with incompatible material still return C51000 parts — C3 and C9 isolated.
41. `python -c "from app.services.llm.factory import get_provider, provider_name, reset; ... p.complete(...)"` (backend) → `selected: openrouter OpenRouterProvider`; `complete error type: AuthenticationError`; `Error code: 401 ... API key expired.` (no key value printed).
42. `python -c "from app.services.llm.factory import _build; ..."` (backend) → `mock provider: MockProvider available=True`; `gemini configured=True`.
43. `Select-String ... -Pattern "corpus"` over `run_ingest.py`, `store.py`, `setup_backend.ps1` → only a docstring mention in `store.py:4`; no corpus write.
44. `Select-String -Path frontend\style.css -Pattern ...` → CSS classes for cards, sources, typing present; appended app-import timing attempt in root failed with `ModuleNotFoundError: No module named 'app'`.
45. `python -c "import time; ... from app.main import app; ... from app.services.retrieval.vector_store import _MATRIX; ..."` (backend) → `app import seconds: 1.94`; `vector_store import seconds: 0.0 shape (53, 4096)`.
46. `curl.exe -s .../openapi.json | python -c "..."` plus `curl.exe -s -o - -w ... http://127.0.0.1:8000/` → ChatRequest/ChatResponse schemas as in section 3; root 200.
47. `git status --short` → empty (no repo changes).
48. `Get-CimInstance Win32_Process ... | Where-Object { $_.CommandLine -like '*uvicorn app.main:app*' } | Stop-Process ...` → `stopping PID 5912`; port 8000 listener gone.
