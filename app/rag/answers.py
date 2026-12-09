from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from app.config import Settings, get_settings
from app.models.chat import ChatMode, ChatResponse
from app.rag.embeddings import get_embedding_provider
from app.rag.gemini import GeminiClient, GeminiError
from app.rag.ingest import is_allowed_host, load_json
from app.rag.index import IndexStore
from app.rag.query import QueryAnalysis, QueryType, analyze_question
from app.rag.retrieval import RetrievalResult, retrieve_evidence


ROOT = Path(__file__).resolve().parents[2]
VERIFICATION_FALLBACK = (
    "I could not verify that detail in the official HDFC, AMFI, or SEBI "
    "sources available to this system."
)
_CITATION_PATTERN = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_URL_PATTERN = re.compile(r"https?://[^\s)]+", re.IGNORECASE)
_NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z])(?:₹\s*)?\d[\d,]*(?:\.\d+)?\s*%?"
)
_UNSUPPORTED_LANGUAGE = re.compile(
    r"\b(?:compare|comparison|compared|versus|vs\.?|better|worse|"
    r"higher than|lower than|outperform|recommend(?:ation)?|you should|"
    r"guaranteed?|projected?|predicted?)\b",
    re.IGNORECASE,
)
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "has", "have", "in", "is", "it", "of", "on", "or", "the", "this",
    "to", "was", "were", "with",
}
_WORD_PATTERN = re.compile(r"[a-z0-9]+")
logger = logging.getLogger(__name__)


class ResponseValidationError(ValueError):
    pass


def validate_answer(
    answer: str,
    *,
    citation_urls: list[str],
    allowlist: dict[str, Any],
    footer_date: str,
    evidence_text: str = "",
    require_grounding: bool = False,
) -> str:
    footer = f"Last updated from sources: {footer_date}"
    if answer.count(footer) != 1 or not answer.endswith(footer):
        raise ResponseValidationError("missing or incorrect update footer")

    citations = list(_CITATION_PATTERN.finditer(answer))
    if len(citations) != 1:
        raise ResponseValidationError("answer must contain exactly one citation")
    citation_url = citations[0].group(2)
    if not citation_url.startswith("https://"):
        raise ResponseValidationError("citation must use HTTPS")
    if citation_url.rstrip("/") not in {
        url.rstrip("/") for url in citation_urls
    }:
        raise ResponseValidationError("citation is not one of the approved sources")
    parsed = urlparse(citation_url)
    host = parsed.hostname
    if (
        not host
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or not is_allowed_host(host, allowlist)
    ):
        raise ResponseValidationError("citation host is not allowlisted")
    if host.lower().endswith("groww.in"):
        configured = {
            url.rstrip("/")
            for url in allowlist.get("groww_scheme_urls", [])
        }
        if parsed.geturl().rstrip("/") not in configured:
            raise ResponseValidationError("Groww citation URL is not configured")
    if len(_URL_PATTERN.findall(answer)) != 1:
        raise ResponseValidationError("answer contains an unformatted or extra URL")

    answer_body = answer[:answer.rfind(footer)].strip()
    sentence_count = len([
        sentence
        for sentence in re.split(r"(?<=[.!?])\s+", answer_body)
        if sentence.strip()
    ])
    if sentence_count > 3:
        raise ResponseValidationError("answer exceeds three sentences")
    if _UNSUPPORTED_LANGUAGE.search(answer_body):
        raise ResponseValidationError("answer contains disallowed advice or claims")

    if require_grounding:
        answer_without_citation = _CITATION_PATTERN.sub("", answer_body)
        normalized_evidence = evidence_text.casefold().replace(",", "")
        for number in _NUMBER_PATTERN.findall(answer_without_citation):
            normalized_number = (
                number.casefold()
                .replace("₹", "")
                .replace(",", "")
                .replace(" ", "")
                .replace("%", "")
            )
            if normalized_number and normalized_number not in normalized_evidence.replace(
                "₹", ""
            ).replace("%", "").replace(" ", ""):
                raise ResponseValidationError("answer contains an unsupported number")

        for sentence in re.split(r"(?<=[.!?])\s+", answer_without_citation):
            terms = {
                token for token in _WORD_PATTERN.findall(sentence.casefold())
                if token not in _STOP_WORDS
            }
            if not terms:
                continue
            evidence_terms = set(_WORD_PATTERN.findall(evidence_text.casefold()))
            overlap = len(terms & evidence_terms) / len(terms)
            if overlap < 0.5:
                raise ResponseValidationError(
                    "answer sentence is not sufficiently grounded in retrieved text"
                )
    return citation_url


