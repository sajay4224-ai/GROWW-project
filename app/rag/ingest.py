from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader


BOOTSTRAP_SCHEMES = "data/schemes.json"
ALLOWLIST = "data/source_allowlist.json"
DATE_PATTERN = re.compile(
    r"(?:effective|published|dated?|as on|as of)\s*:?\s*"
    r"(\d{1,2}[/-]\w{2,9}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})",
    re.IGNORECASE,
)
REPLACEMENT_CHARACTER = "\ufffd"


class SourceValidationError(ValueError):
    pass


@dataclass
class TextBlock:
    kind: str
    text: str
    page_number: int | None = None
    heading_path: str | None = None
    uncertain: bool = False


@dataclass
class TableReport:
    caption: str
    headers: list[str]
    row_count: int
    units: list[str]
    footnotes: list[str]
    uncertain_cells: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class ExtractionResult:
    canonical_source_url: str
    final_url: str
    final_host: str
    http_status: int
    content_type: str
    document_checksum: str
    title: str
    document_type: str
    scheme_id: str | None
    shared_scope: str | None
    publication_date: str | None
    extraction_date: str
    pdf_page_count: int | None
    extracted_page_count: int
    empty_page_count: int
    total_text_length: int
    blocks: list[TextBlock]
    tables: list[TableReport]
    headings: list[str]
    paragraph_count: int
    list_count: int
    table_count: int
    warnings: list[str]
    expected_scheme_id: str | None = None
    scheme_facts: dict[str, dict[str, str | None]] = field(default_factory=dict)


@dataclass
class InspectionReport:
    canonical_source_url: str
    final_url: str
    final_host: str
    allowlist_result: bool
    document_checksum: str
    title: str
    document_type: str
    scheme_id: str | None
    shared_scope: str | None
    http_status: int
    content_type: str
    pdf_page_count: int | None
    extracted_page_count: int
    empty_page_count: int
    total_text_length: int
    extracted_block_count: int
    headings: list[str]
    paragraph_count: int
    list_count: int
    table_count: int
    publication_date: str | None
    extraction_date: str
    page_section_provenance: list[int]
    duplicate_boilerplate_indicators: list[str]
    replacement_character_count: int
    suspicious_repeated_text: list[str]
    ocr_noise_indicators: list[str]
    unusually_sparse_pages: list[int]
    tables: list[TableReport]
    extraction_warnings: list[str]
    review_status: str
    review_reasons: list[str]
    scheme_fact_coverage: dict[str, bool] = field(default_factory=dict)


def load_json(path: str | Path) -> dict:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def is_allowed_host(host: str, allowlist: dict) -> bool:
    host = host.lower().rstrip(".")
    return host in allowlist["allowed_roots"] or any(
        host == root or host.endswith("." + root)
        for root in allowlist["allowed_roots"]
    )


def validate_https_url(url: str, allowlist: dict) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise SourceValidationError("Only HTTPS sources are allowed")
    if not parsed.hostname:
        raise SourceValidationError("URL has no hostname")
    host = parsed.hostname.lower().rstrip(".")
    if not is_allowed_host(host, allowlist):
        raise SourceValidationError(f"Host is not allowlisted: {host}")
    if host == "groww.in" or host.endswith(".groww.in"):
        allowed_groww_urls = {
            allowed_url.rstrip("/")
            for allowed_url in allowlist.get("groww_scheme_urls", [])
        }
        if parsed.geturl().rstrip("/") not in allowed_groww_urls:
            raise SourceValidationError("Groww URL is not one of the configured scheme pages")
    try:
        answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SourceValidationError(f"Could not resolve source host: {host}") from exc

    for answer in answers:
        address = answer[4][0]
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise SourceValidationError(f"Private or non-public address: {address}")
    return parsed.geturl(), host


