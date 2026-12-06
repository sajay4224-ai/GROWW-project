import ipaddress
import json
from dataclasses import asdict
from pathlib import Path

import httpx
import pytest

from app.rag.ingest import (
    ExtractionResult,
    SourceValidationError,
    TableReport,
    TextBlock,
    detect_scheme,
    extract_response,
    inspect_extraction,
    is_allowed_host,
    load_json,
    validate_https_url,
)
from app.rag.chunk import chunk_approved_documents
from scripts.refresh_corpus import (
    build_scheme_source_checks,
    collect_urls,
    fixture_to_extraction,
)


ROOT = Path(__file__).resolve().parents[1]


def build_allowlist():
    return load_json(ROOT / "data/source_allowlist.json")


def build_schemes():
    return load_json(ROOT / "data/schemes.json")


def test_allowlist_accepts_configured_source_domains():
    allowlist = build_allowlist()

    assert is_allowed_host("www.hdfcfund.com", allowlist)
    assert is_allowed_host("amfiindia.com", allowlist)
    assert is_allowed_host("www.sebi.gov.in", allowlist)
    assert is_allowed_host("groww.in", allowlist)
    assert not is_allowed_host("hdfcfund.com.evil.example", allowlist)
    with pytest.raises(SourceValidationError):
        validate_https_url(
            "https://groww.in/mutual-funds/unconfigured-fund",
            allowlist,
        )

    with_source = "http://www.hdfcfund.com/factsheet.pdf"
    try:
        validate_https_url(with_source, allowlist)
    except SourceValidationError:
        pass
    else:
        raise AssertionError("HTTP source URL must be rejected")


def test_html_extraction_inspection_preserves_table_structure():
    html = b"""
    <html>
      <head><title>HDFC Mid-Cap Fund - Direct Growth Factsheet</title></head>
      <body>
        <h1>Scheme information</h1>
        <p>HDFC Mid-Cap Fund - Direct Growth is the named direct-growth scheme.
           This sanitized fixture records an expense ratio for inspection testing only.</p>
        <table>
          <caption>Expense ratio</caption>
          <thead>
            <tr><th>Plan</th><th>Option</th><th>Rate</th><th>Applicable period</th></tr>
          </thead>
          <tbody>
            <tr><td>Direct</td><td>Growth</td><td>1.01%</td><td>As on 31 March 2026</td></tr>
          </tbody>
          <tfoot>Numbers are subject to the source footnotes.</tfoot>
        </table>
        <p>Investors should refer to the official document for the current effective date.</p>
      </body>
    </html>
    """
    response = httpx.Response(
        200,
        content=html,
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", "https://www.hdfcfund.com/factsheet"),
    )
    extraction = extract_response(
        response,
        canonical_url="https://www.hdfcfund.com/factsheet",
        final_url="https://www.hdfcfund.com/factsheet",
        final_host="www.hdfcfund.com",
        scheme_manifest=build_schemes(),
    )
    report = inspect_extraction(extraction, build_allowlist(), build_schemes())

    assert report.allowlist_result is True
    assert report.document_checksum
    assert report.scheme_id == "hdfc-mid-cap-direct-growth"
    assert report.table_count == 1
    assert report.tables[0].headers == ["Plan", "Option", "Rate", "Applicable period"]
    assert report.tables[0].row_count == 1
    assert report.review_status == "approved"


def test_malformed_table_is_quarantined():
    html = b"""
    <html>
      <head><title>HDFC Small-Cap Fund Exit Load</title></head>
      <body>
        <h1>Exit load</h1>
        <p>HDFC Small-Cap Fund - Direct Growth has an exit-load table in this sanitized source fixture.
           The malformed row intentionally has no matching header and must be quarantined.</p>
        <table>
          <tr><th>Investor category</th><th>Charge</th><th>Applicable period</th></tr>
          <tr><td>All investors</td><td>1%</td></tr>
        </table>
        <p>This ambiguity must not enter any chunking or retrieval stage.</p>
      </body>
    </html>
    """
    response = httpx.Response(
        200,
        content=html,
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", "https://www.hdfcfund.com/exit-load"),
    )
    extraction = extract_response(
        response,
        canonical_url="https://www.hdfcfund.com/exit-load",
        final_url="https://www.hdfcfund.com/exit-load",
        final_host="www.hdfcfund.com",
        scheme_manifest=build_schemes(),
    )
    report = inspect_extraction(extraction, build_allowlist(), build_schemes())

    assert report.review_status == "quarantined"
    assert any("header" in reason.lower() for reason in report.review_reasons)
    assert report.tables[0].uncertain_cells