def _scheme_for(
    analysis: QueryAnalysis,
    schemes: dict[str, Any],
) -> dict[str, Any] | None:
    return next(
        (
            scheme for scheme in schemes.get("schemes", [])
            if scheme["scheme_id"] == analysis.scheme_id
        ),
        None,
    )


def _date_for(retrieval: RetrievalResult | None) -> date:
    if retrieval is not None and retrieval.last_updated is not None:
        return retrieval.last_updated
    return date.today()


def _make_response(
    *,
    thread_id: UUID,
    body: str,
    mode: ChatMode,
    source_url: str,
    footer_date: date,
    allowlist: dict[str, Any],
    evidence_text: str = "",
    require_grounding: bool = False,
) -> ChatResponse:
    footer = f"Last updated from sources: {footer_date.isoformat()}"
    rendered = f"{body}\n\n{footer}"
    validated_url = validate_answer(
        rendered,
        citation_urls=[source_url],
        allowlist=allowlist,
        footer_date=footer_date.isoformat(),
        evidence_text=evidence_text,
        require_grounding=require_grounding,
    )
    return ChatResponse(
        thread_id=thread_id,
        answer=rendered,
        mode=mode,
        source_url=validated_url,
        last_updated=footer_date,
    )


def _linked(text: str, label: str, source_url: str) -> str:
    return f"{text} [{label}]({source_url})."


def _format_generated_response(
    generated_body: str,
    source_url: str,
    footer_date: date,
) -> str:
    answer_body = _CITATION_PATTERN.sub("", generated_body).strip()
    if not answer_body:
        raise ResponseValidationError("generated answer body is empty")

    punctuation = answer_body[-1] if answer_body[-1] in ".!?" else ""
    if punctuation:
        answer_body = answer_body[:-1].rstrip()
    answer_body = (
        f"{answer_body} [Retrieved source]({source_url}){punctuation}"
    )
    return (
        f"{answer_body}\n\n"
        f"Last updated from sources: {footer_date.isoformat()}"
    )


def _safe_response(
    *,
    thread_id: UUID,
    mode: ChatMode,
    text: str,
    source_url: str,
    label: str,
    allowlist: dict[str, Any],
    footer_date: date | None = None,
) -> ChatResponse:
    return _make_response(
        thread_id=thread_id,
        body=_linked(text, label, source_url),
        mode=mode,
        source_url=source_url,
        footer_date=footer_date or date.today(),
        allowlist=allowlist,
    )


def _linkless_refusal(thread_id: UUID, text: str) -> ChatResponse:
    updated = date.today()
    return ChatResponse(
        thread_id=thread_id,
        answer=f"{text}\n\nLast updated from sources: {updated.isoformat()}",
        mode=ChatMode.REFUSAL,
        source_url=None,
        last_updated=updated,
    )


def _clarification_response(
    thread_id: UUID,
    source_url: str,
    allowlist: dict[str, Any],
    prompt: str = "Which supported HDFC scheme or mutual-fund fact do you mean?",
) -> ChatResponse:
    return _safe_response(
        thread_id=thread_id,
        mode=ChatMode.CLARIFICATION,
        text=prompt,
        source_url=source_url,
        label="official HDFC scheme information",
        allowlist=allowlist,
    )


def _fallback_response(
    thread_id: UUID,
    source_url: str,
    allowlist: dict[str, Any],
    *,
    footer_date: date | None = None,
    reason: str,
) -> ChatResponse:
    logger.warning(json.dumps({
        "event": "chat_safe_fallback",
        "reason": reason,
    }))
    return _safe_response(
        thread_id=thread_id,
        mode=ChatMode.FALLBACK,
        text=VERIFICATION_FALLBACK,
        source_url=source_url,
        label="official source",
        allowlist=allowlist,
        footer_date=footer_date,
    )


