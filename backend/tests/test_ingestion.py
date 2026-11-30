import json

import pytest
from bs4 import BeautifulSoup

from app.config import DATA_DIR
from app.knowledge.chunk import Chunk
from app.knowledge.extract import extract_product_table
from app.knowledge.corpus import CORPUS as BUNDLED_CORPUS
from app.knowledge.store import write_chunks, write_corpus
from app.services.retrieval import vector_store


def test_product_table_extraction_keeps_l093_specs_without_inventing_missing_values():
    html = """
    <table>
      <tr>
        <th>Item #</th><th>Mat'l Type</th><th>Staking End Type</th>
        <th>Contact End Type</th><th>Feature Type</th><th>Length "OAL"</th>
        <th>Feature Width "CLW"</th><th>Feature Diameter "CLD"</th>
        <th>Staking Diameter "SD"</th><th>Contact Diameter "CD"</th>
        <th>Staking Inside or Hole Diameter "ID or HS"</th>
        <th>Contact inside or Hole Diameter "ID or HC"</th>
      </tr>
      <tr>
        <td>L093-001</td><td>N/A BR</td><td>N/A Spherical</td><td>N/A Spherical</td>
        <td>N/A Collar</td><td>N/A 0.404 in</td><td>N/A 0.046 in</td>
        <td>N/A 0.125 in</td><td>N/A 0.093 in</td><td>N/A 0.093 in</td>
        <td>N/A 0.044 in</td><td>N/A 0.044 in</td>
      </tr>
    </table>
    """
    records = extract_product_table(BeautifulSoup(html, "html.parser"))
    assert records == [{
        "item_number": "L093-001",
        "material": "BR",
        "staking_end_type": "Spherical",
        "contact_end_type": "Spherical",
        "feature_type": "Collar",
        "length_in": "0.404 in",
        "feature_width_in": "0.046 in",
        "feature_diameter_in": "0.125 in",
        "staking_diameter_in": "0.093 in",
        "contact_diameter_in": "0.093 in",
        "staking_hole_diameter_in": "0.044 in",
        "contact_hole_diameter_in": "0.044 in",
    }]
    assert "pin_type" not in records[0]


def test_ingestion_to_runtime_reload_with_temp_fixture(tmp_path):
    chunks = [
        Chunk(
            text="Bead Electronics Titanium Cryogenic Pin ZTX-900 operates down to 4 Kelvin.",
            source_url="https://beadelectronics.com/blog/cryogenic-ztx900",
            source_title="Cryogenic Pin ZTX-900",
            content_type="blog",
            chunk_index=0,
            total_chunks=1,
        )
    ]
    chunks_path = write_chunks(chunks, data_dir=tmp_path)
    corpus_path = tmp_path / "corpus.py"
    write_corpus(chunks, corpus_path=corpus_path)

    assert corpus_path.exists()
    assert "ZTX-900" in corpus_path.read_text(encoding="utf-8")

    try:
        count = vector_store.reload(chunks_path=chunks_path)
        assert count == 1
        vec = vector_store.get_vectorizer().transform(["cryogenic ZTX-900"]).toarray()[0]
        results = vector_store.search(vec, top_k=1)
        assert len(results) == 1
        assert results[0]["source_url"] == "https://beadelectronics.com/blog/cryogenic-ztx900"
        assert "4 Kelvin" in results[0]["text"]
    finally:
        # Restore real bundled corpus for any subsequent tests
        vector_store.reload()


def test_failed_empty_ingestion_does_not_corrupt_existing_corpus(tmp_path):
    chunks_path = tmp_path / "content_chunks.jsonl"
    chunks_path.write_text('{"text":"existing"}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        write_chunks([], data_dir=tmp_path)
    assert chunks_path.read_text(encoding="utf-8") == '{"text":"existing"}\n'


def test_committed_corpus_matches_runtime_jsonl():
    records = [
        json.loads(line)
        for line in (DATA_DIR / "content_chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert records
    assert len(records) == len(BUNDLED_CORPUS)
    assert [r["text"] for r in records] == [c["text"] for c in BUNDLED_CORPUS]
    assert [r["source_url"] for r in records] == [c["source_url"] for c in BUNDLED_CORPUS]


def test_invalid_knowledge_artifact_produces_clear_diagnostic(tmp_path):
    invalid = tmp_path / "content_chunks.jsonl"
    invalid.write_text("{not valid json}\n", encoding="utf-8")
    try:
        count = vector_store.reload(chunks_path=invalid)
        status = vector_store.corpus_status()
        assert count == len(BUNDLED_CORPUS)
        assert status["source"] == "corpus.py"
        assert any("invalid knowledge artefact" in d for d in status["diagnostics"])
    finally:
        vector_store.reload()


def test_bundled_corpus_retrieval_returns_bead_source():
    vector_store.reload()
    vec = vector_store.get_vectorizer().transform(
        ["Bead Electronics swaging process contact pins"]
    ).toarray()[0]
    results = vector_store.search(vec, top_k=3)
    assert results
    assert any("beadelectronics.com" in r["source_url"] for r in results)