def test_empty_and_replacement_character_content_is_quarantined():
    html = b"""
    <html>
      <head><title>HDFC Large-Cap Fund</title></head>
      <body>
        <p>Unavailable document \xef\xbf\xbd login required for \xef\xbf\xbd</p>
      </body>
    </html>
    """
    response = httpx.Response(
        200,
        content=html,
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", "https://www.hdfcfund.com/large-cap"),
    )
    extraction = extract_response(
        response,
        canonical_url="https://www.hdfcfund.com/large-cap",
        final_url="https://www.hdfcfund.com/large-cap",
        final_host="www.hdfcfund.com",
        scheme_manifest=build_schemes(),
    )
    report = inspect_extraction(extraction, build_allowlist(), build_schemes())

    assert report.replacement_character_count >= 2
    assert report.review_status == "quarantined"
    assert any("Replacement-character" in reason for reason in report.review_reasons)


def test_extraction_report_is_deterministic_by_source_checksum():
    text = b"<html><head><title>AMFI educational page</title></head><body><h1>Mutual fund basics</h1><p>This AMFI educational fixture explains mutual fund facts without collecting personal or account information.</p></body></html>"
    response = httpx.Response(
        200,
        content=text,
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", "https://www.amfiindia.com/investor-corner"),
    )
    extraction = extract_response(
        response,
        canonical_url="https://www.amfiindia.com/investor-corner",
        final_url="https://www.amfiindia.com/investor-corner",
        final_host="www.amfiindia.com",
        scheme_manifest=build_schemes(),
    )

    first = inspect_extraction(extraction, build_allowlist(), build_schemes())
    second = inspect_extraction(extraction, build_allowlist(), build_schemes())
    assert first.document_checksum == second.document_checksum


def test_multi_scheme_source_is_not_misattributed_to_first_manifest_entry():
    scheme_id, shared_scope = detect_scheme(
        "Statutory Disclosure for HDFC Mid Cap Fund and HDFC Small Cap Fund",
        build_schemes(),
    )

    assert scheme_id is None
    assert shared_scope == "shared scheme scope"


def test_groww_next_data_extracts_all_required_scheme_facts():
    scheme = build_schemes()["schemes"][0]
    page_data = {
        "props": {
            "pageProps": {
                "mfServerSideData": {
                    "scheme_name": "HDFC Mid Cap Fund Direct Growth",
                    "historic_fund_expense": [
                        {"expense_ratio": 0.73, "as_on_date": "2026-11-30T00:00:00"}
                    ],
                    "min_sip_investment": 100,
                    "exit_load": "Exit load of 1% if redeemed within 1 year.",
                    "lock_in": {"years": None, "months": None, "days": None},
                    "benchmark_name": "NIFTY Midcap 150 Total Return Index",
                }
            }
        }
    }
    html = (
        "<html><head><title>HDFC Mid Cap Fund Direct Growth</title></head>"
        "<body><h1>HDFC Mid Cap Fund Direct Growth</h1>"
        "<span>Very High Risk</span>"
        "<table><tr><th>One</th><th>Two</th></tr><tr><td>uncertain</td></tr></table>"
        '<script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(page_data)}</script></body></html>"
    ).encode()
    url = scheme["groww_discovery_url"]
    response = httpx.Response(
        200,
        content=html,
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", url),
    )

    extraction = extract_response(
        response,
        canonical_url=url,
        final_url=url,
        final_host="groww.in",
        scheme_manifest=build_schemes(),
        expected_scheme_id=scheme["scheme_id"],
    )
    report = inspect_extraction(extraction, build_allowlist(), build_schemes())

    assert extraction.scheme_facts["expense_ratio"]["value"] == "0.73%"
    assert extraction.scheme_facts["expense_ratio"]["as_of_date"] == "2026-11-30"
    assert extraction.scheme_facts["riskometer"]["value"] == "Very High"
    assert extraction.tables == []
    assert extraction.scheme_facts["lock_in_period"]["value"] == "No lock-in duration reported"
    assert report.scheme_fact_coverage == {
        "expense_ratio": True,
        "exit_load": True,
        "minimum_sip": True,
        "lock_in_period": True,
        "riskometer": True,
        "benchmark_index": True,
    }
    assert report.review_status == "approved"

    extraction.canonical_source_url = build_schemes()["schemes"][1]["groww_discovery_url"]
    mismatched_report = inspect_extraction(
        extraction,
        build_allowlist(),
        build_schemes(),
    )
    assert mismatched_report.review_status == "quarantined"
    assert "Source URL does not match its configured scheme page" in mismatched_report.review_reasons


