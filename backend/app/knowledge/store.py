"""
Write products and chunks to disk atomically, and regenerate corpus.py.
Uses a simple numpy-based vector store — no Chroma, no native deps.
"""

import ast
import json
import os
import tempfile
from pathlib import Path

import numpy as np

from app.config import APP_ROOT, DATA_DIR


def _atomic_write_text(target_path: Path, content: str):
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent), prefix=target_path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _chunk_to_dict(c):
    if isinstance(c, dict):
        return {
            "text": c["text"],
            "source_url": c["source_url"],
            "source_title": c["source_title"],
            "content_type": c["content_type"],
            "chunk_index": c.get("chunk_index", 0),
            "total_chunks": c.get("total_chunks", 1),
        }
    return {
        "text": c.text,
        "source_url": c.source_url,
        "source_title": c.source_title,
        "content_type": c.content_type,
        "chunk_index": c.chunk_index,
        "total_chunks": c.total_chunks,
    }


def write_products(products, data_dir: Path = None):
    if not isinstance(products, list) or not products:
        raise ValueError("Refusing to write empty or invalid products list")
    out_dir = data_dir or DATA_DIR
    path = out_dir / "products.json"
    _atomic_write_text(path, json.dumps(products, indent=2))
    return path


def write_chunks(chunks, data_dir: Path = None):
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("Refusing to write empty or invalid chunks list")
    out_dir = data_dir or DATA_DIR
    path = out_dir / "content_chunks.jsonl"
    lines = [json.dumps(_chunk_to_dict(c)) for c in chunks]
    _atomic_write_text(path, "\n".join(lines) + "\n")
    return path


def write_corpus(chunks, corpus_path: Path = None):
    """Regenerate app/knowledge/corpus.py atomically with syntax validation."""
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("Refusing to write empty or invalid corpus")
    target = corpus_path or (APP_ROOT / "knowledge" / "corpus.py")
    records = [_chunk_to_dict(c) for c in chunks]
    lines = [
        "# Auto-generated from content_chunks.jsonl",
        "# Embedded as a Python literal so Vercel bundles it with the function.",
        "CORPUS = [",
    ]
    for rec in records:
        lines.append("    " + repr(rec) + ",")
    lines.append("]")
    content = "\n".join(lines) + "\n"

    # Validate generated Python before replacing
    ast.parse(content)
    _atomic_write_text(target, content)
    return target


def build_vector_store(chunks, embeddings, data_dir: Path = None):
    """
    Save chunks + embeddings as a numpy .npz file and a jsonl metadata file.
    """
    if not chunks:
        raise ValueError("Cannot build vector store from empty chunks")
    out_dir = data_dir or DATA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    matrix = np.array(embeddings, dtype=np.float32)

    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    normalized = matrix / norms

    npz_path = out_dir / "embeddings.npz"
    fd, tmp_npz = tempfile.mkstemp(dir=str(out_dir), prefix="embeddings.", suffix=".tmp.npz")
    os.close(fd)
    try:
        np.savez_compressed(tmp_npz, embeddings=normalized)
        os.replace(tmp_npz, npz_path)
    except Exception:
        if os.path.exists(tmp_npz):
            os.unlink(tmp_npz)
        raise

    meta_path = out_dir / "chunk_metadata.jsonl"
    meta_lines = []
    for c in chunks:
        d = _chunk_to_dict(c)
        meta_lines.append(json.dumps({
            "text": d["text"],
            "source_url": d["source_url"],
            "source_title": d["source_title"],
            "content_type": d["content_type"],
            "chunk_index": d["chunk_index"],
        }))
    _atomic_write_text(meta_path, "\n".join(meta_lines) + "\n")

    return npz_path, meta_path
