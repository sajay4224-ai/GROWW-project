import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.api.health as health_api
from app.config import Settings
from app.main import app
from app.rag.embeddings import EMBEDDING_DIMENSION, MODEL_ID, MODEL_REVISION
from app.rag.index import IndexStore
from app.rag.refresh import refresh_corpus_index


ROOT = Path(__file__).resolve().parents[1]
SCHEMES = json.loads((ROOT / "data/schemes.json").read_text())["schemes"]
ALLOWLIST = json.loads((ROOT / "data/source_allowlist.json").read_text())


class FixedEmbeddingProvider:
    model_id = MODEL_ID
    model_revision = MODEL_REVISION

    def embed(self, texts):
        vectors = np.zeros((len(texts), EMBEDDING_DIMENSION), dtype=np.float32)
        for row, text in enumerate(texts):
            vectors[row, sum(text.encode("utf-8")) % EMBEDDING_DIMENSION] = 1.0
        return vectors


def _source_result(failed_scheme_id=None):
    reports = []
    chunks = []
    for scheme_number, scheme in enumerate(SCHEMES, start=1):
        source_url = scheme["groww_discovery_url"]
        if scheme["scheme_id"] == failed_scheme_id:
            reports.append({
                "canonical_source_url": source_url,
                "scheme_id": scheme["scheme_id"],
                "review_status": "failed",
                "review_reasons": ["Network request failed"],
            })
            continue

        checksum = hashlib.sha256(scheme["scheme_id"].encode()).hexdigest()
        document_id = f"document-{scheme['scheme_id']}"
        chunk_id = hashlib.sha256(f"{source_url}|{checksum}".encode()).hexdigest()
        content = f"Expense Ratio: {scheme_number}.00%"
        embedding_text = f"{scheme['canonical_name']} {content}"
        chunks.append({
            "text": content,
            "embedding_text": embedding_text,
            "metadata": {
                "chunk_id": chunk_id,
                "document_id": document_id,
                "scheme_id": scheme["scheme_id"],
                "canonical_scheme_name": scheme["canonical_name"],
                "document_title": scheme["canonical_name"],
                "document_type": "html",
                "source_url": source_url,
                "publication_date": None,
                "extraction_date": "2026-12-06",
                "section_heading_path": "Scheme facts",
                "page_number": None,
                "chunk_sequence": 1,
                "content_checksum": hashlib.sha256(content.encode()).hexdigest(),
                "index_version": "source-version",
            },
        })
        reports.append({
            "canonical_source_url": source_url,
            "final_url": source_url,
            "final_host": urlparse(source_url).hostname,
            "document_checksum": checksum,
            "title": scheme["canonical_name"],
            "document_type": "html",
            "scheme_id": scheme["scheme_id"],
            "publication_date": None,
            "extraction_date": "2026-12-06",
            "extraction_warnings": [],
            "review_status": "approved",
        })
    return {
        "documents_checked": len(reports),
        "reports": reports,
        "chunking": {"chunks": chunks},
    }


def test_refresh_builds_sqlite_fts_vectors_and_health(tmp_path: Path):
    provider = FixedEmbeddingProvider()
    result = refresh_corpus_index(
        tmp_path / "index",
        source_result=_source_result(),
        embedding_provider=provider,
    )
    store = IndexStore(tmp_path / "index", ALLOWLIST)

    assert result.status == "ok"
    assert result.documents_changed == len(SCHEMES)
    assert result.chunks_indexed == len(SCHEMES)
    health = store.health()
    assert health.status == "ready"
    assert health.document_count == len(SCHEMES)
    assert health.chunk_count == len(SCHEMES)
    assert len(health.scheme_coverage) == len(SCHEMES)
    assert health.stale_or_failed_source_count == 0

    snapshot = store.load_snapshot()
    assert snapshot is not None
    assert snapshot["metadata"]["model_id"] == MODEL_ID
    assert len(snapshot["chunks"]) == len(SCHEMES)
    results = store.keyword_search("expense ratio", limit=3)
    assert len(results) == 3
    vector_results = store.vector_search(
        snapshot["chunks"][0]["embedding"],
        limit=1,
    )
    assert vector_results[0]["score"] == pytest.approx(1.0)

    unchanged = refresh_corpus_index(
        tmp_path / "index",
        source_result=_source_result(),
        embedding_provider=provider,
    )
    assert unchanged.index_version == result.index_version
    assert unchanged.documents_changed == 0


def test_failed_source_retains_last_known_good_chunks_as_stale(tmp_path: Path):
    index_root = tmp_path / "index"
    provider = FixedEmbeddingProvider()
    refresh_corpus_index(
        index_root,
        source_result=_source_result(),
        embedding_provider=provider,
    )
    failed_scheme = SCHEMES[0]
    refresh = refresh_corpus_index(
        index_root,
        source_result=_source_result(failed_scheme["scheme_id"]),
        embedding_provider=provider,
    )

    store = IndexStore(index_root, ALLOWLIST)
    health = store.health()
    assert refresh.status == "ok"
    assert refresh.stale_or_failed_sources == [failed_scheme["groww_discovery_url"]]
    assert health.stale_or_failed_source_count == 1
    assert len(health.scheme_coverage) == len(SCHEMES)

    old_chunk = next(
        chunk
        for chunk in store.load_snapshot()["chunks"]
        if chunk["metadata"]["scheme_id"] == failed_scheme["scheme_id"]
    )
    assert store.vector_search(
        old_chunk["embedding"],
        scheme_id=failed_scheme["scheme_id"],
    ) == []
    stale_results = store.vector_search(
        old_chunk["embedding"],
        scheme_id=failed_scheme["scheme_id"],
        include_stale=True,
    )
    assert stale_results[0]["status"] == "stale"


@pytest.mark.parametrize("path", ["/health/corpus", "/api/corpus-health"])
def test_corpus_health_endpoint_reports_index_without_chunk_text(
    tmp_path,
    monkeypatch,
    path,
):
    index_root = tmp_path / "index"
    refresh_corpus_index(
        index_root,
        source_result=_source_result(),
        embedding_provider=FixedEmbeddingProvider(),
    )
    monkeypatch.setattr(
        health_api,
        "get_settings",
        lambda: Settings(active_index_path=str(index_root)),
    )

    with TestClient(app) as client:
        response = client.get(path)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["document_count"] == len(SCHEMES)
    assert body["chunk_count"] == len(SCHEMES)
    assert "chunks" not in body
    assert "Expense Ratio" not in response.text


def test_invalid_candidate_does_not_replace_active_index(tmp_path: Path):
    index_root = tmp_path / "index"
    provider = FixedEmbeddingProvider()
    refresh_corpus_index(
        index_root,
        source_result=_source_result(),
        embedding_provider=provider,
    )
    store = IndexStore(index_root, ALLOWLIST)
    previous_pointer = (index_root / "active.json").read_text()

    incomplete = _source_result()
    incomplete["reports"] = incomplete["reports"][1:]
    incomplete["chunking"]["chunks"] = incomplete["chunking"]["chunks"][1:]
    with pytest.raises(ValueError, match="missing scheme coverage"):
        refresh_corpus_index(
            index_root,
            source_result=incomplete,
            embedding_provider=provider,
        )

    assert (index_root / "active.json").read_text() == previous_pointer
    assert store.health().status == "ready"
    assert not list(index_root.glob(".candidate-*"))
