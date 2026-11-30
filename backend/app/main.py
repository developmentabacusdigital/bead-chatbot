"""FastAPI app entry point."""
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.chat import router as chat_router

app = FastAPI(
    title="Bead Electronics Assistant",
    version="0.1.0",
    description="Conversational product discovery + technical assistance for Bead Electronics.",
)

_DEFAULT_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "https://bead-chatbot.vercel.app",
]
_EXTRA_ORIGINS = [
    o.strip()
    for o in os.environ.get("BEAD_CORS_ORIGINS", "").split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_DEFAULT_ORIGINS + _EXTRA_ORIGINS,
    allow_origin_regex=r"^https://[a-zA-Z0-9-]+\.vercel\.app$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

app.include_router(chat_router)


@app.get("/")
def root():
    return {"service": "bead-assistant", "status": "ok", "docs": "/docs"}