def resolve_redirects(
    url: str,
    allowlist: dict,
    client: httpx.Client,
    timeout_seconds: float = 20.0,
    max_redirects: int = 5,
) -> tuple[httpx.Response, str, str]:
    current, _ = validate_https_url(url, allowlist)

    for _ in range(max_redirects + 1):
        response = client.get(
            current,
            follow_redirects=False,
            timeout=timeout_seconds,
            headers={"User-Agent": "GROWW-facts-only-corpus/1.0"},
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            if response.status_code < 200 or response.status_code >= 300:
                raise SourceValidationError(
                    f"HTTP request failed with status {response.status_code}"
                )
            final_url, final_host = validate_https_url(str(response.url), allowlist)
            return response, final_url, final_host

        location = response.headers.get("location")
        if not location:
            raise SourceValidationError("Redirect response has no Location header")
        current = urljoin(current, location)
        current, _ = validate_https_url(current, allowlist)

    raise SourceValidationError("Too many redirects")


def detect_scheme(text: str, scheme_manifest: dict) -> tuple[str | None, str | None]:
    normalized = re.sub(r"[^a-z0-9]+", " ", text.lower())
    matched_schemes: set[str] = set()
    for scheme in scheme_manifest["schemes"]:
        candidates = [scheme["canonical_name"]] + scheme["search_aliases"]
        for candidate in candidates:
            candidate_normalized = re.sub(r"[^a-z0-9]+", " ", candidate.lower())
            if candidate_normalized and f" {candidate_normalized} " in f" {normalized} ":
                matched_schemes.add(scheme["scheme_id"])
                break
    if len(matched_schemes) == 1:
        return next(iter(matched_schemes)), None
    if matched_schemes:
        return None, "shared scheme scope"
    return None, "shared educational scope"


def normalize_whitespace(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


def extract_html(content: bytes, canonical_url: str) -> tuple[str, list[TextBlock], list[TableReport], list[str], str | None]:
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    title = normalize_whitespace(soup.title.get_text(" ", strip=True)) if soup.title else ""
    blocks: list[TextBlock] = []
    headings: list[str] = []
    heading_path: list[str] = []
    tables: list[TableReport] = []
    warnings: list[str] = []

    for element in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "table"]):
        if element.name.startswith("h"):
            heading = normalize_whitespace(element.get_text(" ", strip=True))
            if heading:
                level = int(element.name[1])
                heading_path = heading_path[: level - 1] + [heading]
                headings.append(heading)
                blocks.append(TextBlock("heading", heading, heading_path=" > ".join(heading_path)))
        elif element.name == "p":
            text = normalize_whitespace(element.get_text(" ", strip=True))
            if text:
                blocks.append(TextBlock("paragraph", text, heading_path=" > ".join(heading_path)))
        elif element.name == "li":
            text = normalize_whitespace(element.get_text(" ", strip=True))
            if text:
                blocks.append(TextBlock("list", text, heading_path=" > ".join(heading_path)))
        elif element.name == "table":
            parsed, table_warnings = extract_html_table(element)
            tables.append(parsed)
            warnings.extend(table_warnings)
            block_text = format_table_for_inspection(parsed)
            blocks.append(TextBlock("table", block_text, heading_path=" > ".join(heading_path),
                                   uncertain=bool(parsed.uncertain_cells)))

    if not title:
        title = headings[0] if headings else urlparse(canonical_url).path.rsplit("/", 1)[-1] or "Untitled document"
    return title, blocks, tables, warnings, headings[0] if headings else None


SCHEME_FACT_FIELDS = (
    "expense_ratio",
    "exit_load",
    "minimum_sip",
    "lock_in_period",
    "riskometer",
    "benchmark_index",
)


