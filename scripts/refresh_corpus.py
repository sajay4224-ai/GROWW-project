#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from app.rag.ingest import (
    ExtractionResult,
    SourceValidationError,
    TableReport,
    TextBlock,
    detect_scheme,
    is_allowed_host,
    inspect_extraction,
    SCHEME_FACT_FIELDS,
    load_json,
    resolve_redirects,
    extract_response,
)
from app.rag.chunk import chunk_approved_documents, serialize_chunking_result


def collect_urls(scheme_manifest: dict, allowlist: dict) -> list[tuple[str, str | None]]:
    urls: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for scheme in scheme_manifest["schemes"]:
        scheme_urls = [
            (scheme["groww_discovery_url"], scheme["scheme_id"]),
            *((url, None) for url in scheme["amfi_source_urls"]),
            *((url, None) for url in scheme["sebi_source_urls"]),
        ]
        for url, scheme_hint in scheme_urls:
            if url not in seen:
                urls.append((url, scheme_hint))
                seen.add(url)
    for url in allowlist.get("shared_educational_urls", []):
        if url not in seen:
            urls.append((url, None))
            seen.add(url)
    return urls


def load_approved_checksums(path: str | None) -> dict[str, dict]:
    if not path:
        return {}
    cache_path = Path(path)
    if not cache_path.exists():
        return {}
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return {
        report["document_checksum"]: report
        for report in cache.get("reports", [])
        if report.get("review_status") == "approved"
        and report.get("document_checksum")
    }


def build_scheme_source_checks(
    schemes: dict,
    allowlist: dict,
    reports: list[dict],
    extracted_documents: list[dict],
) -> list[dict]:
    reports_by_url = {
        report["canonical_source_url"]: report
        for report in reports
        if report.get("canonical_source_url")
    }
    documents_by_url = {
        document["extraction"]["canonical_source_url"]: document
        for document in extracted_documents
        if document.get("extraction")
        and document["extraction"].get("canonical_source_url")
    }
    checks = []
    for scheme in schemes["schemes"]:
        source_urls = {
            "groww_scheme_page": [scheme["groww_discovery_url"]],
            "amfi": scheme["amfi_source_urls"],
            "sebi": scheme["sebi_source_urls"],
        }
        sources = []
        for source_type, urls in source_urls.items():
            for url in urls:
                report = reports_by_url.get(url)
                host = urlparse(url).hostname
                allowed = (
                    urlparse(url).scheme == "https"
                    and host is not None
                    and is_allowed_host(host, allowlist)
                )
                sources.append({
                    "type": source_type,
                    "url": url,
                    "allowlist_result": allowed,
                    "document_review_status": (
                        report.get("review_status") if report else "not_extracted"
                    ),
                    "document_title": report.get("title") if report else None,
                })
        groww_url = scheme["groww_discovery_url"]
        groww_report = reports_by_url.get(groww_url)
        groww_document = documents_by_url.get(groww_url)
        extraction = groww_document.get("extraction", {}) if groww_document else {}
        fact_coverage = {
            field_name: bool(
                extraction.get("scheme_facts", {}).get(field_name, {}).get("value")
                and extraction.get("scheme_facts", {}).get(field_name, {}).get("source_field")
                and extraction.get("scheme_facts", {}).get(field_name, {}).get("evidence")
            )
            for field_name in SCHEME_FACT_FIELDS
        }
        source_checks_pass = all(
            source["allowlist_result"]
            and source["document_review_status"] == "approved"
            for source in sources
            if source["type"] == "groww_scheme_page"
        )
        supporting_sources_approved = all(
            source["allowlist_result"]
            and source["document_review_status"] == "approved"
            for source in sources
            if source["type"] != "groww_scheme_page"
        )
        scheme_identity_matches = (
            groww_report is not None
            and groww_report.get("scheme_id") == scheme["scheme_id"]
            and extraction.get("expected_scheme_id") == scheme["scheme_id"]
        )
        approved = (
            source_checks_pass
            and scheme_identity_matches
            and all(fact_coverage.values())
        )
        checks.append({
            "scheme_id": scheme["scheme_id"],
            "canonical_name": scheme["canonical_name"],
            "review_status": "approved" if approved else "failed",
            "source_scope": "scheme-specific Groww facts with AMFI/SEBI supporting sources",
            "required_fact_fields": list(SCHEME_FACT_FIELDS),
            "fact_coverage": fact_coverage,
            "missing_fact_fields": [
                field_name for field_name, complete in fact_coverage.items()
                if not complete
            ],
            "scheme_identity_matches": scheme_identity_matches,
            "supporting_sources_status": (
                "approved" if supporting_sources_approved else "incomplete"
            ),
            "sources": sources,
        })
    return checks


