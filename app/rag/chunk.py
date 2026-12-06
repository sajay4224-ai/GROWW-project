from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Callable
from app.rag.ingest import ExtractionResult, TableReport, TextBlock, normalize_whitespace


CHUNKER_VERSION = "structure-aware-v1"
MAX_EMBEDDING_TOKENS = 256
TARGET_MIN_CHARS = 400
TARGET_MAX_CHARS = 700
PROSE_OVERLAP_CHARS = 50

TokenCounter = Callable[[str], int]


@dataclass
class ChunkMetadata:
    chunk_id: str
    document_id: str
    scheme_id: str | None
    canonical_scheme_name: str | None
    shared_scope: str | None
    document_title: str
    document_type: str
    source_url: str
    publication_date: str | None
    effective_date: str | None
    extraction_date: str
    section_heading_path: str
    page_number: int | None
    chunk_sequence: int
    content_checksum: str
    index_version: str
    embedding_token_count: int
    tokenizer_id: str | None = None


@dataclass
class Chunk:
    text: str
    embedding_text: str
    metadata: ChunkMetadata


@dataclass
class DocumentChunkingReport:
    document_id: str
    source_url: str
    extracted_block_count: int
    accepted_chunk_count: int = 0
    duplicate_chunk_count: int = 0
    rejected_chunk_count: int = 0
    oversized_atomic_chunk_count: int = 0
    rejection_reasons: list[str] = field(default_factory=list)


@dataclass
class ChunkingResult:
    index_version: str
    token_count_mode: str
    tokenizer_id: str | None
    chunks: list[Chunk]
    documents: list[DocumentChunkingReport]

    @property
    def summary(self) -> dict[str, int | str]:
        return {
            "index_version": self.index_version,
            "token_count_mode": self.token_count_mode,
            "tokenizer_id": self.tokenizer_id or "",
            "documents_chunked": len(self.documents),
            "extracted_blocks": sum(item.extracted_block_count for item in self.documents),
            "accepted_chunks": sum(item.accepted_chunk_count for item in self.documents),
            "duplicate_chunks": sum(item.duplicate_chunk_count for item in self.documents),
            "rejected_chunks": sum(item.rejected_chunk_count for item in self.documents),
            "oversized_atomic_chunks": sum(
                item.oversized_atomic_chunk_count for item in self.documents
            ),
        }


@dataclass
class _TextUnit:
    text: str
    section: str
    page_number: int | None
    kind: str
    effective_date: str | None
    table_index: int | None = None
    row_number: int | None = None


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _default_token_counter(text: str) -> int:
    pieces = re.findall(r"\w+|[^\w\s]", text, flags=re.UNICODE)
    return sum(
        max(1, (len(piece) + 3) // 4) if piece.isalnum() else 1
        for piece in pieces
    )


def _content_date(text: str, publication_date: str | None) -> str | None:
    match = re.search(
        r"\b(?:as\s+of|as\s+on|effective|published|dated)\s*:?\s*"
        r"((?:\d{1,2}[/-][A-Za-z]{3,9}[/-]\d{2,4})|"
        r"(?:\d{4}[/-]\d{1,2}[/-]\d{1,2}))",
        text,
        re.IGNORECASE,
    )
    return match.group(1) if match else publication_date


def _prefix(
    extraction: ExtractionResult,
    scheme_name: str | None,
    section: str,
    effective_date: str | None,
    content: str,
) -> str:
    scope = scheme_name or extraction.shared_scope or "shared educational scope"
    published = effective_date or extraction.publication_date or "unknown"
    return (
        f"Scheme: {scope}\n"
        f"Document: {extraction.title} | Type: {extraction.document_type}\n"
        f"Section: {section} | Effective/published: {published}\n"
        f"Content: {content}"
    )


def _fits(
    text: str,
    extraction: ExtractionResult,
    scheme_name: str | None,
    section: str,
    effective_date: str | None,
    token_counter: TokenCounter,
    max_tokens: int,
) -> bool:
    return token_counter(
        _prefix(extraction, scheme_name, section, effective_date, text)
    ) <= max_tokens


def _split_at_safe_boundaries(
    text: str,
    can_fit: Callable[[str], bool],
    max_chars: int,
) -> list[str]:
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", text)
        if sentence.strip()
    ] or [text]
    pieces: list[str] = []
    for sentence in sentences:
        if len(sentence) <= max_chars and can_fit(sentence):
            pieces.append(sentence)
            continue
        phrases = [
            phrase.strip()
            for phrase in re.split(r"(?<=[,;:])\s+|\s+(?=—|–)", sentence)
            if phrase.strip()
        ] or [sentence]
        for phrase in phrases:
            if len(phrase) <= max_chars and can_fit(phrase):
                pieces.append(phrase)
                continue
            words = phrase.split()
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if current and (len(candidate) > max_chars or not can_fit(candidate)):
                    pieces.append(current)
                    current = word
                else:
                    current = candidate
                if not can_fit(current):
                    return []
            if current:
                pieces.append(current)
    return pieces