def extract_groww_scheme_facts(
    content: bytes,
    scheme_manifest: dict,
) -> tuple[str, dict[str, dict[str, str | None]]]:
    soup = BeautifulSoup(content, "html.parser")
    next_data = soup.find("script", id="__NEXT_DATA__")
    if next_data is None:
        raise SourceValidationError("Groww page is missing __NEXT_DATA__")
    try:
        page_data = json.loads(next_data.string or next_data.get_text())
    except json.JSONDecodeError as exc:
        raise SourceValidationError("Groww __NEXT_DATA__ is not valid JSON") from exc

    try:
        data = page_data["props"]["pageProps"]["mfServerSideData"]
        scheme_name = data["scheme_name"]
        expense_history = data["historic_fund_expense"]
        lock_in = data["lock_in"]
    except (KeyError, TypeError) as exc:
        raise SourceValidationError("Groww page is missing structured scheme fields") from exc

    if not isinstance(scheme_name, str) or not isinstance(expense_history, list):
        raise SourceValidationError("Groww scheme identity or expense history is invalid")

    dated_expenses = [
        item for item in expense_history
        if isinstance(item, dict)
        and isinstance(item.get("as_on_date"), str)
        and item.get("expense_ratio") is not None
    ]
    if not dated_expenses:
        raise SourceValidationError("Groww page has no dated expense-ratio record")
    latest_expense = max(dated_expenses, key=lambda item: item["as_on_date"])
    expense_as_of = latest_expense["as_on_date"][:10]
    expense_value = str(latest_expense["expense_ratio"])
    if expense_value.endswith(".0"):
        expense_value = expense_value[:-2]

    minimum_sip = data.get("min_sip_investment")
    exit_load = data.get("exit_load")
    benchmark = data.get("benchmark_name") or data.get("benchmark")
    lock_values = (
        lock_in.get("years"),
        lock_in.get("months"),
        lock_in.get("days"),
    ) if isinstance(lock_in, dict) else (None, None, None)
    if any(value is not None for value in lock_values):
        lock_in_value = ", ".join(
            f"{unit}: {value}"
            for unit, value in zip(("years", "months", "days"), lock_values)
            if value is not None
        )
        lock_in_evidence = lock_in_value
    else:
        lock_in_value = "No lock-in duration reported"
        lock_in_evidence = "years=null; months=null; days=null"

    visible_text = soup.get_text(" ", strip=True)
    risk_match = re.search(
        r"\b(Very High|High|Moderately High|Moderate|Moderately Low|Low)\s+Risk\b",
        visible_text,
        re.IGNORECASE,
    )
    riskometer = risk_match.group(1).title() if risk_match else None

    if (
        not isinstance(minimum_sip, (int, float))
        or not isinstance(exit_load, str)
        or not exit_load.strip()
    ):
        raise SourceValidationError("Groww page is missing minimum SIP or exit-load data")
    if not isinstance(benchmark, str) or not benchmark.strip():
        raise SourceValidationError("Groww page is missing benchmark data")
    if riskometer is None:
        raise SourceValidationError("Groww page is missing its visible riskometer label")
    if not isinstance(lock_in, dict):
        raise SourceValidationError("Groww page lock-in field is invalid")

    facts: dict[str, dict[str, str | None]] = {
        "expense_ratio": {
            "value": f"{expense_value}%",
            "source_field": "mfServerSideData.historic_fund_expense",
            "evidence": f"expense_ratio={expense_value}; as_on_date={expense_as_of}",
            "as_of_date": expense_as_of,
        },
        "exit_load": {
            "value": exit_load.strip(),
            "source_field": "mfServerSideData.exit_load",
            "evidence": exit_load.strip(),
            "as_of_date": None,
        },
        "minimum_sip": {
            "value": f"₹{minimum_sip}",
            "source_field": "mfServerSideData.min_sip_investment",
            "evidence": f"min_sip_investment={minimum_sip}",
            "as_of_date": None,
        },
        "lock_in_period": {
            "value": lock_in_value,
            "source_field": "mfServerSideData.lock_in",
            "evidence": lock_in_evidence,
            "as_of_date": None,
        },
        "riskometer": {
            "value": riskometer,
            "source_field": "visible riskometer badge",
            "evidence": risk_match.group(0) if risk_match else None,
            "as_of_date": None,
        },
        "benchmark_index": {
            "value": benchmark.strip(),
            "source_field": (
                "mfServerSideData.benchmark_name"
                if data.get("benchmark_name")
                else "mfServerSideData.benchmark"
            ),
            "evidence": benchmark.strip(),
            "as_of_date": None,
        },
    }

    detected_scheme_id, _ = detect_scheme(scheme_name, scheme_manifest)
    if detected_scheme_id is None:
        raise SourceValidationError("Groww structured scheme name does not match the manifest")
    return detected_scheme_id, facts