def fixture_to_extraction(fixture: dict, scheme: dict) -> ExtractionResult:
    source_url = fixture["source_url"]
    fields = fixture["facts"]
    blocks = [
        TextBlock(
            "scheme_fact",
            f"{field_name.replace('_', ' ').title()}: {fact['value']}",
            heading_path="Scheme facts",
        )
        for field_name, fact in fields.items()
    ]
    full_text = "\n".join(block.text for block in blocks)
    checksum = hashlib.sha256(
        json.dumps(fixture, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return ExtractionResult(
        canonical_source_url=source_url,
        final_url=source_url,
        final_host=urlparse(source_url).hostname or "",
        http_status=fixture.get("http_status", 200),
        content_type="application/json",
        document_checksum=checksum,
        title=fixture["canonical_name"],
        document_type="curated_fixture",
        scheme_id=scheme["scheme_id"],
        shared_scope=None,
        publication_date=fields["expense_ratio"].get("as_of_date"),
        extraction_date=fixture["retrieved_at"],
        pdf_page_count=None,
        extracted_page_count=1,
        empty_page_count=0,
        total_text_length=len(full_text),
        blocks=blocks,
        tables=[],
        headings=["Scheme facts"],
        paragraph_count=0,
        list_count=0,
        table_count=0,
        warnings=["Offline inspection used the curated scheme-facts fixture"],
        expected_scheme_id=scheme["scheme_id"],
        scheme_facts=fields,
    )


def run_offline_inspection(processed_path: str) -> dict:
    processed_data = load_json(processed_path)
    schemes = load_json(ROOT / "data/schemes.json")
    allowlist = load_json(ROOT / "data/source_allowlist.json")
    extracted_documents = []
    reports = []

    for document in processed_data["documents"]:
        extraction_data = document.get("extraction")
        if extraction_data is None:
            report_data = document["inspection"]
            extracted_documents.append(document)
            reports.append(report_data)
            continue

        extraction_data = dict(extraction_data)
        extraction_data["blocks"] = [
            TextBlock(**block) for block in extraction_data["blocks"]
        ]
        extraction_data["tables"] = [
            TableReport(**table) for table in extraction_data["tables"]
        ]
        extraction = ExtractionResult(**extraction_data)
        if extraction.expected_scheme_id is None:
            full_text = "\n".join(block.text for block in extraction.blocks)
            extraction.scheme_id, extraction.shared_scope = detect_scheme(
                full_text + " " + extraction.title,
                schemes,
            )
        report_data = asdict(inspect_extraction(extraction, allowlist, schemes))
        reports.append(report_data)
        extracted_documents.append({
            "inspection": report_data,
            "extraction": asdict(extraction),
        })

    fixture_path = ROOT / "data/fixtures/hdfc_scheme_facts.json"
    if fixture_path.exists():
        fixture_data = load_json(fixture_path)
        present_scheme_ids = {
            document["extraction"].get("expected_scheme_id")
            for document in extracted_documents
            if document.get("extraction")
            and document["extraction"].get("scheme_facts")
        }
        schemes_by_id = {
            scheme["scheme_id"]: scheme for scheme in schemes["schemes"]
        }
        fixture_schemes = {
            scheme["scheme_id"]: scheme
            for scheme in fixture_data["schemes"]
        }
        for scheme_id, scheme in schemes_by_id.items():
            if scheme_id in present_scheme_ids or scheme_id not in fixture_schemes:
                continue
            extraction = fixture_to_extraction(fixture_schemes[scheme_id], scheme)
            report_data = asdict(inspect_extraction(extraction, allowlist, schemes))
            reports.append(report_data)
            extracted_documents.append({
                "inspection": report_data,
                "extraction": asdict(extraction),
            })

    checks = build_scheme_source_checks(
        schemes,
        allowlist,
        reports,
        extracted_documents,
    )
    result = {
        "documents_checked": len(reports),
        "approved": sum(report["review_status"] == "approved" for report in reports),
        "quarantined": sum(report["review_status"] == "quarantined" for report in reports),
        "failed": sum(report["review_status"] == "failed" for report in reports),
        "reports": reports,
        "extracted_documents": extracted_documents,
        "scheme_source_checks": checks,
        "step_7_1_status": "approved" if checks and all(
            check["review_status"] == "approved" for check in checks
        ) else "failed",
    }
    chunking = chunk_approved_documents(
        extracted_documents,
        schemes,
    )
    result["chunking"] = serialize_chunking_result(chunking)
    return result


def save_inspection_cache(path: str | None, result: dict) -> None:
    if not path:
        return
    cache_path = Path(path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"reports": result["reports"]}, indent=2),
        encoding="utf-8",
    )


