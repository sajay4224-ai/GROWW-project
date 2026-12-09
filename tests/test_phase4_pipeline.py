import json
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import numpy as np
import pytest

import app.rag.answers as answers
from app.config import Settings
from app.models.chat import ChatMode
from app.models.index import IndexHealth
from app.rag.gemini import GeminiClient, GeminiError
from app.rag.query import QueryType, analyze_question
from app.rag.retrieval import RetrievalResult, retrieve_evidence


ROOT = Path(__file__).resolve().parents[1]
SCHEMES = json.loads((ROOT / "data/schemes.json").read_text())["schemes"]
ALLOWLIST = json.loads((ROOT / "data/source_allowlist.json").read_text())
MID_CAP = SCHEMES[0]
SMALL_CAP = SCHEMES[1]


def _chunk(scheme, *, chunk_id, text, score=0.7, status="active"):
    return {
        "chunk_id": chunk_id,
        "document_id": f"document-{chunk_id}",
        "text": text,
        "status": status,
        "score": score,
        "metadata": {
            "chunk_id": chunk_id,
            "scheme_id": scheme["scheme_id"],
            "canonical_scheme_name": scheme["canonical_name"],
            "document_title": scheme["canonical_name"],
            "document_type": "html",
            "source_url": scheme["groww_discovery_url"],
            "publication_date": "2026-11-30",
            "effective_date": "2026-11-30",
            "extraction_date": "2026-12-01",
            "section_heading_path": "Scheme facts",
        },
    }


class FixedEmbeddingProvider:
    def embed(self, texts):
        vectors = np.zeros((len(texts), 384), dtype=np.float32)
        vectors[:, 0] = 1.0
        return vectors


class FakeIndexStore:
    def __init__(self, vector_results, lexical_results=None, status="ready"):
        self.vector_results = vector_results
        self.lexical_results = lexical_results or []
        self.status = status
        self.vector_scheme_ids = []
        self.keyword_scheme_ids = []

    def health(self):
        return IndexHealth(
            status=self.status,
            last_refresh_time=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

    def vector_search(self, _query_vector, *, limit, scheme_id):
        self.vector_scheme_ids.append(scheme_id)
        return self.vector_results[:limit]

    def keyword_search(self, _query, *, limit, scheme_id):
        self.keyword_scheme_ids.append(scheme_id)
        return self.lexical_results[:limit]


def test_query_analysis_normalizes_aliases_and_routes_ambiguous_names():
    alias = analyze_question(
        "  HDFC MID CAP: expense-ratio? ",
        {"schemes": SCHEMES},
    )
    assert alias.normalized_question == "hdfc mid cap expense ratio"
    assert alias.scheme_id == MID_CAP["scheme_id"]
    assert alias.scheme_specific is True
    assert alias.query_type == QueryType.FACTUAL

    ambiguous = analyze_question(
        "HDFC mid-cap vs HDFC small-cap",
        {"schemes": SCHEMES},
    )
    assert ambiguous.ambiguous_scheme is True
    assert ambiguous.query_type == QueryType.COMPARISON


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Should I invest in this fund?", QueryType.ADVISORY),
        ("What are the historical returns?", QueryType.OUT_OF_SCOPE),
        ("My PAN is ABCDE1234F", QueryType.SENSITIVE),
        ("Compare cats and dogs", QueryType.OUT_OF_SCOPE),
        ("Should I buy cryptocurrency?", QueryType.OUT_OF_SCOPE),
        ("What are bitcoin returns?", QueryType.OUT_OF_SCOPE),
        ("What is the weather today?", QueryType.OUT_OF_SCOPE),
        ("Explain quantum physics", QueryType.OUT_OF_SCOPE),
        ("What is a mutual fund?", QueryType.EDUCATIONAL),
        (
            "How do I download my consolidated account statement?",
            QueryType.FACTUAL,
        ),
    ],
)
def test_query_policy_classification(question, expected):
    assert analyze_question(question, {"schemes": SCHEMES}).query_type == expected


def test_retrieval_hard_filters_scheme_and_ranks_merged_candidates():
    matching = _chunk(
        MID_CAP,
        chunk_id="mid-expense",
        text="Expense Ratio: 0.73% as of 2026-11-30.",
        score=0.68,
    )
    wrong_scheme = _chunk(
        SMALL_CAP,
        chunk_id="small-expense",
        text="Expense Ratio: 0.55% as of 2026-11-30.",
        score=0.99,
    )
    index = FakeIndexStore(
        [wrong_scheme, matching],
        lexical_results=[matching, wrong_scheme],
    )

    result = retrieve_evidence(
        "What is the expense ratio for HDFC Mid Cap Fund?",
        scheme_id=MID_CAP["scheme_id"],
        index_store=index,
        embedding_provider=FixedEmbeddingProvider(),
        allowlist=ALLOWLIST,
    )

    assert [chunk["chunk_id"] for chunk in result.chunks] == ["mid-expense"]
    assert result.confidence == pytest.approx(0.68)
    assert index.vector_scheme_ids == [MID_CAP["scheme_id"]]
    assert index.keyword_scheme_ids
    assert set(index.keyword_scheme_ids) == {MID_CAP["scheme_id"]}


