from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np

from app.config import get_settings
from app.models.index import RefreshResponse
from app.rag.chunk import CHUNKER_VERSION
from app.rag.embeddings import (
    EMBEDDING_DIMENSION,
    MODEL_ID,
    MODEL_REVISION,
    get_embedding_provider,
)
from app.rag.index import IndexStore
from app.rag.ingest import load_json
from scripts.refresh_corpus import run_live_refresh


ROOT = Path(__file__).resolve().parents[2]


def refresh_corpus_index(
    index_root: str | Path,
    *,
    timeout: float = 20.0,
    source_result: dict[str, Any] | None = None,
    embedding_provider: Any | None = None,
    refreshed_at: datetime | None = None,
) -> RefreshResponse:
    schemes = load_json(ROOT / "data/schemes.json")
    allowlist = load_json(ROOT / "data/source_allowlist.json")
    store = IndexStore(index_root, allowlist)
    previous = store.load_snapshot()
    result = source_result
    if result is None:
        result = run_live_refresh(
            timeout=timeout,
            inspection_cache=os.getenv("INSPECTION_CACHE_PATH"),
        )
    reports = result.get("reports")
    chunking = result.get("chunking")
    if not isinstance(reports, list) or not isinstance(chunking, dict):
        raise ValueError("Source refresh returned an invalid result")

    previous_documents = {
        item["canonical_source_url"]: item
        for item in (previous["documents"] if previous else [])
    }
    previous_chunks: dict[str, list[dict[str, Any]]] = {}
    if previous:
        for chunk in previous["chunks"]:
            previous_chunks.setdefault(chunk["metadata"]["source_url"], []).append(chunk)

    refreshed_chunks: dict[str, list[dict[str, Any]]] = {}
    for chunk in chunking.get("chunks", []):
        if not isinstance(chunk, dict) or not isinstance(chunk.get("metadata"), dict):
            raise ValueError("Source refresh returned a malformed chunk")
        source_url = chunk["metadata"].get("source_url")
        if not isinstance(source_url, str) or not source_url:
            raise ValueError("Source refresh returned a chunk without a source URL")
        refreshed_chunks.setdefault(source_url, []).append(chunk)

    documents: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []
    changed_count = 0
    seen_sources: set[str] = set()
    for report in reports:
        if not isinstance(report, dict):
            raise ValueError("Source refresh returned a malformed report")
        source_url = report.get("canonical_source_url")
        if not isinstance(source_url, str) or not source_url:
            raise ValueError("Source refresh returned a report without a source URL")
        if source_url in seen_sources:
            raise ValueError(f"Source refresh returned duplicate URL: {source_url}")
        seen_sources.add(source_url)

        old_document = previous_documents.get(source_url)
        old_chunks = previous_chunks.get(source_url, [])
        current_chunks = refreshed_chunks.get(source_url, [])
        checksum = report.get("document_checksum")
        approved = report.get("review_status") == "approved" and bool(checksum)
        if approved:
            if (
                old_document
                and old_document.get("document_checksum") == checksum
                and _same_chunks(old_chunks, current_chunks)
            ):
                document = dict(old_document)
                document["status"] = "active"
                document["warnings"] = []
                selected_chunks = [dict(chunk) for chunk in old_chunks]
            elif current_chunks:
                document = _document_from_report(report, current_chunks)
                document["status"] = "active"
                document["warnings"] = list(report.get("extraction_warnings", []))
                selected_chunks = [_fresh_chunk(chunk) for chunk in current_chunks]
            elif old_document and old_chunks:
                document = dict(old_document)
                document["status"] = "stale"
                document["warnings"] = ["Approved source produced no indexable chunks"]
                selected_chunks = [dict(chunk) for chunk in old_chunks]
            else:
                document = _document_from_report(report, [])
                document["status"] = "active"
                document["warnings"] = list(report.get("extraction_warnings", []))
                selected_chunks = []

            if not old_document or old_document.get("document_checksum") != checksum:
                changed_count += 1
        elif old_document and old_chunks:
            document = dict(old_document)
            document["status"] = "stale"
            document["warnings"] = _failure_reasons(report)
            selected_chunks = [dict(chunk) for chunk in old_chunks]
        else:
            document = _failed_document(report, source_url)
            selected_chunks = []

        documents.append(document)
        chunks.extend(selected_chunks)

    settings = get_settings()
    model_id = settings.embedding_model
    model_revision = settings.embedding_model_revision
    if (model_id, model_revision) != (MODEL_ID, MODEL_REVISION):
        raise ValueError("Only the pinned embedding model revision is supported")
    if embedding_provider is not None:
        model_id = embedding_provider.model_id
        model_revision = embedding_provider.model_revision
        if (model_id, model_revision) != (MODEL_ID, MODEL_REVISION):
            raise ValueError("Embedding provider does not match the pinned model")
    reused_model = bool(
        previous
        and previous["metadata"].get("model_id") == model_id
        and previous["metadata"].get("model_revision") == model_revision
    )
    if not reused_model:
        for chunk in chunks:
            chunk["embedding"] = None

    index_version = _index_version(
        documents,
        chunks,
        schemes,
        model_id,
        model_revision,
    )
    for chunk in chunks:
        metadata = dict(chunk["metadata"])
        metadata["index_version"] = index_version
        chunk["metadata"] = metadata

    reusable_embeddings: dict[str, dict[str, Any]] = {}
    if (
        previous
        and previous["metadata"].get("model_id") == model_id
        and previous["metadata"].get("model_revision") == model_revision
    ):
        reusable_embeddings = {
            chunk["chunk_id"]: chunk
            for chunk in previous["chunks"]
        }

    missing_embeddings: list[dict[str, Any]] = []
    for chunk in chunks:
        previous_chunk = reusable_embeddings.get(chunk["chunk_id"])
        if (
            chunk.get("embedding") is None
            and previous_chunk
            and previous_chunk["embedding_text"] == chunk["embedding_text"]
        ):
            chunk["embedding"] = previous_chunk["embedding"]
        elif chunk.get("embedding") is None:
            missing_embeddings.append(chunk)

    if missing_embeddings:
        provider = embedding_provider or get_embedding_provider()
        if (provider.model_id, provider.model_revision) != (MODEL_ID, MODEL_REVISION):
            raise ValueError("Embedding provider does not match the pinned model")
        vectors = np.asarray(
            provider.embed([chunk["embedding_text"] for chunk in missing_embeddings]),
            dtype=np.float32,
        )
        if vectors.shape != (len(missing_embeddings), EMBEDDING_DIMENSION):
            raise ValueError("Embedding provider returned an invalid vector shape")
        if not np.isfinite(vectors).all():
            raise ValueError("Embedding provider returned non-finite vectors")
        norms = np.linalg.norm(vectors, axis=1)
        if not np.allclose(norms, 1.0, rtol=1e-4, atol=1e-4):
            raise ValueError("Embedding provider returned non-normalized vectors")
        for chunk, vector in zip(missing_embeddings, vectors, strict=True):
            chunk["embedding"] = vector

    refreshed_at = refreshed_at or datetime.now(timezone.utc)
    store.promote_candidate(
        index_version=index_version,
        documents=documents,
        chunks=chunks,
        schemes=schemes,
        model_id=model_id,
        model_revision=model_revision,
        refreshed_at=refreshed_at,
    )
    stale_or_failed = [
        document["canonical_source_url"]
        for document in documents
        if document["status"] in {"stale", "failed", "quarantined"}
    ]
    return RefreshResponse(
        status="ok",
        documents_checked=int(result.get("documents_checked", len(reports))),
        documents_changed=changed_count,
        chunks_indexed=len(chunks),
        index_version=index_version,
        stale_or_failed_sources=stale_or_failed,
        message=(
            "Refresh completed with stale or failed sources"
            if stale_or_failed
            else "Refresh completed"
        ),
    )