def test_refresh_urls_use_groww_pages_and_amfi_sebi_supporting_sources():
    urls = collect_urls(build_schemes(), build_allowlist())

    assert len(urls) == 7
    assert sum(scheme_hint is not None for _, scheme_hint in urls) == 5
    assert all("hdfcfund.com" not in url for url, _ in urls)
    assert any("amfiindia.com" in url for url, _ in urls)
    assert any("sebi.gov.in" in url for url, _ in urls)


def test_curated_fixture_passes_step_7_1_for_all_five_schemes():
    schemes = build_schemes()
    allowlist = build_allowlist()
    fixture = load_json(ROOT / "data/fixtures/hdfc_scheme_facts.json")
    schemes_by_id = {scheme["scheme_id"]: scheme for scheme in schemes["schemes"]}
    reports = []
    documents = []

    for scheme_facts in fixture["schemes"]:
        extraction = fixture_to_extraction(
            scheme_facts,
            schemes_by_id[scheme_facts["scheme_id"]],
        )
        report = asdict(inspect_extraction(extraction, allowlist, schemes))
        reports.append(report)
        documents.append({
            "inspection": report,
            "extraction": asdict(extraction),
        })

    checks = build_scheme_source_checks(schemes, allowlist, reports, documents)

    assert len(checks) == 5
    assert all(check["review_status"] == "approved" for check in checks)
    assert all(all(check["fact_coverage"].values()) for check in checks)


def _approved_extraction(blocks, tables=None):
    extraction = ExtractionResult(
        canonical_source_url="https://www.amfiindia.com/education",
        final_url="https://www.amfiindia.com/education",
        final_host="www.amfiindia.com",
        http_status=200,
        content_type="text/html",
        document_checksum="a" * 64,
        title="Investor education",
        document_type="html",
        scheme_id=None,
        shared_scope="shared educational scope",
        publication_date=None,
        extraction_date="2026-12-06",
        pdf_page_count=None,
        extracted_page_count=1,
        empty_page_count=0,
        total_text_length=sum(len(block.text) for block in blocks),
        blocks=blocks,
        tables=tables or [],
        headings=[],
        paragraph_count=sum(block.kind == "paragraph" for block in blocks),
        list_count=sum(block.kind == "list" for block in blocks),
        table_count=len(tables or []),
        warnings=[],
    )
    return {
        "inspection": {"review_status": "approved"},
        "extraction": asdict(extraction),
    }


def test_chunker_applies_prose_overlap_without_crossing_sections():
    sentence = (
        "Mutual fund investors should review the scheme information carefully "
        "before making an investment decision. "
    )
    long_text = sentence * 18
    document = _approved_extraction([
        TextBlock("paragraph", long_text, page_number=1, heading_path="Investor guide"),
        TextBlock(
            "paragraph",
            "A different section explains an unrelated definition.",
            page_number=1,
            heading_path="Definitions",
        ),
    ])

    result = chunk_approved_documents(
        [document],
        {"schemes": []},
        token_counter=lambda value: len(value.split()),
        max_tokens=300,
        target_min_chars=400,
        target_max_chars=500,
        overlap_chars=50,
    )

    prose_chunks = [
        chunk for chunk in result.chunks
        if chunk.metadata.section_heading_path == "Investor guide"
    ]
    assert len(prose_chunks) >= 3
    assert all(len(chunk.text) <= 500 for chunk in prose_chunks)
    assert all(len(chunk.text) >= 400 for chunk in prose_chunks[:-1])
    assert all(
        len(chunk.embedding_text.split()) <= 300
        for chunk in result.chunks
    )
    overlap = " ".join(prose_chunks[0].text.split()[-5:])
    assert overlap in prose_chunks[1].text[:50]
    definitions = next(
        chunk for chunk in result.chunks
        if chunk.metadata.section_heading_path == "Definitions"
    )
    assert definitions.text == "A different section explains an unrelated definition."
    assert all(chunk.metadata.shared_scope == "shared educational scope" for chunk in result.chunks)


