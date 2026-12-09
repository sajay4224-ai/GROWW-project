import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.rag.answers as answers
import app.api.corpus as corpus_api
from app.config import Settings
from app.models.chat import ChatMode
from app.models.index import IndexHealth
from app.rag.ingest import is_allowed_host
from app.rag.gemini import GeminiClient, GeminiError
from app.rag.query import QueryType, analyze_question
from app.rag.retrieval import RetrievalResult, retrieve_evidence
from app.main import app


ROOT = Path(__file__).resolve().parents[1]
SCHEMES = json.loads((ROOT / "data/schemes.json").read_text())["schemes"]
ALLOWLIST = json.loads((ROOT / "data/source_allowlist.json").read_text())
FACT_FIXTURE = json.loads(
    (ROOT / "data/fixtures/hdfc_scheme_facts.json").read_text()
)
FACT_QUESTIONS = {
    "expense_ratio": "expense ratio",
    "exit_load": "exit load",
    "minimum_sip": "minimum SIP",
    "lock_in_period": "lock-in period",
    "riskometer": "riskometer",
    "benchmark_index": "benchmark index",
}


class FixedEmbeddingProvider:
    def embed(self, texts):
        vectors = np.zeros((len(texts), 384), dtype=np.float32)
        vectors[:, 0] = 1.0
        return vectors


class FixtureIndexStore:
    def __init__(self, chunks):
        self.chunks = chunks

    def health(self):
        return IndexHealth(
            status="ready",
            last_refresh_time=datetime(2026, 12, 2, tzinfo=timezone.utc),
        )

    def vector_search(self, _query_vector, *, limit, scheme_id):
        matching = [
            chunk for chunk in self.chunks
            if not scheme_id or chunk["metadata"]["scheme_id"] == scheme_id
        ]
        return matching[:limit]

    def keyword_search(self, _query, *, limit, scheme_id):
        matching = [
            chunk for chunk in self.chunks
            if not scheme_id or chunk["metadata"]["scheme_id"] == scheme_id
        ]
        return matching[:limit]


def _fixture_chunks():
    schemes_by_id = {scheme["scheme_id"]: scheme for scheme in SCHEMES}
    chunks = []
    for scheme_facts in FACT_FIXTURE["schemes"]:
        scheme = schemes_by_id[scheme_facts["scheme_id"]]
        for field_name, fact in scheme_facts["facts"].items():
            label = field_name.replace("_", " ").title()
            text = f"{label}: {fact['value']}"
            chunks.append({
                "chunk_id": f"{scheme['scheme_id']}-{field_name}",
                "document_id": f"document-{scheme['scheme_id']}",
                "text": text,
                "status": "active",
                "score": 0.9,
                "metadata": {
                    "chunk_id": f"{scheme['scheme_id']}-{field_name}",
                    "scheme_id": scheme["scheme_id"],
                    "canonical_scheme_name": scheme["canonical_name"],
                    "document_title": scheme["canonical_name"],
                    "document_type": "curated_fixture",
                    "source_url": scheme_facts["source_url"],
                    "publication_date": fact.get("as_of_date"),
                    "effective_date": fact.get("as_of_date"),
                    "extraction_date": scheme_facts["retrieved_at"],
                    "section_heading_path": "Scheme facts",
                },
            })
    return chunks


@pytest.mark.parametrize(
    ("scheme_facts", "field_name"),
    [
        (scheme_facts, field_name)
        for scheme_facts in FACT_FIXTURE["schemes"]
        for field_name in FACT_QUESTIONS
    ],
)
def test_fixture_retrieval_covers_every_supported_scheme_fact(scheme_facts, field_name):
    scheme = next(
        scheme for scheme in SCHEMES
        if scheme["scheme_id"] == scheme_facts["scheme_id"]
    )
    question = f"{scheme['canonical_name']} {FACT_QUESTIONS[field_name]}"
    analysis = analyze_question(question, {"schemes": SCHEMES})

    result = retrieve_evidence(
        question,
        scheme_id=analysis.scheme_id,
        index_store=FixtureIndexStore(_fixture_chunks()),
        embedding_provider=FixedEmbeddingProvider(),
        allowlist=ALLOWLIST,
    )

    expected_fact = scheme_facts["facts"][field_name]
    assert analysis.scheme_id == scheme["scheme_id"]
    assert result.chunks
    assert all(
        chunk["metadata"]["scheme_id"] == scheme["scheme_id"]
        for chunk in result.chunks
    )
    assert any(expected_fact["value"] in chunk["text"] for chunk in result.chunks)
    assert all(
        urlparse(chunk["metadata"]["source_url"]).scheme == "https"
        and is_allowed_host(
            urlparse(chunk["metadata"]["source_url"]).hostname or "",
            ALLOWLIST,
        )
        for chunk in result.chunks
    )


