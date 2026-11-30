"""Query-time embedding. Delegates to the shared vectorizer in vector_store."""
import numpy as np

from app.services.retrieval.vector_store import get_vectorizer


def load_pretrained():
    """No-op. Fitting happens at vector_store import / reload time."""
    return None


def embed_texts(texts):
    """Transform a list of strings into normalized TF-IDF vectors."""
    vec = get_vectorizer().transform(texts).toarray().astype(np.float32)
    norms = np.linalg.norm(vec, axis=1, keepdims=True)
    norms[norms == 0] = 1
    return (vec / norms).tolist()
