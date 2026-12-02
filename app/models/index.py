from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class RetrievedChunkMetadata(BaseModel):
    chunk_id: str
    document_id: str
    scheme_id: str | None = None
    canonical_scheme_name: str | None = None
    document_title: str
    document_type: str
    source_url: str
    publication_date: str | None = None
    extraction_date: str
    section_heading_path: str
    page_number: int | None = None
    chunk_sequence: int
    content_checksum: str
    index_version: str


class CorpusDocumentMetadata(BaseModel):
    document_id: str
    canonical_source_url: str
    final_url: str
    final_host: str
    document_checksum: str
    title: str
    document_type: str
    scheme_id: str | None = None
    publication_date: str | None = None
    extraction_date: str
    status: Literal["active", "stale", "failed", "quarantined"]
    warnings: list[str] = Field(default_factory=list)


class IndexHealth(BaseModel):
    status: Literal["ready", "unavailable"]
    active_index_version: str | None = None
    document_count: int = 0
    chunk_count: int = 0
    last_refresh_time: datetime | None = None
    scheme_coverage: list[str] = Field(default_factory=list)
    stale_or_failed_source_count: int = 0


class RefreshResponse(BaseModel):
    status: Literal["ok", "error", "busy"]
    documents_checked: int = 0
    documents_changed: int = 0
    chunks_indexed: int = 0
    index_version: str | None = None
    stale_or_failed_sources: list[str] = Field(default_factory=list)
    message: str | None = None