def _overlap(previous: str, current: str, overlap_chars: int) -> str:
    if not previous or not current or overlap_chars <= 0:
        return current
    start = max(0, len(previous) - overlap_chars)
    if start:
        whitespace = previous.find(" ", start)
        if whitespace >= 0:
            start = whitespace + 1
    suffix = previous[start:].strip()
    if not suffix:
        return current
    return f"{suffix} {current}"


def _units_from_blocks(
    extraction: ExtractionResult,
    report: DocumentChunkingReport,
) -> list[_TextUnit]:
    units: list[_TextUnit] = []
    current: list[TextBlock] = []
    current_key: tuple[str, int | None] | None = None
    table_index = 0

    def flush() -> None:
        nonlocal current, current_key
        if not current or current_key is None:
            current = []
            return
        section = current_key[0]
        page_number = current_key[1]
        index = 0
        while index < len(current):
            block = current[index]
            group = [block]
            kind = "list" if block.kind == "list" else "prose"
            index += 1
            if (
                block.kind == "paragraph"
                and index < len(current)
                and current[index].kind == "list"
                and _content_date(block.text, extraction.publication_date)
                == _content_date(current[index].text, extraction.publication_date)
            ):
                kind = "list"
                while index < len(current) and current[index].kind == "list":
                    if (
                        _content_date(current[index].text, extraction.publication_date)
                        != _content_date(block.text, extraction.publication_date)
                    ):
                        break
                    group.append(current[index])
                    index += 1
            elif block.kind == "list":
                while index < len(current) and current[index].kind == "list":
                    if (
                        _content_date(current[index].text, extraction.publication_date)
                        != _content_date(block.text, extraction.publication_date)
                    ):
                        break
                    group.append(current[index])
                    index += 1
            content = normalize_whitespace("\n".join(
                f"- {item.text}" if item.kind == "list" else item.text
                for item in group
            ))
            if content:
                units.append(_TextUnit(
                    content,
                    section,
                    page_number,
                    kind,
                    _content_date(content, extraction.publication_date),
                ))
        current = []
        current_key = None

    for block in extraction.blocks:
        if block.kind == "heading":
            flush()
            continue
        if block.kind == "table":
            flush()
            table = (
                extraction.tables[table_index]
                if table_index < len(extraction.tables)
                else None
            )
            table_index += 1
            if table is None:
                report.rejected_chunk_count += 1
                report.rejection_reasons.append("Table block has no structured table data")
                continue
            if not table.headers or table.uncertain_cells:
                report.rejected_chunk_count += 1
                report.rejection_reasons.append(
                    "Table headers are missing or cell/header association is uncertain"
                )
                continue
            if table.row_count != len(table.rows):
                report.rejected_chunk_count += 1
                report.rejection_reasons.append(
                    "Table row data is incomplete; ambiguous facts were not chunked"
                )
                continue
            units.extend(_table_units(table, block, extraction, table_index - 1))
            continue
        key = (block.heading_path or "Unsectioned", block.page_number)
        if current_key is not None and current_key != key:
            flush()
        current_key = key
        current.append(block)
    flush()
    return units


def _table_row_text(
    table: TableReport,
    row: list[str],
    row_number: int,
    headers: list[str] | None = None,
) -> str:
    columns = headers or table.headers
    values = [
        f"{header}={value}"
        for header, value in zip(columns, row)
    ]
    return f"Row {row_number}: " + " | ".join(values)


def _table_units(
    table: TableReport,
    block: TextBlock,
    extraction: ExtractionResult,
    table_index: int,
) -> list[_TextUnit]:
    section = block.heading_path or "Unsectioned"
    units: list[_TextUnit] = []
    footnote_text = (
        "\nFootnotes: " + " | ".join(table.footnotes)
        if table.footnotes
        else ""
    )
    base = (
        f"Table: {table.caption}\nColumns: {' | '.join(table.headers)}\n"
    )
    for start in range(0, len(table.rows), 1):
        row_text = _table_row_text(table, table.rows[start], start + 1)
        units.append(_TextUnit(
            base + row_text + footnote_text,
            section,
            block.page_number,
            "table",
            _content_date(row_text, extraction.publication_date),
            table_index,
            start + 1,
        ))
    return units