def extract_html_table(table) -> tuple[TableReport, list[str]]:
    rows = table.find_all("tr")
    if not rows:
        return TableReport("Uncaptioned table", [], 0, [], [], ["No table rows"]), ["No table rows"]

    header_row = rows[0]
    headers = [
        normalize_whitespace(cell.get_text(" ", strip=True))
        for cell in header_row.find_all(["th", "td"])
    ]
    if not headers:
        return TableReport("Uncaptioned table", [], 0, [], [], ["Missing table headers"]), ["Missing table headers"]

    data_rows: list[list[str]] = []
    uncertain: list[str] = []
    for row_index, row in enumerate(rows[1:], start=2):
        cells = [
            normalize_whitespace(cell.get_text(" ", strip=True))
            for cell in row.find_all(["td", "th"])
        ]
        if len(cells) != len(headers):
            uncertain.append(f"row {row_index}: expected {len(headers)} cells, found {len(cells)}")
            continue
        data_rows.append(cells)

    caption_element = table.find("caption")
    caption = normalize_whitespace(caption_element.get_text(" ", strip=True)) if caption_element else "Uncaptioned table"
    footnotes = [
        normalize_whitespace(cell.get_text(" ", strip=True))
        for cell in table.find_all("tfoot")
    ]
    units = sorted({
        unit
        for header in headers
        for unit in re.findall(r"\b(?:percent|percentage|%|bps|days?|years?|crores?|lakhs?|rupees?|₹)\b", header.lower())
    })
    warnings = ["Table header and row association requires review"] if uncertain else []
    return TableReport(
        caption,
        headers,
        len(data_rows),
        units,
        footnotes,
        uncertain,
        data_rows,
    ), warnings


def format_table_for_inspection(table: TableReport) -> str:
    lines = [table.caption, " | ".join(table.headers)]
    lines.extend(" | ".join(row) for row in table.rows)
    lines.extend(f"Footnote: {footnote}" for footnote in table.footnotes)
    return "\n".join(lines)


def extract_pdf(content: bytes, canonical_url: str) -> tuple[str, list[TextBlock], list[TableReport], list[str], str | None, int, int]:
    from io import BytesIO

    reader = PdfReader(BytesIO(content), strict=False)
    blocks: list[TextBlock] = []
    tables: list[TableReport] = []
    warnings: list[str] = []
    empty_pages = 0
    headings: list[str] = []

    for page_number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            text = ""
            warnings.append(f"PDF page {page_number} extraction failed: {type(exc).__name__}")
        normalized = normalize_whitespace(text)
        if not normalized:
            empty_pages += 1
            continue

        for line in normalized.splitlines():
            line = line.strip()
            if not line:
                continue
            if re.match(r"^(?:[A-Z][A-Z0-Z /&-]{4,}|(?:[0-9]+(?:\.[0-9]+)?\s+[A-Z][\w ]{2,}))$", line):
                headings.append(line)
                blocks.append(TextBlock("heading", line, page_number, line))
            else:
                blocks.append(TextBlock("paragraph", line, page_number))

    title = headings[0] if headings else urlparse(canonical_url).path.rsplit("/", 1)[-1] or "Untitled PDF"
    return title, blocks, tables, warnings, title, len(reader.pages), empty_pages