def _document_from_report(
    report: dict[str, Any],
    chunks: list[dict[str, Any]],
) -> dict[str, Any]:
    source_url = report["canonical_source_url"]
    final_url = report.get("final_url") or source_url
    final_host = report.get("final_host") or urlparse(final_url).hostname or ""
    first_chunk_metadata = chunks[0].get("metadata", {}) if chunks else {}
    document_id = first_chunk_metadata.get("document_id") or hashlib.sha256(
        f"{source_url}|{report.get('document_checksum', '')}".encode("utf-8")
    ).hexdigest()[:32]
    return {
        "document_id": document_id,
        "canonical_source_url": source_url,
        "final_url": final_url,
        "final_host": final_host,
        "document_checksum": report.get("document_checksum"),
        "title": report.get("title") or "",
        "document_type": report.get("document_type") or "",
        "scheme_id": report.get("scheme_id"),
        "publication_date": report.get("publication_date"),
        "extraction_date": report.get("extraction_date"),
        "warnings": [],
    }


def _failed_document(report: dict[str, Any], source_url: str) -> dict[str, Any]:
    final_url = report.get("final_url") or source_url
    final_host = report.get("final_host") or urlparse(final_url).hostname or ""
    return {
        "document_id": hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:32],
        "canonical_source_url": source_url,
        "final_url": final_url,
        "final_host": final_host,
        "document_checksum": None,
        "title": report.get("title") or "",
        "document_type": report.get("document_type") or "",
        "scheme_id": report.get("scheme_id"),
        "publication_date": None,
        "extraction_date": None,
        "status": "failed",
        "warnings": _failure_reasons(report),
    }