def run_live_refresh(timeout: float = 20.0, inspection_cache: str | None = None) -> dict:
    root = Path(__file__).resolve().parents[1]
    schemes = load_json(root / "data/schemes.json")
    allowlist = load_json(root / "data/source_allowlist.json")
    approved_cache = load_approved_checksums(inspection_cache)
    reports: list[dict] = []
    extracted_documents: list[dict] = []

    with httpx.Client() as client:
        for url, scheme_hint in collect_urls(schemes, allowlist):
            try:
                response, final_url, final_host = resolve_redirects(
                    url,
                    allowlist,
                    client,
                    timeout_seconds=timeout,
                )
                checksum = hashlib.sha256(response.content).hexdigest()
                extraction = extract_response(
                    response,
                    canonical_url=url,
                    final_url=final_url,
                    final_host=final_host,
                    scheme_manifest=schemes,
                    expected_scheme_id=scheme_hint,
                )
                if checksum in approved_cache:
                    report_data = dict(approved_cache[checksum])
                    report_data.update({
                        "canonical_source_url": url,
                        "final_url": final_url,
                        "final_host": final_host,
                        "http_status": response.status_code,
                        "reused_approved_inspection": True,
                    })
                else:
                    report = inspect_extraction(extraction, allowlist, schemes)
                    report_data = asdict(report)
                reports.append(report_data)
                extracted_documents.append({
                    "inspection": report_data,
                    "extraction": asdict(extraction),
                })
            except (SourceValidationError, httpx.HTTPError) as exc:
                report_data = {
                    "canonical_source_url": url,
                    "allowlist_result": False,
                    "document_checksum": None,
                    "title": None,
                    "document_type": None,
                    "scheme_id": scheme_hint,
                    "shared_scope": "shared educational scope" if scheme_hint is None else None,
                    "http_status": None,
                    "review_status": "failed",
                    "review_reasons": [str(exc)],
                }
                reports.append(report_data)
                extracted_documents.append({
                    "inspection": report_data,
                    "extraction": None,
                })

    result = {
        "documents_checked": len(reports),
        "approved": sum(report["review_status"] == "approved" for report in reports),
        "quarantined": sum(report["review_status"] == "quarantined" for report in reports),
        "failed": sum(report["review_status"] == "failed" for report in reports),
        "reports": reports,
        "extracted_documents": extracted_documents,
    }
    result["scheme_source_checks"] = build_scheme_source_checks(
        schemes,
        allowlist,
        reports,
        extracted_documents,
    )
    result["step_7_1_status"] = "approved" if result["scheme_source_checks"] and all(
        check["review_status"] == "approved"
        for check in result["scheme_source_checks"]
    ) else "failed"
    chunking = chunk_approved_documents(
        extracted_documents,
        schemes,
    )
    result["chunking"] = serialize_chunking_result(chunking)
    return result


def save_processed_data(path: str, result: dict) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(
            {
                "documents": result["extracted_documents"],
                "scheme_source_checks": result["scheme_source_checks"],
                "step_7_1_status": result["step_7_1_status"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def save_chunks(path: str, result: dict) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result.get("chunking", {}), indent=2),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect approved sources and build traceable document chunks"
    )
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Reinspect the existing processed extraction without network access",
    )
    parser.add_argument(
        "--inspection-cache",
        default=os.getenv("INSPECTION_CACHE_PATH"),
        help="Internal JSON cache of approved checksum reports",
    )
    parser.add_argument(
        "--processed-output",
        default=str(ROOT / "data/processed/extracted_documents.json"),
        help="Path for extracted blocks and inspection reports",
    )
    parser.add_argument(
        "--chunks-output",
        default=str(ROOT / "data/processed/chunks.json"),
        help="Path for the Step 8 chunk artifact",
    )
    args = parser.parse_args()

    if args.offline:
        result = run_offline_inspection(args.processed_output)
    else:
        result = run_live_refresh(
            timeout=args.timeout,
            inspection_cache=args.inspection_cache,
        )
    save_inspection_cache(args.inspection_cache, result)
    save_processed_data(args.processed_output, result)
    save_chunks(args.chunks_output, result)
    if args.json:
        json_result = {
            key: value
            for key, value in result.items()
            if key not in ("extracted_documents", "chunking")
        }
        json_result["chunking_summary"] = result.get("chunking", {}).get("summary", {})
        print(json.dumps(json_result, indent=2))
    else:
        print(
            f"documents_checked={result['documents_checked']} "
            f"approved={result['approved']} "
            f"quarantined={result['quarantined']} "
            f"failed={result['failed']} "
            f"step_7_1={result['step_7_1_status']} "
            f"processed_output={args.processed_output} "
            f"chunks_output={args.chunks_output}"
        )
        print(f"chunking={result['chunking']['summary']}")
        for document in result["extracted_documents"]:
            report = document["inspection"]
            extraction = document["extraction"]
            if extraction:
                details = (
                    f"title={extraction['title']!r} "
                    f"scheme={extraction['scheme_id'] or extraction['shared_scope']} "
                    f"type={extraction['document_type']} "
                    f"pages={extraction['extracted_page_count']} "
                    f"blocks={len(extraction['blocks'])} "
                    f"paragraphs={extraction['paragraph_count']} "
                    f"lists={extraction['list_count']} "
                    f"tables={extraction['table_count']} "
                    f"text_chars={extraction['total_text_length']}"
                )
            else:
                details = "extraction unavailable"
            print(
                f"- {report.get('canonical_source_url')}: "
                f"{report['review_status']} "
                f"{details}; "
                f"{'; '.join(report.get('review_reasons', []))}"
            )
        for check in result["scheme_source_checks"]:
            print(
                f"scheme-source {check['scheme_id']}: "
                f"{check['review_status']} "
                f"({check['source_scope']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