def inspect_extraction(
    extraction: ExtractionResult,
    allowlist: dict,
    scheme_manifest: dict,
) -> InspectionReport:
    full_text = "\n".join(block.text for block in extraction.blocks)
    replacement_count = full_text.count(REPLACEMENT_CHARACTER)
    repeated: list[str] = []
    lines = [normalize_whitespace(line) for line in full_text.splitlines() if line.strip()]
    for line in set(lines):
        if len(line) >= 20 and lines.count(line) >= 3:
            repeated.append(line[:160])

    sparse_pages = []
    if extraction.pdf_page_count is not None:
        sparse_pages = [
            page
            for page in range(1, extraction.pdf_page_count + 1)
            if not any(block.page_number == page for block in extraction.blocks)
        ]
    ocr_noise = []
    if re.search(r"(?:\b(?:[A-Za-z]{1,3}\d){3,}\b|[�])", full_text):
        ocr_noise.append("OCR-like mixed text or encoding noise")

    review_reasons: list[str] = []
    if extraction.http_status < 200 or extraction.http_status >= 300:
        review_reasons.append("HTTP status was not successful")
    if not extraction.document_checksum or len(extraction.document_checksum) != 64:
        review_reasons.append("Invalid document checksum")
    if extraction.total_text_length < 100:
        review_reasons.append("Unexpectedly short extracted text")
    if replacement_count:
        review_reasons.append("Replacement-character encoding issues detected")
    if extraction.empty_page_count:
        review_reasons.append("Empty PDF pages detected")
    if extraction.pdf_page_count and extraction.empty_page_count / extraction.pdf_page_count > 0.2:
        review_reasons.append("Large discrepancy: more than 20 percent of PDF pages are empty")
    if repeated:
        review_reasons.append("Suspiciously repeated text detected")
    for table in extraction.tables:
        if not table.headers:
            review_reasons.append("Table has missing headers")
        if table.uncertain_cells:
            review_reasons.append("Table cell/header association is uncertain")
    if not is_allowed_host(extraction.final_host, allowlist):
        review_reasons.append("Final redirect host is not allowlisted")
    scheme_fact_coverage: dict[str, bool] = {}
    if extraction.expected_scheme_id:
        expected_scheme = next(
            (
                scheme for scheme in scheme_manifest["schemes"]
                if scheme["scheme_id"] == extraction.expected_scheme_id
            ),
            None,
        )
        if expected_scheme is None:
            review_reasons.append("Expected scheme ID is not present in the manifest")
        elif extraction.canonical_source_url != expected_scheme["groww_discovery_url"]:
            review_reasons.append("Source URL does not match its configured scheme page")
        if extraction.scheme_id != extraction.expected_scheme_id:
            review_reasons.append("Source page scheme does not match its manifest URL")
        for field_name in SCHEME_FACT_FIELDS:
            fact = extraction.scheme_facts.get(field_name, {})
            complete = bool(
                fact.get("value")
                and fact.get("source_field")
                and fact.get("evidence")
            )
            scheme_fact_coverage[field_name] = complete
            if not complete:
                review_reasons.append(f"Missing scheme-specific fact: {field_name}")

    text_lower = full_text.lower()
    if re.search(
        r"(?:sign in to continue|log in to continue|access denied|captcha required|login required)",
        text_lower,
    ):
        review_reasons.append("Possible login-gated or access-control content")

    return InspectionReport(
        canonical_source_url=extraction.canonical_source_url,
        final_url=extraction.final_url,
        final_host=extraction.final_host,
        allowlist_result=is_allowed_host(extraction.final_host, allowlist),
        document_checksum=extraction.document_checksum,
        title=extraction.title,
        document_type=extraction.document_type,
        scheme_id=extraction.scheme_id,
        shared_scope=extraction.shared_scope,
        http_status=extraction.http_status,
        content_type=extraction.content_type,
        pdf_page_count=extraction.pdf_page_count,
        extracted_page_count=extraction.extracted_page_count,
        empty_page_count=extraction.empty_page_count,
        total_text_length=extraction.total_text_length,
        extracted_block_count=len(extraction.blocks),
        headings=extraction.headings,
        paragraph_count=extraction.paragraph_count,
        list_count=extraction.list_count,
        table_count=extraction.table_count,
        publication_date=extraction.publication_date,
        extraction_date=extraction.extraction_date,
        page_section_provenance=sorted({
            block.page_number
            for block in extraction.blocks
            if block.page_number is not None
        }),
        duplicate_boilerplate_indicators=repeated,
        replacement_character_count=replacement_count,
        suspicious_repeated_text=repeated,
        ocr_noise_indicators=ocr_noise,
        unusually_sparse_pages=sparse_pages,
        tables=extraction.tables,
        extraction_warnings=extraction.warnings,
        review_status="approved" if not review_reasons else "quarantined",
        review_reasons=review_reasons,
        scheme_fact_coverage=scheme_fact_coverage,
    )


