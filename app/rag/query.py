from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class QueryType(StrEnum):
    FACTUAL = "factual"
    EDUCATIONAL = "educational"
    ADVISORY = "advisory"
    COMPARISON = "comparison"
    PERFORMANCE = "performance"
    SENSITIVE = "sensitive"
    OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True)
class QueryAnalysis:
    normalized_question: str
    query_type: QueryType
    scheme_id: str | None
    ambiguous_scheme: bool
    scheme_specific: bool
    too_short: bool


_COMPARISON_PATTERN = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|better than|worse than|"
    r"which one is better|which .+?\s+is\s+(?:better|worse)|"
    r"difference between|"
    r"(?:highest|lowest|best|most)\s+(?:historical\s+)?returns?)\b",
    re.IGNORECASE,
)
_ADVISORY_PATTERN = re.compile(
    r"\b(?:should i|recommend(?:ation)?|advise|advice|suitable for me|"
    r"what should i|which fund should|where should i invest|"
    r"portfolio allocation|how much should i invest)\b",
    re.IGNORECASE,
)
_PERFORMANCE_PATTERN = re.compile(
    r"\b(?:performance|returns?|cagr|annualized return|historical return|"
    r"past performance|price appreciation|how much did .* earn)\b",
    re.IGNORECASE,
)
_SENSITIVE_PATTERN = re.compile(
    r"\b(?:pan|aadhaar|aadhar|otp|one[- ]time password|account number|"
    r"bank account|phone number|mobile number|email address)\b",
    re.IGNORECASE,
)
_PERSONAL_DATA_PATTERN = re.compile(
    r"(?:\b[A-Z]{5}\d{4}[A-Z]\b|"
    r"(?<!\d)\d{12}(?!\d)|"
    r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)|"
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b)",
    re.IGNORECASE,
)
_EDUCATIONAL_PATTERN = re.compile(
    r"\b(?:what is (?:a|an)|define|meaning of|explain|tell me about|"
    r"how does .* work|how do .* work|basics of|learn about)\b",
    re.IGNORECASE,
)
_SCHEME_FACT_PATTERN = re.compile(
    r"\b(?:expense ratio|exit load|lock[- ]?in|minimum sip|sip amount|"
    r"minimum investment|riskometer|benchmark|nav|holdings|portfolio|"
    r"fund manager|launch date|aum|factsheet|scheme details|"
    r"this fund|that fund|this scheme|that scheme|its expense|its nav)\b",
    re.IGNORECASE,
)
_MUTUAL_FUND_TOPIC_PATTERN = re.compile(
    r"\b(?:mutual funds?|scheme|funds?|amfi|sebi|sip|nav|"
    r"expense ratio|exit load|lock[- ]?in|riskometer|benchmark|"
    r"factsheet|direct plan|growth option|idcw|investor education|"
    r"statement|cas|download)\b",
    re.IGNORECASE,
)
_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def normalize_question(question: str) -> str:
    normalized = unicodedata.normalize("NFKC", question).casefold()
    normalized = re.sub(r"[^\w]+", " ", normalized, flags=re.UNICODE)
    return " ".join(normalized.split())


def _resolve_scheme(
    normalized_question: str,
    scheme_manifest: dict[str, Any],
) -> tuple[str | None, bool]:
    padded_question = f" {normalized_question} "
    matches: set[str] = set()
    for scheme in scheme_manifest.get("schemes", []):
        names = [scheme.get("canonical_name", ""), *scheme.get("search_aliases", [])]
        for name in names:
            candidate = normalize_question(name)
            if candidate and f" {candidate} " in padded_question:
                matches.add(scheme["scheme_id"])
                break
    if len(matches) == 1:
        return next(iter(matches)), False
    if len(matches) > 1:
        return None, True
    return None, False


def analyze_question(
    question: str,
    scheme_manifest: dict[str, Any],
) -> QueryAnalysis:
    normalized = normalize_question(question)
    scheme_id, ambiguous = _resolve_scheme(normalized, scheme_manifest)
    if (
        _SENSITIVE_PATTERN.search(question)
        or _PERSONAL_DATA_PATTERN.search(question)
    ):
        query_type = QueryType.SENSITIVE
    elif (
        not _MUTUAL_FUND_TOPIC_PATTERN.search(normalized)
        and scheme_id is None
        and not ambiguous
    ):
        query_type = QueryType.OUT_OF_SCOPE
    elif _COMPARISON_PATTERN.search(normalized):
        query_type = QueryType.COMPARISON
    elif _ADVISORY_PATTERN.search(normalized):
        query_type = QueryType.ADVISORY
    elif _PERFORMANCE_PATTERN.search(normalized):
        query_type = QueryType.PERFORMANCE
    elif _EDUCATIONAL_PATTERN.search(normalized):
        query_type = QueryType.EDUCATIONAL
    else:
        query_type = QueryType.FACTUAL

    tokens = _TOKEN_PATTERN.findall(normalized)
    scheme_only_short_query = (
        scheme_id is not None
        and len(tokens) <= 4
        and not _SCHEME_FACT_PATTERN.search(normalized)
        and query_type != QueryType.EDUCATIONAL
    )
    return QueryAnalysis(
        normalized_question=normalized,
        query_type=query_type,
        scheme_id=scheme_id,
        ambiguous_scheme=ambiguous,
        scheme_specific=bool(_SCHEME_FACT_PATTERN.search(normalized)),
        too_short=len(tokens) < 2 or scheme_only_short_query,
    )


def matched_fact_terms(question: str) -> list[str]:
    normalized = normalize_question(question)
    term_patterns = (
        (r"\bexpense ratio\b", "expense ratio"),
        (r"\bexit load\b", "exit load"),
        (r"\block[- ]?in\b", "lock in"),
        (r"\bminimum sip\b|\bsip amount\b", "minimum sip"),
        (r"\briskometer\b", "riskometer"),
        (r"\bbenchmark\b", "benchmark"),
        (r"\bminimum investment\b", "minimum investment"),
        (r"\bnav\b", "nav"),
        (r"\bholdings\b|\bportfolio\b", "portfolio"),
        (r"\bfund manager\b", "fund manager"),
        (r"\baum\b", "aum"),
        (r"\bstatement\b|\bcas\b|\bdownload\b", "statement"),
    )
    return [
        term
        for pattern, term in term_patterns
        if re.search(pattern, normalized)
    ]
