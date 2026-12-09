from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

import numpy as np

from app.rag.embeddings import EMBEDDING_DIMENSION
from app.rag.ingest import is_allowed_host
from app.rag.query import matched_fact_terms


SEMANTIC_LIMIT = 8
LEXICAL_LIMIT = 8
MAX_EVIDENCE_CHUNKS = 5
# The current fixture-backed positive queries score above this value. Expand the
# retrieval evaluation set before lowering or treating this as a calibrated cutoff.
MIN_SEMANTIC_SCORE = 0.55
_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class RetrievalResult:
    chunks: list[dict[str, Any]]
    confidence: float
    last_updated: date | None


def _source_is_allowed(source_url: str, allowlist: dict[str, Any]) -> bool:
    parsed = urlparse(source_url)
    host = parsed.hostname
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or not is_allowed_host(host, allowlist)
    ):
        return False
    if host.lower().endswith("groww.in"):
        configured = {
            url.rstrip("/")
            for url in allowlist.get("groww_scheme_urls", [])
        }
        return parsed.geturl().rstrip("/") in configured
    return True


def _source_date(metadata: dict[str, Any]) -> date:
    for field in ("effective_date", "publication_date", "extraction_date"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value:
            continue
        try:
            return date.fromisoformat(value)
        except ValueError:
            continue
    return date.min


def _document_type_priority(metadata: dict[str, Any]) -> int:
    document_type = str(metadata.get("document_type", "")).casefold()
    if "factsheet" in document_type:
        return 4
    if "sid" in document_type:
        return 3
    if "kim" in document_type:
        return 2
    if document_type in {"amfi", "sebi"}:
        return 1
    return 0


def _lexical_overlap(question: str, text: str) -> float:
    stop_words = {
        "a", "an", "and", "are", "for", "how", "i", "in", "is", "it",
        "of", "on", "or", "the", "this", "to", "what", "which", "with",
    }
    query_terms = {
        token for token in _TOKEN_PATTERN.findall(question.casefold())
        if token not in stop_words
    }
    if not query_terms:
        return 0.0
    content_terms = set(_TOKEN_PATTERN.findall(text.casefold()))
    return len(query_terms & content_terms) / len(query_terms)


def retrieve_evidence(
    question: str,
    *,
    scheme_id: str | None,
    index_store: Any,
    embedding_provider: Any,
    allowlist: dict[str, Any],
) -> RetrievalResult:
    health = index_store.health()
    if health.status != "ready":
        return RetrievalResult([], 0.0, None)

    query_vector = np.asarray(
        embedding_provider.embed([question]),
        dtype=np.float32,
    )
    if query_vector.shape != (1, EMBEDDING_DIMENSION):
        raise ValueError("Query embedding provider returned an invalid shape")

    semantic_results = index_store.vector_search(
        query_vector[0],
        limit=SEMANTIC_LIMIT,
        scheme_id=scheme_id,
    )
    lexical_queries = [question]
    lexical_queries.extend(matched_fact_terms(question))
    lexical_results: list[dict[str, Any]] = []
    for lexical_query in dict.fromkeys(lexical_queries):
        results = index_store.keyword_search(
            lexical_query,
            limit=LEXICAL_LIMIT,
            scheme_id=scheme_id,
        )
        lexical_results.extend(
            (rank, result) for rank, result in enumerate(results, start=1)
        )

    candidates: dict[str, dict[str, Any]] = {}
    for rank, result in enumerate(semantic_results, start=1):
        chunk_id = result.get("chunk_id")
        metadata = result.get("metadata")
        if not isinstance(chunk_id, str) or not isinstance(metadata, dict):
            continue
        score = float(result.get("score", 0.0))
        candidates[chunk_id] = {
            **result,
            "semantic_score": score,
            "semantic_rank": rank,
            "lexical_rank": None,
        }

    for rank, result in lexical_results:
        chunk_id = result.get("chunk_id")
        metadata = result.get("metadata")
        if not isinstance(chunk_id, str) or not isinstance(metadata, dict):
            continue
        existing = candidates.get(chunk_id)
        if existing is None:
            existing = {
                **result,
                "semantic_score": 0.0,
                "semantic_rank": None,
                "lexical_rank": rank,
            }
            candidates[chunk_id] = existing
        elif (
            existing["lexical_rank"] is None
            or rank < existing["lexical_rank"]
        ):
            existing["lexical_rank"] = rank

    fact_terms = matched_fact_terms(question)
    ranked: list[dict[str, Any]] = []
    for result in candidates.values():
        metadata = result["metadata"]
        source_url = metadata.get("source_url")
        if (
            result.get("status") != "active"
            or not isinstance(source_url, str)
            or not _source_is_allowed(source_url, allowlist)
            or not isinstance(result.get("text"), str)
        ):
            continue
        if scheme_id and metadata.get("scheme_id") != scheme_id:
            continue
        if fact_terms and not any(
            term in result["text"].casefold()
            or term.replace(" ", "-") in result["text"].casefold()
            for term in fact_terms
        ):
            continue

        semantic_score = result["semantic_score"]
        lexical_rank = result["lexical_rank"]
        lexical_score = 1 / lexical_rank if lexical_rank else 0.0
        result["lexical_overlap"] = _lexical_overlap(question, result["text"])
        result["rank_score"] = (
            0.55 * semantic_score
            + 0.25 * lexical_score
            + 0.20 * result["lexical_overlap"]
        )
        ranked.append(result)

    ranked.sort(
        key=lambda item: (
            item["rank_score"],
            _document_type_priority(item["metadata"]),
            _source_date(item["metadata"]),
        ),
        reverse=True,
    )
    selected = ranked[:MAX_EVIDENCE_CHUNKS]
    confidence = max(
        (float(item["semantic_score"]) for item in selected),
        default=0.0,
    )
    has_direct_lexical_match = any(
        item["lexical_rank"] is not None
        and (not fact_terms or any(
            term in item["text"].casefold()
            or term.replace(" ", "-") in item["text"].casefold()
            for term in fact_terms
        ))
        for item in selected
    )
    if confidence < MIN_SEMANTIC_SCORE and not has_direct_lexical_match:
        selected = []

    updated = health.last_refresh_time
    if isinstance(updated, datetime):
        updated_date = updated.date()
    else:
        updated_date = None
    return RetrievalResult(selected, confidence, updated_date)