def extract_response(
    response: httpx.Response,
    canonical_url: str,
    final_url: str,
    final_host: str,
    scheme_manifest: dict,
    expected_scheme_id: str | None = None,
) -> ExtractionResult:
    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
    checksum = hashlib.sha256(response.content).hexdigest()
    extraction_date = date.today().isoformat()
    warnings: list[str] = []
    scheme_facts: dict[str, dict[str, str | None]] = {}
    tables: list[TableReport] = []
    pdf_page_count: int | None = None
    empty_page_count = 0
    extracted_page_count = 0
    headings: list[str] = []
    detected_scheme_id: str | None = None
    is_groww_page = (
        final_host.lower().rstrip(".") == "groww.in"
        or final_host.lower().endswith(".groww.in")
    )

    if content_type == "application/pdf" or final_url.lower().endswith(".pdf"):
        title, blocks, tables, warnings, pdf_title, pdf_page_count, empty_page_count = extract_pdf(
            response.content, canonical_url
        )
        headings = [block.text for block in blocks if block.kind == "heading"]
        extracted_page_count = len({
            block.page_number
            for block in blocks
            if block.page_number is not None
        })
        title = pdf_title
        document_type = "pdf"
    elif content_type in ("text/plain", "text/csv") or final_url.lower().endswith(".txt"):
        text = normalize_whitespace(response.text)
        title = urlparse(canonical_url).path.rsplit("/", 1)[-1] or "Untitled text document"
        blocks = [TextBlock("paragraph", text)] if text else []
        document_type = "text"
        extracted_page_count = 1 if text else 0
    elif content_type in ("text/html", "application/xhtml+xml") or "html" in content_type:
        title, blocks, tables, warnings, _ = extract_html(response.content, canonical_url)
        if is_groww_page:
            structured_scheme_id, scheme_facts = extract_groww_scheme_facts(
                response.content,
                scheme_manifest,
            )
            if expected_scheme_id and structured_scheme_id != expected_scheme_id:
                warnings.append("Structured scheme name does not match the source URL")
            blocks = [TextBlock("heading", title, heading_path=title)]
            blocks.append(TextBlock("heading", "Scheme facts", heading_path=title))
            tables = []
            warnings.append(
                "Only requested scheme facts were retained; unrelated Groww sections were excluded"
            )
            for field_name in SCHEME_FACT_FIELDS:
                fact = scheme_facts[field_name]
                suffix = (
                    f" (as of {fact['as_of_date']})"
                    if fact["as_of_date"]
                    else ""
                )
                blocks.append(TextBlock(
                    "scheme_fact",
                    f"{field_name.replace('_', ' ').title()}: {fact['value']}{suffix}",
                    heading_path="Scheme facts",
                ))
            detected_scheme_id = structured_scheme_id
        headings = [block.text for block in blocks if block.kind == "heading"]
        document_type = "html"
        extracted_page_count = 1
    else:
        raise SourceValidationError(f"Unsupported content type: {content_type or 'missing'}")

    full_text = "\n".join(block.text for block in blocks)
    if not full_text.strip():
        warnings.append("Extracted document is empty")

    scheme_id, shared_scope = (
        (detected_scheme_id, None)
        if is_groww_page
        else detect_scheme(full_text + " " + title, scheme_manifest)
    )
    date_match = DATE_PATTERN.search(full_text)
    publication_date = date_match.group(1) if date_match else None

    return ExtractionResult(
        canonical_source_url=canonical_url,
        final_url=final_url,
        final_host=final_host,
        http_status=response.status_code,
        content_type=content_type,
        document_checksum=checksum,
        title=title,
        document_type=document_type,
        scheme_id=scheme_id,
        shared_scope=shared_scope,
        publication_date=publication_date,
        extraction_date=extraction_date,
        pdf_page_count=pdf_page_count,
        extracted_page_count=extracted_page_count,
        empty_page_count=empty_page_count,
        total_text_length=len(full_text),
        blocks=blocks,
        tables=tables,
        headings=headings,
        paragraph_count=sum(block.kind == "paragraph" for block in blocks),
        list_count=sum(block.kind == "list" for block in blocks),
        table_count=len(tables),
        warnings=warnings,
        expected_scheme_id=expected_scheme_id,
        scheme_facts=scheme_facts,
    )
