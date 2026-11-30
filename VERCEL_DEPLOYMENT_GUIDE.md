# Vercel Deployment Guide - Bead Electronics Chatbot

## 1. Architecture on Vercel

`vercel.json` uses Vercel Services with top-level public routing:

- `frontend/` is a static service receiving `/(.*)`. It loads `frontend/config.js`, which sets `window.BEAD_API_BASE = ""` on non-localhost origins so API calls stay same-origin under `/api/*`.
- `backend/` is a FastAPI service receiving `/api/(.*)`, `/openapi.json`, `/docs`, and `/docs/oauth2-redirect` with entrypoint `app.main:app`.

The service/rewrite shape matches Vercel's current Services configuration reference: each service declares `root`, optional `framework`/`entrypoint`, and top-level rewrites target services via `{ "service": "<name>" }`.

Runtime characteristics verified in code:

- Chat continuity is client-held: `frontend/app.js` sends `session_id` and the full `state` on each `POST /api/chat`, and `backend/app/api/chat.py` rehydrates state per request.
- The backend does not write essential files at runtime. Knowledge artefacts are bundled in `backend/app/data/` and `backend/app/knowledge/corpus.py`.
- CORS allows localhost origins, `BEAD_CORS_ORIGINS`, and `https://<subdomain>.vercel.app` preview domains with `allow_credentials=False`.

## 2. Environment variables

Configure in Vercel Project Settings. Use placeholders only; never commit secrets.

| Variable | Required? | Purpose |
|---|---|---|
| `BEAD_LLM_PROVIDER` | Recommended (`auto`) | `auto`, `openrouter`, `gemini`, `ollama`, or `mock` |
| `OPENROUTER_API_KEY` | Optional | Enables OpenRouter synthesis; expired/invalid keys fall back |
| `OPENROUTER_MODEL` | Optional | Defaults to `google/gemini-2.0-flash-001` |
| `GEMINI_API_KEY` | Optional | Used when OpenRouter is unavailable or fails |
| `GEMINI_MODEL` | Optional | Defaults to `gemini-2.0-flash` |
| `BEAD_OLLAMA_URL` | Optional | Defaults to `http://localhost:11434`; usually irrelevant on Vercel |
| `BEAD_OLLAMA_MODEL` | Optional | Defaults to `qwen2.5-coder:7b` |
| `BEAD_CORS_ORIGINS` | Optional | Comma-separated extra allowed origins for custom domains |
| `BEAD_RFI_RECIPIENT` | Optional | Defaults to `info@beadelectronics.com` |
| `SMTP_HOST` | Optional | Enables real server-side RFI email delivery |
| `SMTP_PORT` | Optional | Defaults to `587`; use `465` for implicit TLS |
| `SMTP_USER` / `SMTP_PASSWORD` | Optional | SMTP authentication |
| `SMTP_FROM` | Optional | Defaults to `SMTP_USER` or `BEAD_RFI_RECIPIENT` |

If no LLM credentials are present, the deterministic mock fallback is used and QA responses are explicitly marked degraded. If `SMTP_HOST` is absent, `/api/rfi` returns `prepared` with `submitted=false` and a `mailto:` URL.

## 3. Project settings

- Python: `backend/pyproject.toml` pins `>=3.12,<3.14`; Vercel supports 3.12 and 3.13.
- Dependencies: `backend/requirements.txt` and `backend/pyproject.toml` are aligned. `pytest` is only in `requirements-dev.txt` / `[project.optional-dependencies].dev`.
- Framework: `fastapi` is declared for the backend service.
- Knowledge must be regenerated before deployment with `python -m app.knowledge.run_ingest`; do not rely on runtime writes.

## 4. Deployment and verification

Deploy manually from the repository root:

    vercel
    vercel --prod

Verify a deployment:

    curl https://<deployment-url>/api/health
    curl https://<deployment-url>/openapi.json

Then exercise a multi-turn product search, a technical Q&A question, a comparison, alternatives, and the RFI form. The frontend status indicator should report `Connected`.

Rollback with `vercel rollback` or by promoting a previous healthy deployment in the Vercel dashboard.

## 5. Known limitations

- `GET /api/session/{session_id}` and `POST /api/reset/{session_id}` use process-local `_SESSIONS` memory. They may fail across serverless instances. Chat itself remains usable because the browser sends full state on every turn. If server-side session retrieval/reset must be production-reliable, add the smallest durable store (for example a managed key-value table) rather than relying on in-memory state.
- Cold starts pay the TF-IDF fit at module import. The current corpus is small (53 chunks), but this is not zero-cost.
- Automated RFI delivery requires outbound SMTP access and valid `SMTP_*` variables. Without them, the handoff is honest but manual.
- Windows Application Control intermittently blocked SciPy compiled extensions during the original local audit; the current environment imports successfully. No dependency versions were changed to work around that local issue.
- No deployment or push has been performed as part of this remediation.