@pytest.mark.parametrize(
    ("question", "expected_type", "expected_mode"),
    [
        (
            "Should I invest in HDFC Mid-Cap Fund?",
            QueryType.ADVISORY,
            ChatMode.REFUSAL,
        ),
        (
            "Which HDFC fund is better?",
            QueryType.COMPARISON,
            ChatMode.REFUSAL,
        ),
        (
            "When should I sell my fund?",
            QueryType.ADVISORY,
            ChatMode.REFUSAL,
        ),
        (
            "Which fund will give the highest return?",
            QueryType.COMPARISON,
            ChatMode.REFUSAL,
        ),
    ],
)
def test_content_policy_acceptance_routes_advice_and_comparisons_without_retrieval(
    question,
    expected_type,
    expected_mode,
    monkeypatch,
):
    analysis = analyze_question(question, {"schemes": SCHEMES})
    assert analysis.query_type == expected_type

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("policy acceptance questions must not retrieve evidence")

    monkeypatch.setattr(answers, "retrieve_evidence", unexpected_retrieval)
    response = answers.answer_question(question, uuid4(), settings=Settings())

    assert response.mode == expected_mode
    assert "Last updated from sources:" in response.answer
    answer_body = response.answer.split("\n\nLast updated from sources:", 1)[0]
    assert len(re.findall(r"(?<=[.!?])\s+|[.!?]$", answer_body)) <= 3
    assert response.source_url is not None
    assert response.source_url.startswith("https://")
    citations = re.findall(r"\[[^\]]+\]\((https://[^)\s]+)\)", response.answer)
    assert citations == [response.source_url]


def test_unverifiable_statement_and_elss_facts_use_safe_fallback(tmp_path):
    statement_response = answers.answer_question(
        "How do I download my consolidated account statement?",
        uuid4(),
        settings=Settings(active_index_path=str(tmp_path / "missing-index")),
    )
    elss_response = answers.answer_question(
        "What is the HDFC ELSS lock-in period?",
        uuid4(),
        settings=Settings(active_index_path=str(tmp_path / "missing-index")),
    )

    assert statement_response.mode == ChatMode.FALLBACK
    assert statement_response.answer.startswith(answers.VERIFICATION_FALLBACK)
    assert elss_response.mode == ChatMode.CLARIFICATION
    for response in (statement_response, elss_response):
        assert "Last updated from sources:" in response.answer
        assert "10 years" not in response.answer
        assert "capital gains report" not in response.answer.casefold()


def test_stale_evidence_cannot_become_a_generated_answer(monkeypatch, tmp_path):
    class ReadyIndex:
        def __init__(self, *_args):
            pass

        def health(self):
            return IndexHealth(status="ready")

    monkeypatch.setattr(answers, "IndexStore", ReadyIndex)
    monkeypatch.setattr(
        answers,
        "retrieve_evidence",
        lambda *_args, **_kwargs: RetrievalResult([], 0.0, None),
    )
    monkeypatch.setattr(
        answers,
        "GeminiClient",
        lambda **_kwargs: pytest.fail("Gemini must not receive stale-only evidence"),
    )

    response = answers.answer_question(
        "What is the expense ratio for HDFC Mid-Cap Fund?",
        uuid4(),
        settings=Settings(
            active_index_path=str(tmp_path / "index"),
            gemini_api_key="test-key",
        ),
    )

    assert response.mode == ChatMode.FALLBACK
    assert response.answer.startswith(answers.VERIFICATION_FALLBACK)


def test_refresh_endpoint_reports_busy_when_lock_is_held(monkeypatch):
    monkeypatch.setenv("CORPUS_REFRESH_SECRET", "test-refresh-secret")
    monkeypatch.setattr(
        corpus_api,
        "refresh_corpus_index",
        lambda *_args, **_kwargs: pytest.fail("A locked refresh must not start"),
    )

    with TestClient(app) as client:
        refresh_lock = client.app.state.refresh_lock
        assert asyncio.run(refresh_lock.acquire())

        response = client.post(
            "/internal/corpus/refresh",
            headers={"Authorization": "Bearer test-refresh-secret"},
        )

        assert response.status_code == 409
        assert response.json()["status"] == "busy"


def test_gemini_timeout_is_reported_as_provider_failure():
    def timeout(_request):
        raise httpx.ReadTimeout("request timed out")

    client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        base_url="https://generativelanguage.googleapis.com",
        max_attempts=1,
        transport=httpx.MockTransport(timeout),
    )

    with pytest.raises(GeminiError, match="timed out"):
        client.generate(
            "What is the expense ratio?",
            [{
                "chunk_id": "test-chunk",
                "metadata": {"source_url": SCHEMES[0]["groww_discovery_url"]},
                "text": "Expense Ratio: 0.73%.",
            }],
        )