def _failure_reasons(report: dict[str, Any]) -> list[str]:
    reasons = report.get("review_reasons") or []
    if not reasons:
        reasons = report.get("extraction_warnings") or []
    if not reasons:
        reasons = ["Source was not approved during refresh"]
    return [str(reason) for reason in reasons]


def _fresh_chunk(chunk: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(chunk["metadata"])
    return {
        "chunk_id": metadata["chunk_id"],
        "document_id": metadata["document_id"],
        "text": chunk["text"],
        "embedding_text": chunk["embedding_text"],
        "metadata": metadata,
        "embedding": None,
    }


def _index_version(
    documents: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    schemes: dict[str, Any],
    model_id: str,
    model_revision: str,
) -> str:
    material = {
        "model_id": model_id,
        "model_revision": model_revision,
        "chunker_version": CHUNKER_VERSION,
        "schemes": [
            (
                scheme["scheme_id"],
                scheme["canonical_name"],
                scheme.get("search_aliases", []),
            )
            for scheme in schemes["schemes"]
        ],
        "documents": [
            (
                document["canonical_source_url"],
                document.get("final_url"),
                document.get("final_host"),
                document.get("document_checksum"),
                document["status"],
                document.get("warnings", []),
            )
            for document in sorted(
                documents,
                key=lambda item: item["canonical_source_url"],
            )
        ],
        "chunks": [
            (
                chunk["chunk_id"],
                chunk["document_id"],
                chunk["metadata"].get("content_checksum"),
                chunk["embedding_text"],
            )
            for chunk in sorted(chunks, key=lambda item: item["chunk_id"])
        ],
    }
    encoded = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _same_chunks(
    previous_chunks: list[dict[str, Any]],
    current_chunks: list[dict[str, Any]],
) -> bool:
    if not previous_chunks or len(previous_chunks) != len(current_chunks):
        return False
    previous_by_id = {chunk["chunk_id"]: chunk for chunk in previous_chunks}
    for current in current_chunks:
        metadata = current["metadata"]
        previous = previous_by_id.get(metadata.get("chunk_id"))
        if (
            previous is None
            or previous["text"] != current.get("text")
            or previous["embedding_text"] != current.get("embedding_text")
        ):
            return False
    return True