def _static_route(
    analysis: QueryAnalysis,
    scheme: dict[str, Any] | None,
    *,
    thread_id: UUID,
    allowlist: dict[str, Any],
) -> ChatResponse | None:
    amfi_url = "https://www.amfiindia.com/"
    scheme_url = (scheme or {}).get(
        "factsheet_url",
        "https://www.hdfcfund.com/mutual-funds/factsheets",
    )
    if analysis.query_type == QueryType.OUT_OF_SCOPE:
        return _linkless_refusal(
            thread_id,
            "I can only help with factual information about the supported HDFC mutual-fund schemes.",
        )
    if analysis.query_type == QueryType.SENSITIVE:
        return _safe_response(
            thread_id=thread_id,
            mode=ChatMode.REFUSAL,
            text="Please do not share personal or account details here; I can help with general investor information.",
            source_url=amfi_url,
            label="AMFI investor information",
            allowlist=allowlist,
        )
    if analysis.query_type in {
        QueryType.ADVISORY,
        QueryType.COMPARISON,
    }:
        return _safe_response(
            thread_id=thread_id,
            mode=ChatMode.REFUSAL,
            text="I can provide factual mutual-fund information, not personalized investment guidance.",
            source_url=amfi_url,
            label="AMFI investor information",
            allowlist=allowlist,
        )
    if analysis.too_short or analysis.ambiguous_scheme:
        return _clarification_response(thread_id, scheme_url, allowlist)
    if analysis.query_type == QueryType.PERFORMANCE:
        if scheme is None:
            return _clarification_response(
                thread_id,
                "https://www.hdfcfund.com/mutual-funds/factsheets",
                allowlist,
                "Which HDFC scheme's official factsheet do you need?",
            )
        return _safe_response(
            thread_id=thread_id,
            mode=ChatMode.PERFORMANCE,
            text=f"For {scheme['canonical_name']} scheme information, consult the official HDFC factsheet",
            source_url=scheme_url,
            label="official HDFC factsheet",
            allowlist=allowlist,
        )
    if analysis.scheme_specific and scheme is None:
        return _clarification_response(thread_id, scheme_url, allowlist)
    return None


def answer_question(
    question: str,
    thread_id: UUID,
    *,
    settings: Settings | None = None,
) -> ChatResponse:
    settings = settings or get_settings()
    schemes = load_json(ROOT / "data/schemes.json")
    allowlist = load_json(ROOT / "data/source_allowlist.json")
    analysis = analyze_question(question, schemes)
    scheme = _scheme_for(analysis, schemes)
    static_response = _static_route(
        analysis,
        scheme,
        thread_id=thread_id,
        allowlist=allowlist,
    )
    if static_response is not None:
        return static_response

    scheme_source = (
        scheme["factsheet_url"]
        if scheme
        else "https://www.amfiindia.com/"
    )
    index_store = IndexStore(settings.active_index_path, allowlist)
    try:
        if index_store.health().status != "ready":
            return _fallback_response(
                thread_id,
                scheme_source,
                allowlist,
                reason="active_index_unavailable",
            )
        retrieval = retrieve_evidence(
            analysis.normalized_question,
            scheme_id=analysis.scheme_id,
            index_store=index_store,
            embedding_provider=get_embedding_provider(),
            allowlist=allowlist,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error(json.dumps({
            "event": "chat_retrieval_failed",
            "error_type": type(exc).__name__,
        }))
        return _fallback_response(
            thread_id,
            scheme_source,
            allowlist,
            reason="retrieval_failed",
        )

    if not retrieval.chunks:
        return _fallback_response(
            thread_id,
            scheme_source,
            allowlist,
            footer_date=_date_for(retrieval),
            reason="weak_or_empty_evidence",
        )

    footer_date = _date_for(retrieval)
    try:
        generated_body = GeminiClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            base_url=settings.gemini_base_url,
        ).generate(
            analysis.normalized_question,
            retrieval.chunks,
        )
        citation_url = retrieval.chunks[0]["metadata"]["source_url"]
        generated = _format_generated_response(
            generated_body,
            citation_url,
            footer_date,
        )
        evidence_text = "\n".join(
            " ".join(
                str(value)
                for value in (
                    chunk["metadata"].get("canonical_scheme_name"),
                    chunk["metadata"].get("document_title"),
                    chunk["metadata"].get("section_heading_path"),
                    chunk["text"],
                )
                if value
            )
            for chunk in retrieval.chunks
        )
        citation_url = validate_answer(
            generated,
            citation_urls=[citation_url],
            allowlist=allowlist,
            footer_date=footer_date.isoformat(),
            evidence_text=evidence_text,
            require_grounding=True,
        )
        return ChatResponse(
            thread_id=thread_id,
            answer=generated,
            mode=ChatMode.ANSWER,
            source_url=citation_url,
            last_updated=footer_date,
        )
    except (GeminiError, ResponseValidationError, ValueError) as exc:
        event = {
            "event": "chat_generation_fallback",
            "reason": type(exc).__name__,
        }
        if isinstance(exc, ResponseValidationError):
            event["validation_rule"] = str(exc)
        logger.warning(json.dumps(event))
        return _fallback_response(
            thread_id,
            scheme_source,
            allowlist,
            footer_date=footer_date,
            reason="generation_or_validation_failed",
        )