def _row_cell_units(
    table: TableReport,
    row: list[str],
    row_number: int,
    block: TextBlock,
    extraction: ExtractionResult,
    report: DocumentChunkingReport,
    token_counter: TokenCounter,
    max_tokens: int,
    scheme_name: str | None,
) -> list[_TextUnit]:
    section = block.heading_path or "Unsectioned"
    key = f"{table.headers[0]}={row[0]}" if row and row[0] else f"Row {row_number}"
    base = f"Table: {table.caption}\nColumns: {' | '.join(table.headers)}\nRow key: {key}\n"
    result: list[_TextUnit] = []
    for header, value in zip(table.headers, row):
        if not value:
            continue
        text = f"{base}{header}: {value}"
        if table.footnotes:
            text += "\nFootnotes: " + " | ".join(table.footnotes)
        effective = _content_date(text, extraction.publication_date)
        if not _fits(text, extraction, scheme_name, section, effective, token_counter, max_tokens):
            report.rejected_chunk_count += 1
            report.oversized_atomic_chunk_count += 1
            report.rejection_reasons.append(
                f"Table row {row_number} cell {header!r} cannot fit with its headers and row key"
            )
            return []
        result.append(_TextUnit(text, section, block.page_number, "table", effective))
    return result


def _make_chunks_for_document(
    extraction: ExtractionResult,
    report: DocumentChunkingReport,
    scheme_name: str | None,
    index_version: str,
    token_counter: TokenCounter,
    max_tokens: int,
    target_min_chars: int,
    target_max_chars: int,
    overlap_chars: int,
    tokenizer_id: str | None,
) -> list[Chunk]:
    units = _units_from_blocks(extraction, report)
    document_id = report.document_id
    chunks: list[Chunk] = []
    seen: set[tuple[str, str, int | None, str | None, str]] = set()
    buffer: list[_TextUnit] = []

    def emit(items: list[_TextUnit], content: str, atomic_oversize: bool = False) -> None:
        content = normalize_whitespace(content)
        if not content:
            report.rejected_chunk_count += 1
            report.rejection_reasons.append("Empty chunk content")
            return
        first = items[0]
        signature = (
            first.section,
            extraction.document_checksum,
            first.page_number,
            first.effective_date,
            normalize_whitespace(content).casefold(),
        )
        if signature in seen:
            report.duplicate_chunk_count += 1
            return
        seen.add(signature)
        prefix = _prefix(
            extraction,
            scheme_name,
            first.section,
            first.effective_date,
            content,
        )
        token_count = token_counter(prefix)
        if token_count > max_tokens:
            report.rejected_chunk_count += 1
            report.rejection_reasons.append("Embedding input exceeds the tokenizer limit")
            if atomic_oversize:
                report.oversized_atomic_chunk_count += 1
            return
        sequence = len(chunks) + 1
        content_checksum = _sha256(content)
        location = f"{first.section}|{first.page_number}"
        chunk_id = _sha256(
            "|".join((
                extraction.canonical_source_url,
                extraction.document_checksum,
                location,
                first.effective_date or "",
                normalize_whitespace(content).casefold(),
            ))
        )
        chunks.append(Chunk(
            text=content,
            embedding_text=prefix,
            metadata=ChunkMetadata(
                chunk_id=chunk_id,
                document_id=document_id,
                scheme_id=extraction.scheme_id,
                canonical_scheme_name=scheme_name,
                shared_scope=(
                    extraction.shared_scope or "shared educational scope"
                    if extraction.scheme_id is None
                    else None
                ),
                document_title=extraction.title,
                document_type=extraction.document_type,
                source_url=extraction.canonical_source_url,
                publication_date=extraction.publication_date,
                effective_date=first.effective_date,
                extraction_date=extraction.extraction_date,
                section_heading_path=first.section,
                page_number=first.page_number,
                chunk_sequence=sequence,
                content_checksum=content_checksum,
                index_version=index_version,
                embedding_token_count=token_count,
                tokenizer_id=tokenizer_id,
            ),
        ))
        report.accepted_chunk_count += 1
        if atomic_oversize or len(content) > target_max_chars:
            report.oversized_atomic_chunk_count += 1

    def flush_buffer() -> None:
        nonlocal buffer
        if buffer:
            emit(buffer, "\n".join(unit.text for unit in buffer))
            buffer = []

    def split_oversized_unit(unit: _TextUnit) -> None:
        can_fit = lambda part: (
            len(part) <= target_max_chars
            and _fits(
                part,
                extraction,
                scheme_name,
                unit.section,
                unit.effective_date,
                token_counter,
                max_tokens,
            )
        )
        pieces = _split_at_safe_boundaries(unit.text, can_fit, target_max_chars)
        if not pieces:
            report.rejected_chunk_count += 1
            report.oversized_atomic_chunk_count += 1
            report.rejection_reasons.append(
                "Atomic prose/list unit exceeds the tokenizer limit and could not be safely split"
            )
            return
        piece_buffer = ""
        previous_chunk = ""
        for piece in pieces:
            candidate = f"{piece_buffer} {piece}".strip()
            if piece_buffer and (len(candidate) > target_max_chars or not can_fit(candidate)):
                emit([unit], piece_buffer)
                previous_chunk = piece_buffer
                piece_buffer = ""
            if not piece_buffer and previous_chunk and unit.kind == "prose":
                overlapped = _overlap(previous_chunk, piece, overlap_chars)
                if can_fit(overlapped) and len(overlapped) <= target_max_chars:
                    piece = overlapped
            if not can_fit(piece):
                report.rejected_chunk_count += 1
                report.oversized_atomic_chunk_count += 1
                report.rejection_reasons.append(
                    "A sentence or phrase exceeds the tokenizer limit"
                )
                piece_buffer = ""
                previous_chunk = ""
                continue
            piece_buffer = f"{piece_buffer} {piece}".strip()
        if piece_buffer:
            emit([unit], piece_buffer)

    unit_index = 0
    while unit_index < len(units):
        unit = units[unit_index]
        if unit.kind == "table":
            flush_buffer()
            table_rows = [unit]
            cursor = unit_index + 1
            while (
                cursor < len(units)
                and units[cursor].kind == "table"
                and units[cursor].table_index == unit.table_index
                and units[cursor].section == unit.section
                and units[cursor].page_number == unit.page_number
                and units[cursor].effective_date == unit.effective_date
            ):
                table_rows.append(units[cursor])
                cursor += 1
            unit_index = cursor
            table_index = unit.table_index
            table = (
                extraction.tables[table_index]
                if table_index is not None and table_index < len(extraction.tables)
                else None
            )
            if table is None:
                report.rejected_chunk_count += 1
                report.rejection_reasons.append("Table row has no table metadata")
                continue
            table_buffer: list[_TextUnit] = []
            for row_unit in table_rows:
                candidate_table = [*table_buffer, row_unit]
                candidate_text = "\n".join(item.text for item in candidate_table)
                if (
                    table_buffer
                    and (
                        len(candidate_text) > target_max_chars
                        or not _fits(
                            candidate_text, extraction, scheme_name, unit.section,
                            unit.effective_date, token_counter, max_tokens,
                        )
                    )
                ):
                    emit(table_buffer, "\n".join(item.text for item in table_buffer))
                    table_buffer = []
                if not _fits(
                    row_unit.text, extraction, scheme_name, row_unit.section,
                    row_unit.effective_date, token_counter, max_tokens,
                ):
                    if table_buffer:
                        emit(table_buffer, "\n".join(item.text for item in table_buffer))
                        table_buffer = []
                    row_number = row_unit.row_number or 1
                    cell_units = _row_cell_units(
                        table,
                        table.rows[row_number - 1],
                        row_number,
                        TextBlock("table", "", row_unit.page_number, row_unit.section),
                        extraction,
                        report,
                        token_counter,
                        max_tokens,
                        scheme_name,
                    )
                    for cell_unit in cell_units:
                        emit([cell_unit], cell_unit.text)
                    continue
                table_buffer.append(row_unit)
            if table_buffer:
                emit(table_buffer, "\n".join(item.text for item in table_buffer))
            continue

        candidate_units = [*buffer, unit]
        candidate = "\n".join(item.text for item in candidate_units)
        same_context = not buffer or (
            buffer[-1].section == unit.section
            and buffer[-1].page_number == unit.page_number
            and buffer[-1].effective_date == unit.effective_date
        )
        candidate_fits = (
            same_context
            and len(candidate) <= target_max_chars
            and _fits(
                candidate,
                extraction,
                scheme_name,
                unit.section,
                unit.effective_date,
                token_counter,
                max_tokens,
            )
        )
        if buffer and candidate_fits:
            buffer = candidate_units
            unit_index += 1
            continue
        if (
            buffer
            and not candidate_fits
        ):
            previous_text = "\n".join(item.text for item in buffer)
            previous_kind = buffer[-1].kind
            flush_buffer()
            content = unit.text
            if same_context and previous_kind == "prose" and unit.kind == "prose":
                overlapped = _overlap(previous_text, content, overlap_chars)
                if (
                    len(overlapped) <= target_max_chars
                    and _fits(
                        overlapped,
                        extraction,
                        scheme_name,
                        unit.section,
                        unit.effective_date,
                        token_counter,
                        max_tokens,
                    )
                ):
                    content = overlapped
            unit = _TextUnit(
                content,
                unit.section,
                unit.page_number,
                unit.kind,
                unit.effective_date,
                unit.table_index,
                unit.row_number,
            )

        if not _fits(
            unit.text,
            extraction,
            scheme_name,
            unit.section,
            unit.effective_date,
            token_counter,
            max_tokens,
        ) or len(unit.text) > target_max_chars:
            split_oversized_unit(unit)
            unit_index += 1
            continue
        buffer = [unit]
        unit_index += 1

    flush_buffer()
    return chunks