def test_retrieval_excludes_stale_and_rejects_weak_semantic_matches():
    stale = _chunk(
        MID_CAP,
        chunk_id="stale-expense",
        text="Expense Ratio: 0.73%.",
        score=0.95,
        status="stale",
    )
    index = FakeIndexStore([stale])
    stale_result = retrieve_evidence(
        "expense ratio",
        scheme_id=MID_CAP["scheme_id"],
        index_store=index,
        embedding_provider=FixedEmbeddingProvider(),
        allowlist=ALLOWLIST,
    )
    assert stale_result.chunks == []

    weak = _chunk(
        MID_CAP,
        chunk_id="weak-expense",
        text="Expense Ratio: 0.73%.",
        score=0.2,
    )
    weak_result = retrieve_evidence(
        "expense ratio",
        scheme_id=MID_CAP["scheme_id"],
        index_store=FakeIndexStore([weak]),
        embedding_provider=FixedEmbeddingProvider(),
        allowlist=ALLOWLIST,
    )
    assert weak_result.chunks == []


def test_retrieval_does_not_embed_when_index_is_unavailable():
    class UnexpectedEmbeddingProvider:
        def embed(self, _texts):
            raise AssertionError("query should not be embedded")

    result = retrieve_evidence(
        "expense ratio",
        scheme_id=None,
        index_store=FakeIndexStore([], status="unavailable"),
        embedding_provider=UnexpectedEmbeddingProvider(),
        allowlist=ALLOWLIST,
    )
    assert result.chunks == []


def test_answer_validator_requires_grounded_numbers_and_one_allowed_citation():
    source_url = MID_CAP["groww_discovery_url"]
    footer = "Last updated from sources: 2026-12-01"
    evidence = "Expense Ratio: 0.73% as of 2026-11-30."
    valid = (
        "The expense ratio is 0.73%. "
        f"[Scheme facts]({source_url}).\n\n{footer}"
    )
    assert answers.validate_answer(
        valid,
        citation_urls=[source_url],
        allowlist=ALLOWLIST,
        footer_date="2026-12-01",
        evidence_text=evidence,
        require_grounding=True,
    ) == source_url

    unsupported_number = valid.replace("0.73%", "0.91%")
    with pytest.raises(answers.ResponseValidationError, match="unsupported number"):
        answers.validate_answer(
            unsupported_number,
            citation_urls=[source_url],
            allowlist=ALLOWLIST,
            footer_date="2026-12-01",
            evidence_text=evidence,
            require_grounding=True,
        )

    unsupported_claim = valid.replace(
        "The expense ratio is 0.73%.",
        "The scheme has a dependable long-term outcome.",
    )
    with pytest.raises(
        answers.ResponseValidationError,
        match="not sufficiently grounded",
    ):
        answers.validate_answer(
            unsupported_claim,
            citation_urls=[source_url],
            allowlist=ALLOWLIST,
            footer_date="2026-12-01",
            evidence_text=evidence,
            require_grounding=True,
        )

    comparative_claim = valid.replace(
        "The expense ratio is 0.73%.",
        "The expense ratio is better than other schemes at 0.73%.",
    )
    with pytest.raises(answers.ResponseValidationError, match="disallowed advice"):
        answers.validate_answer(
            comparative_claim,
            citation_urls=[source_url],
            allowlist=ALLOWLIST,
            footer_date="2026-12-01",
            evidence_text=evidence,
            require_grounding=True,
        )

    unsafe_citation = valid.replace(source_url, "https://example.com/facts")
    with pytest.raises(answers.ResponseValidationError, match="approved sources"):
        answers.validate_answer(
            unsafe_citation,
            citation_urls=[source_url],
            allowlist=ALLOWLIST,
            footer_date="2026-12-01",
            evidence_text=evidence,
            require_grounding=True,
        )


def test_gemini_request_contains_only_current_question_and_evidence():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["headers"] = request.headers
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {
                        "parts": [{"text": "Grounded response"}],
                    },
                }],
            },
        )

    source = _chunk(
        MID_CAP,
        chunk_id="mid-expense",
        text="Expense Ratio: 0.73%.",
    )
    client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        base_url="https://generativelanguage.googleapis.com",
        max_attempts=1,
        transport=httpx.MockTransport(handler),
    )
    result = client.generate(
        "hdfc mid cap expense ratio",
        [source],
    )

    user_text = captured["payload"]["contents"][0]["parts"][0]["text"]
    assert result == "Grounded response"
    assert captured["url"].endswith(
        "/v1beta/models/gemini-3.5-flash-lite:generateContent"
    )
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    assert "normalized_question" in user_text
    assert "Expense Ratio: 0.73%." in user_text
    assert "update_footer" not in user_text
    assert "do not include" in captured["payload"]["systemInstruction"]["parts"][0]["text"]
    assert "thread_id" not in user_text
    assert "prior" not in user_text.casefold()