def test_chunker_repeats_table_headers_and_footnotes_with_rows():
    table = TableReport(
        caption="Exit load",
        headers=["Investor category", "Charge", "Applicable period"],
        row_count=2,
        units=["%"],
        footnotes=["Applicable to redemptions made before the stated period."],
        rows=[
            ["All investors", "1%", "Within one year"],
            ["Eligible units", "Nil", "After one year"],
        ],
    )
    next_page_table = TableReport(
        caption="Exit load",
        headers=["Investor category", "Charge", "Applicable period"],
        row_count=1,
        units=["%"],
        footnotes=["Applicable to redemptions made before the stated period."],
        rows=[["Specified units", "0.5%", "Within six months"]],
    )
    document = _approved_extraction([
        TextBlock("table", "Exit load table", page_number=2, heading_path="Charges"),
        TextBlock("table", "Exit load table", page_number=3, heading_path="Charges"),
    ], [table, next_page_table])

    result = chunk_approved_documents(
        [document],
        {"schemes": []},
        token_counter=lambda value: len(value.split()),
        max_tokens=300,
    )

    assert len(result.chunks) == 2
    page_two = next(chunk for chunk in result.chunks if chunk.metadata.page_number == 2)
    page_three = next(chunk for chunk in result.chunks if chunk.metadata.page_number == 3)
    for chunk in result.chunks:
        assert "Investor category | Charge | Applicable period" in chunk.text
        assert "Applicable to redemptions made before the stated period." in chunk.text
    assert "Investor category=All investors | Charge=1% | Applicable period=Within one year" in page_two.text
    assert "Investor category=Eligible units | Charge=Nil | Applicable period=After one year" in page_two.text
    assert "Investor category=Specified units | Charge=0.5% | Applicable period=Within six months" in page_three.text


def test_chunk_ids_and_index_version_are_stable():
    document = _approved_extraction([
        TextBlock(
            "paragraph",
            "Mutual funds pool investor contributions to pursue a stated objective.",
            page_number=1,
            heading_path="Definitions",
        ),
    ])
    tokenizer = lambda value: len(value.split())
    first = chunk_approved_documents(
        [document], {"schemes": []}, token_counter=tokenizer
    )
    second = chunk_approved_documents(
        [document], {"schemes": []}, token_counter=tokenizer
    )

    assert first.index_version == second.index_version
    assert [chunk.metadata.chunk_id for chunk in first.chunks] == [
        chunk.metadata.chunk_id for chunk in second.chunks
    ]


def test_chunker_keeps_list_lead_in_with_bullets():
    document = _approved_extraction([
        TextBlock(
            "paragraph",
            "Investors should retain these documents:",
            page_number=1,
            heading_path="Record keeping",
        ),
        TextBlock(
            "list",
            "Account statement",
            page_number=1,
            heading_path="Record keeping",
        ),
        TextBlock(
            "list",
            "Transaction confirmation",
            page_number=1,
            heading_path="Record keeping",
        ),
    ])

    result = chunk_approved_documents(
        [document],
        {"schemes": []},
        token_counter=lambda value: len(value.split()),
        max_tokens=300,
    )

    assert len(result.chunks) == 1
    assert result.chunks[0].text == (
        "Investors should retain these documents:\n"
        "- Account statement\n"
        "- Transaction confirmation"
    )


def test_chunker_excludes_unapproved_documents_and_rejects_ambiguous_tables():
    ambiguous = TableReport(
        caption="Exit load",
        headers=["Investor category", "Charge"],
        row_count=1,
        units=[],
        footnotes=[],
        uncertain_cells=["row 2: expected 2 cells, found 1"],
        rows=[["All investors", "1%"]],
    )
    document = _approved_extraction([
        TextBlock("table", "Exit load table", page_number=1, heading_path="Charges"),
    ], [ambiguous])
    quarantined = {
        "inspection": {"review_status": "quarantined"},
        "extraction": document["extraction"],
    }

    result = chunk_approved_documents([document, quarantined], {"schemes": []})

    assert not result.chunks
    assert len(result.documents) == 1
    assert result.documents[0].rejected_chunk_count == 1