def chunk_approved_documents(
    documents: list[dict],
    scheme_manifest: dict,
    *,
    token_counter: TokenCounter | None = None,
    max_tokens: int = MAX_EMBEDDING_TOKENS,
    target_min_chars: int = TARGET_MIN_CHARS,
    target_max_chars: int = TARGET_MAX_CHARS,
    overlap_chars: int = PROSE_OVERLAP_CHARS,
    tokenizer_id: str | None = None,
) -> ChunkingResult:
    if max_tokens <= 0 or target_min_chars <= 0 or target_max_chars < target_min_chars:
        raise ValueError("Invalid chunk sizing limits")
    count_tokens = token_counter or _default_token_counter
    schemes_by_id = {
        scheme["scheme_id"]: scheme["canonical_name"]
        for scheme in scheme_manifest["schemes"]
    }

    valid_documents = [
        item for item in documents
        if item.get("inspection", {}).get("review_status") == "approved"
        and item.get("extraction")
    ]
    index_material = "|".join(sorted(
        item["extraction"]["document_checksum"]
        for item in valid_documents
        if item["extraction"].get("document_checksum")
    ))
    index_version = _sha256(
        f"{CHUNKER_VERSION}|{tokenizer_id or 'estimated'}|{index_material}"
    )[:16]
    all_chunks: list[Chunk] = []
    reports: list[DocumentChunkingReport] = []

    for item in valid_documents:
        extraction_data = item["extraction"]
        extraction_data = dict(extraction_data)
        extraction_data["blocks"] = [
            block if isinstance(block, TextBlock) else TextBlock(**block)
            for block in extraction_data["blocks"]
        ]
        extraction_data["tables"] = [
            table if isinstance(table, TableReport) else TableReport(**table)
            for table in extraction_data.get("tables", [])
        ]
        extraction = (
            extraction_data
            if isinstance(extraction_data, ExtractionResult)
            else ExtractionResult(**extraction_data)
        )
        document_id = _sha256(
            f"{extraction.canonical_source_url}|{extraction.document_checksum}"
        )[:32]
        report = DocumentChunkingReport(
            document_id=document_id,
            source_url=extraction.canonical_source_url,
            extracted_block_count=len(extraction.blocks),
        )
        reports.append(report)
        if not all((
            extraction.canonical_source_url,
            extraction.document_checksum,
            extraction.title,
            extraction.document_type,
            extraction.extraction_date,
        )):
            report.rejected_chunk_count += 1
            report.rejection_reasons.append("Required source metadata is missing")
            continue
        all_chunks.extend(_make_chunks_for_document(
            extraction,
            report,
            schemes_by_id.get(extraction.scheme_id or ""),
            index_version,
            count_tokens,
            max_tokens,
            target_min_chars,
            target_max_chars,
            overlap_chars,
            tokenizer_id,
        ))

    return ChunkingResult(
        index_version=index_version,
        token_count_mode=(
            "provided_tokenizer"
            if token_counter is not None
            else "wordpiece_estimate"
        ),
        tokenizer_id=tokenizer_id,
        chunks=all_chunks,
        documents=reports,
    )


def serialize_chunking_result(result: ChunkingResult) -> dict:
    return {
        "index_version": result.index_version,
        "token_count_mode": result.token_count_mode,
        "tokenizer_id": result.tokenizer_id,
        "summary": result.summary,
        "documents": [asdict(report) for report in result.documents],
        "chunks": [asdict(chunk) for chunk in result.chunks],
    }
