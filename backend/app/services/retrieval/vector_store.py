"""In-memory TF-IDF vector store.

Loads knowledge chunks from content_chunks.jsonl when present (falling back
to the bundled corpus.py literal), fits TF-IDF once at module import, and
supports reload() after ingestion.
"""
import json
import logging
import re
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from app.config import DATA_DIR
from app.knowledge.corpus import CORPUS as _BUNDLED_CORPUS

logger = logging.getLogger(__name__)

_QUERY_EXPANSIONS = {
    "turned": ("screw machine", "machined", "machining", "swaging"),
    "stamped": ("stamping", "forming", "press", "swaging"),
    "stamping": ("stamped", "forming", "press", "swaging"),
    "manufacturing": ("manufacture", "process", "swaging", "machining"),
    "manufacture": ("manufacturing", "process", "swaging", "machining"),
    "processes": ("process", "swaging", "machining", "forming"),
    "process": ("processes", "swaging", "machining", "forming"),
    "choosing": ("selection", "design", "considerations"),
    "factors": ("considerations", "design", "tolerance", "cost"),
    "consider": ("considerations", "selection", "design"),
}

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "for", "to", "in", "on", "at",
    "is", "are", "was", "were", "be", "been", "being", "with", "by",
    "as", "that", "this", "these", "those", "it", "its", "do", "does",
    "did", "can", "could", "would", "should", "will", "i", "you", "we",
    "they", "he", "she", "what", "which", "who", "when", "where", "why",
    "how", "your", "our", "their", "my", "me", "us", "them",
}


def _keywords(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return set(w for w in words if w not in _STOPWORDS and len(w) > 2)


def expand_query(text):
    lowered = (text or "").lower()
    extras = []
    for term, expansions in _QUERY_EXPANSIONS.items():
        if re.search(r"\b" + re.escape(term) + r"\b", lowered):
            extras.extend(expansions)
    if not extras:
        return text or ""
    return (text or "") + " " + " ".join(dict.fromkeys(extras))


def _load_corpus_records(chunks_path: Path = None):
    """Return (records, source, diagnostics) for runtime knowledge retrieval."""
    path = chunks_path or (DATA_DIR / "content_chunks.jsonl")
    diagnostics = []

    if path.exists():
        records = []
        line_number = 0
        try:
            for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if not isinstance(rec, dict):
                    raise ValueError("line %d is not a JSON object" % line_number)
                if rec.get("text"):
                    records.append(rec)
        except Exception as exc:
            diagnostics.append(
                "invalid knowledge artefact %s (%s at line %d); using bundled corpus.py"
                % (path, type(exc).__name__, line_number)
            )
        else:
            if records:
                return records, "content_chunks.jsonl", diagnostics
            diagnostics.append("knowledge artefact %s contains no usable text; using bundled corpus.py" % path)
    else:
        diagnostics.append("knowledge artefact %s is missing; using bundled corpus.py" % path)

    bundled = [c for c in _BUNDLED_CORPUS if c.get("text")]
    if not bundled:
        diagnostics.append("bundled corpus.py is empty or invalid")
    return bundled, "corpus.py", diagnostics


_CORPUS = []
_VECTORIZER = None
_MATRIX = None
CORPUS_STATUS = {"source": None, "records": 0, "diagnostics": []}


def reload(chunks_path: Path = None):
    """Reload corpus from disk (or bundled fallback) and refit TF-IDF matrix."""
    global _CORPUS, _VECTORIZER, _MATRIX
    records, source, diagnostics = _load_corpus_records(chunks_path)
    if not records:
        detail = "; ".join(diagnostics) or "no knowledge corpus available"
        raise RuntimeError("Knowledge corpus unavailable: " + detail)

    CORPUS_STATUS.clear()
    CORPUS_STATUS.update({
        "source": source,
        "records": len(records),
        "diagnostics": list(diagnostics),
    })
    for message in diagnostics:
        logger.warning("Knowledge corpus diagnostic: %s", message)

    _CORPUS = records
    _VECTORIZER = TfidfVectorizer(max_features=4096, ngram_range=(1, 2), stop_words="english")
    texts = [c["text"] for c in _CORPUS]
    mat = _VECTORIZER.fit_transform(texts).toarray().astype(np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1
    _MATRIX = mat / norms
    return len(_CORPUS)


def corpus_status():
    """Return the source and any diagnostics from the last corpus load."""
    return dict(CORPUS_STATUS)


def get_vectorizer():
    if _VECTORIZER is None:
        reload()
    return _VECTORIZER


reload()


def search(query_vector, top_k=5):
    """
    query_vector: list[float] of dimension matching the fitted vectorizer.
    Returns list of dicts: {text, source_url, source_title, content_type, score}.
    """
    q = np.array(query_vector, dtype=np.float32).flatten()
    n = np.linalg.norm(q)
    if n > 0:
        q = q / n
    if q.shape[0] != _MATRIX.shape[1]:
        min_dim = min(q.shape[0], _MATRIX.shape[1])
        q = q[:min_dim]
        m = _MATRIX[:, :min_dim]
    else:
        m = _MATRIX
    scores = m @ q
    idx = np.argsort(-scores)[:top_k]
    results = []
    for i in idx:
        c = _CORPUS[int(i)]
        results.append({
            "text": c["text"],
            "source_url": c["source_url"],
            "source_title": c["source_title"],
            "content_type": c["content_type"],
            "chunk_index": int(i),
            "score": float(scores[int(i)]),
        })
    return results


def rerank(query, results, top_k=4):
    q_kw = _keywords(expand_query(query))
    for r in results:
        c_kw = _keywords(r["text"])
        overlap_denominator = max(min(len(q_kw), 12), 1)
        overlap = len(q_kw & c_kw) / overlap_denominator
        boost = 0.10 if r.get("content_type") == "blog" else 0.0
        r["_rerank_score"] = 0.6 * r["score"] + 0.4 * overlap + boost
    results.sort(key=lambda r: -r["_rerank_score"])
    return results[:top_k]