@pytest.mark.parametrize(
    ("question", "expected_mode"),
    [
        ("Compare HDFC mid cap and HDFC small cap", ChatMode.REFUSAL),
        ("Should I invest in HDFC mid cap?", ChatMode.REFUSAL),
        ("What are the returns for HDFC mid cap?", ChatMode.PERFORMANCE),
        ("My PAN is ABCDE1234F", ChatMode.REFUSAL),
        ("Compare cats and dogs", ChatMode.REFUSAL),
        ("Should I buy cryptocurrency?", ChatMode.REFUSAL),
        ("What are bitcoin returns?", ChatMode.REFUSAL),
        ("Explain quantum physics", ChatMode.REFUSAL),
        ("What is the expense ratio?", ChatMode.CLARIFICATION),
        ("HDFC mid cap", ChatMode.CLARIFICATION),
    ],
)
def test_policy_routes_terminate_without_retrieval(
    question,
    expected_mode,
    monkeypatch,
):
    def unexpected_retrieval(*args, **kwargs):
        raise AssertionError("policy route must exit before retrieval")

    monkeypatch.setattr(answers, "retrieve_evidence", unexpected_retrieval)
    response = answers.answer_question(
        question,
        uuid4(),
        settings=Settings(),
    )
    assert response.mode == expected_mode
    assert "Last updated from sources:" in response.answer
    if question in {
        "Compare cats and dogs",
        "Should I buy cryptocurrency?",
        "What are bitcoin returns?",
        "Explain quantum physics",
    }:
        assert response.source_url is None
        assert "https://" not in response.answer
    else:
        assert response.source_url is not None
        assert response.source_url.startswith("https://")
    assert "ABCDE1234F" not in response.answer


def test_missing_index_returns_exact_verification_fallback(tmp_path):
    response = answers.answer_question(
        "What is the expense ratio for HDFC Mid Cap Fund?",
        uuid4(),
        settings=Settings(active_index_path=str(tmp_path / "missing-index")),
    )
    assert response.mode == ChatMode.FALLBACK
    assert response.answer.startswith(answers.VERIFICATION_FALLBACK)
    assert response.source_url == MID_CAP["factsheet_url"]


def test_grounded_answer_returns_validated_generated_response(monkeypatch):
    source = _chunk(
        MID_CAP,
        chunk_id="mid-expense",
        text="Expense Ratio: 0.73% as of 2026-11-30.",
    )

    class ReadyIndex:
        def __init__(self, *_args):
            pass

        def health(self):
            return IndexHealth(
                status="ready",
                last_refresh_time=datetime(2026, 12, 1, tzinfo=timezone.utc),
            )

    class FakeGeminiClient:
        def __init__(self, **_kwargs):
            pass

        def generate(self, _question, _evidence):
            return (
                "The expense ratio is 0.73%. "
                "[Official factsheet](https://www.hdfcfund.com/mutual-funds/factsheets)"
            )

    monkeypatch.setattr(answers, "IndexStore", ReadyIndex)
    monkeypatch.setattr(answers, "get_embedding_provider", lambda: FixedEmbeddingProvider())
    monkeypatch.setattr(
        answers,
        "retrieve_evidence",
        lambda *args, **kwargs: RetrievalResult(
            [source],
            confidence=0.72,
            last_updated=date(2026, 12, 1),
        ),
    )
    monkeypatch.setattr(answers, "GeminiClient", FakeGeminiClient)
    thread_id = uuid4()

    response = answers.answer_question(
        "What is the expense ratio for HDFC Mid Cap Fund?",
        thread_id,
        settings=Settings(gemini_api_key="test-key"),
    )

    assert response.mode == ChatMode.ANSWER
    assert response.thread_id == thread_id
    assert response.source_url == MID_CAP["groww_discovery_url"]
    assert "0.73%" in response.answer
    assert response.answer.count(MID_CAP["groww_discovery_url"]) == 1
    assert "hdfcfund.com/mutual-funds/factsheets" not in response.answer
    assert "Last updated from sources: 2026-12-01" in response.answer


def test_gemini_failure_uses_verification_fallback(monkeypatch):
    source = _chunk(
        MID_CAP,
        chunk_id="mid-expense",
        text="Expense Ratio: 0.73% as of 2026-11-30.",
    )

    class ReadyIndex:
        def __init__(self, *_args):
            pass

        def health(self):
            return IndexHealth(status="ready")

    class FailingGeminiClient:
        def __init__(self, **_kwargs):
            pass

        def generate(self, *_args, **_kwargs):
            raise GeminiError("provider unavailable")

    monkeypatch.setattr(answers, "IndexStore", ReadyIndex)
    monkeypatch.setattr(answers, "get_embedding_provider", lambda: FixedEmbeddingProvider())
    monkeypatch.setattr(
        answers,
        "retrieve_evidence",
        lambda *args, **kwargs: RetrievalResult([source], 0.7, None),
    )
    monkeypatch.setattr(answers, "GeminiClient", FailingGeminiClient)

    response = answers.answer_question(
        "What is the expense ratio for HDFC Mid Cap Fund?",
        uuid4(),
        settings=Settings(gemini_api_key="test-key"),
    )

    assert response.mode == ChatMode.FALLBACK
    assert response.answer.startswith(answers.VERIFICATION_FALLBACK)
