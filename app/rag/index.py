from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np

from app.models.index import IndexHealth
from app.rag.embeddings import EMBEDDING_DIMENSION
from app.rag.ingest import is_allowed_host


class IndexStore:
    def __init__(
        self,
        root: str | Path,
        allowlist: dict[str, Any],
    ) -> None:
        self.root = Path(root)
        self.allowlist = allowlist
        self.pointer_path = self.root / "active.json"
        self.versions_path = self.root / "versions"

    def _active_pointer(self) -> dict[str, Any] | None:
        if not self.pointer_path.is_file():
            return None
        pointer = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        if not isinstance(pointer, dict):
            raise ValueError("Active index pointer is invalid")
        version = pointer.get("index_version")
        directory = pointer.get("directory")
        if not isinstance(version, str) or not version:
            raise ValueError("Active index pointer has no index version")
        if not isinstance(directory, str) or not directory:
            raise ValueError("Active index pointer has no directory")
        if Path(directory).is_absolute() or ".." in Path(directory).parts:
            raise ValueError("Active index pointer contains an invalid directory")
        return pointer

    def _database_path(self, pointer: dict[str, Any]) -> Path:
        database_path = self.root / pointer["directory"] / "index.sqlite3"
        if not database_path.is_file():
            raise FileNotFoundError("Active index database is missing")
        return database_path

    @staticmethod
    def _connect(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            connection = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro",
                uri=True,
            )
            connection.execute("PRAGMA query_only = ON")
        else:
            connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def load_snapshot(self) -> dict[str, Any] | None:
        pointer = self._active_pointer()
        if pointer is None:
            return None
        database_path = self._database_path(pointer)
        with closing(self._connect(database_path, readonly=True)) as connection:
            metadata = {
                row["key"]: row["value"]
                for row in connection.execute("SELECT key, value FROM index_metadata")
            }
            if metadata.get("index_version") != pointer["index_version"]:
                raise ValueError("Active index version does not match its database")
            documents = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM documents ORDER BY canonical_source_url"
                )
            ]
            for document in documents:
                document["warnings"] = json.loads(document.pop("warnings_json"))
            chunks = []
            for row in connection.execute(
                "SELECT chunk_id, document_id, text, embedding_text, "
                "metadata_json, embedding FROM chunks ORDER BY chunk_id"
            ):
                embedding = np.frombuffer(row["embedding"], dtype="<f4").copy()
                chunks.append({
                    "chunk_id": row["chunk_id"],
                    "document_id": row["document_id"],
                    "text": row["text"],
                    "embedding_text": row["embedding_text"],
                    "metadata": json.loads(row["metadata_json"]),
                    "embedding": embedding,
                })
        return {
            "pointer": pointer,
            "metadata": metadata,
            "documents": documents,
            "chunks": chunks,
        }

    def promote_candidate(
        self,
        *,
        index_version: str,
        documents: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        schemes: dict[str, Any],
        model_id: str,
        model_revision: str,
        refreshed_at: datetime,
    ) -> None:
        if not re.fullmatch(r"[a-f0-9]{16}", index_version):
            raise ValueError("Candidate index version is invalid")
        self._validate_records(documents, chunks, schemes, index_version)

        self.root.mkdir(parents=True, exist_ok=True)
        self.versions_path.mkdir(parents=True, exist_ok=True)
        staging_path = Path(tempfile.mkdtemp(prefix=".candidate-", dir=self.root))
        database_path = staging_path / "index.sqlite3"
        try:
            self._write_database(
                database_path,
                index_version=index_version,
                documents=documents,
                chunks=chunks,
                schemes=schemes,
                model_id=model_id,
                model_revision=model_revision,
            )
            self._validate_database(database_path, index_version, len(chunks))

            version_path = self.versions_path / index_version
            if version_path.exists():
                self._validate_database(
                    version_path / "index.sqlite3",
                    index_version,
                    len(chunks),
                )
                shutil.rmtree(staging_path)
            else:
                os.replace(staging_path, version_path)
                self._fsync_directory(self.versions_path)

            pointer = {
                "index_version": index_version,
                "directory": str(Path("versions") / index_version),
                "refreshed_at": refreshed_at.isoformat(),
            }
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix=".active-",
                suffix=".tmp",
                dir=self.root,
                delete=False,
            ) as temporary:
                json.dump(pointer, temporary, separators=(",", ":"))
                temporary.flush()
                os.fsync(temporary.fileno())
                pointer_temp_path = Path(temporary.name)
            try:
                os.replace(pointer_temp_path, self.pointer_path)
                self._fsync_directory(self.root)
            finally:
                pointer_temp_path.unlink(missing_ok=True)
        finally:
            if staging_path.exists():
                shutil.rmtree(staging_path)

    def health(self) -> IndexHealth:
        pointer = self._active_pointer()
        if pointer is None:
            return IndexHealth(status="unavailable")

        database_path = self._database_path(pointer)
        with closing(self._connect(database_path, readonly=True)) as connection:
            metadata = {
                row["key"]: row["value"]
                for row in connection.execute("SELECT key, value FROM index_metadata")
            }
            if metadata.get("index_version") != pointer["index_version"]:
                raise ValueError("Active index version does not match its database")
            document_count = connection.execute(
                "SELECT COUNT(*) FROM documents"
            ).fetchone()[0]
            chunk_count = connection.execute(
                "SELECT COUNT(*) FROM chunks"
            ).fetchone()[0]
            scheme_coverage = [
                row["canonical_name"]
                for row in connection.execute(
                    "SELECT DISTINCT schemes.canonical_name "
                    "FROM schemes JOIN documents USING (scheme_id) "
                    "JOIN chunks USING (document_id) "
                    "WHERE documents.status IN ('active', 'stale') "
                    "ORDER BY schemes.canonical_name"
                )
            ]
            stale_or_failed_count = connection.execute(
                "SELECT COUNT(*) FROM documents WHERE status IN ('stale', 'failed')"
            ).fetchone()[0]

        refreshed_at = datetime.fromisoformat(pointer["refreshed_at"])
        return IndexHealth(
            status="ready",
            active_index_version=pointer["index_version"],
            document_count=document_count,
            chunk_count=chunk_count,
            last_refresh_time=refreshed_at,
            scheme_coverage=scheme_coverage,
            stale_or_failed_source_count=stale_or_failed_count,
        )

    def vector_search(
        self,
        query_vector: np.ndarray,
        *,
        limit: int = 8,
        scheme_id: str | None = None,
        include_stale: bool = False,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            raise ValueError("Search limit must be positive")
        query = np.asarray(query_vector, dtype=np.float32)
        if query.shape != (EMBEDDING_DIMENSION,) or not np.isfinite(query).all():
            raise ValueError("Query vector has an invalid shape or value")
        norm = float(np.linalg.norm(query))
        if norm == 0:
            raise ValueError("Query vector must not be zero")
        query = query / norm

        pointer = self._active_pointer()
        if pointer is None:
            return []
        with closing(
            self._connect(self._database_path(pointer), readonly=True)
        ) as connection:
            conditions = []
            parameters: list[Any] = []
            if not include_stale:
                conditions.append("documents.status = 'active'")
            if scheme_id is not None:
                conditions.append("documents.scheme_id = ?")
                parameters.append(scheme_id)
            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            rows = connection.execute(
                "SELECT chunks.chunk_id, chunks.document_id, chunks.text, "
                "chunks.metadata_json, chunks.embedding, documents.status "
                "FROM chunks JOIN documents USING (document_id) "
                f"{where}",
                parameters,
            ).fetchall()

        results = []
        for row in rows:
            vector = np.frombuffer(row["embedding"], dtype="<f4")
            score = float(np.dot(query, vector))
            results.append({
                "chunk_id": row["chunk_id"],
                "document_id": row["document_id"],
                "text": row["text"],
                "metadata": json.loads(row["metadata_json"]),
                "status": row["status"],
                "score": score,
            })
        results.sort(key=lambda result: result["score"], reverse=True)
        return results[:limit]

    def keyword_search(
        self,
        query: str,
        *,
        limit: int = 8,
        scheme_id: str | None = None,
        include_stale: bool = False,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            raise ValueError("Search limit must be positive")
        terms = re.findall(r"\w+", query, flags=re.UNICODE)
        if not terms:
            return []
        match_query = " OR ".join(f'"{term}"' for term in terms)
        conditions = ["chunk_fts MATCH ?"]
        parameters: list[Any] = [match_query]
        if not include_stale:
            conditions.append("documents.status = 'active'")
        if scheme_id is not None:
            conditions.append("documents.scheme_id = ?")
            parameters.append(scheme_id)
        parameters.append(limit)

        pointer = self._active_pointer()
        if pointer is None:
            return []
        with closing(
            self._connect(self._database_path(pointer), readonly=True)
        ) as connection:
            rows = connection.execute(
                "SELECT chunks.chunk_id, chunks.document_id, chunks.text, "
                "chunks.metadata_json, documents.status, bm25(chunk_fts) AS rank "
                "FROM chunk_fts JOIN chunks USING (chunk_id) "
                "JOIN documents USING (document_id) "
                f"WHERE {' AND '.join(conditions)} "
                "ORDER BY rank LIMIT ?",
                parameters,
            ).fetchall()
        return [
            {
                "chunk_id": row["chunk_id"],
                "document_id": row["document_id"],
                "text": row["text"],
                "metadata": json.loads(row["metadata_json"]),
                "status": row["status"],
                "score": float(row["rank"]),
            }
            for row in rows
        ]

    def _validate_records(
        self,
        documents: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        schemes: dict[str, Any],
        index_version: str,
    ) -> None:
        scheme_by_id = {
            scheme["scheme_id"]: scheme for scheme in schemes.get("schemes", [])
        }
        if not scheme_by_id:
            raise ValueError("Scheme manifest is empty")
        document_by_id: dict[str, dict[str, Any]] = {}
        source_urls: set[str] = set()
        document_ids: set[str] = set()
        for document in documents:
            document_id = document.get("document_id")
            source_url = document.get("canonical_source_url")
            if (
                not isinstance(document_id, str)
                or not document_id
                or not isinstance(source_url, str)
                or not source_url
                or source_url in source_urls
                or document_id in document_ids
            ):
                raise ValueError("Candidate contains a document with invalid identity")
            source_urls.add(source_url)
            document_ids.add(document_id)
            document_by_id[document_id] = document
            if document.get("status") not in {"active", "stale", "failed", "quarantined"}:
                raise ValueError(f"Document {source_url} has an invalid status")
            if document["status"] in {"active", "stale"} and not all(
                document.get(field)
                for field in (
                    "document_checksum",
                    "title",
                    "document_type",
                    "extraction_date",
                )
            ):
                raise ValueError(f"Document {source_url} is missing required metadata")
            self._validate_source_url(source_url)
            final_url = document.get("final_url") or source_url
            self._validate_source_url(final_url)
            final_host = document.get("final_host") or urlparse(final_url).hostname
            if not isinstance(final_host, str) or not final_host or final_host.lower().rstrip(".") != (
                urlparse(final_url).hostname or ""
            ).lower().rstrip("."):
                raise ValueError(f"Document {source_url} has an invalid final host")
            if document.get("scheme_id") and document["scheme_id"] not in scheme_by_id:
                raise ValueError(f"Document {source_url} has an unknown scheme")

        seen_chunk_ids: set[str] = set()
        covered_schemes: set[str] = set()
        for chunk in chunks:
            chunk_id = chunk.get("chunk_id")
            document_id = chunk.get("document_id")
            document = document_by_id.get(document_id)
            metadata = chunk.get("metadata")
            if not chunk_id or chunk_id in seen_chunk_ids:
                raise ValueError("Candidate contains a missing or duplicate chunk ID")
            seen_chunk_ids.add(chunk_id)
            if document is None or document.get("status") not in {"active", "stale"}:
                raise ValueError(f"Chunk {chunk_id} has no usable source document")
            if not isinstance(metadata, dict):
                raise ValueError(f"Chunk {chunk_id} has invalid metadata")
            required_fields = (
                "document_type",
                "extraction_date",
                "section_heading_path",
                "chunk_sequence",
            )
            if (
                metadata.get("chunk_id") != chunk_id
                or metadata.get("document_id") != document_id
                or metadata.get("source_url") != document["canonical_source_url"]
                or metadata.get("index_version") != index_version
                or not metadata.get("content_checksum")
                or metadata.get("scheme_id") != document.get("scheme_id")
                or any(not metadata.get(field) for field in required_fields)
                or not isinstance(metadata.get("chunk_sequence"), int)
                or metadata["chunk_sequence"] <= 0
            ):
                raise ValueError(f"Chunk {chunk_id} has inconsistent metadata")
            if not isinstance(chunk.get("text"), str) or not chunk["text"].strip():
                raise ValueError(f"Chunk {chunk_id} has empty content")
            if not isinstance(chunk.get("embedding_text"), str) or not chunk["embedding_text"].strip():
                raise ValueError(f"Chunk {chunk_id} has no embedding input")
            vector = np.asarray(chunk.get("embedding"), dtype=np.float32)
            if (
                vector.shape != (EMBEDDING_DIMENSION,)
                or not np.isfinite(vector).all()
                or not np.isclose(np.linalg.norm(vector), 1.0, rtol=1e-4, atol=1e-4)
            ):
                raise ValueError(f"Chunk {chunk_id} has an invalid embedding")
            scheme_id = document.get("scheme_id")
            if scheme_id:
                covered_schemes.add(scheme_id)

        missing_schemes = set(scheme_by_id) - covered_schemes
        if missing_schemes:
            raise ValueError(
                "Candidate is missing scheme coverage: "
                + ", ".join(sorted(missing_schemes))
            )
        if not chunks:
            raise ValueError("Candidate index contains no chunks")

    def _validate_source_url(self, url: str) -> None:
        parsed = urlparse(url)
        host = parsed.hostname
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or not is_allowed_host(host, self.allowlist)
        ):
            raise ValueError(f"Candidate source URL is not allowlisted: {url}")
        if host.lower().endswith("groww.in"):
            configured_urls = {
                item.rstrip("/")
                for item in self.allowlist.get("groww_scheme_urls", [])
            }
            if parsed.geturl().rstrip("/") not in configured_urls:
                raise ValueError(f"Candidate Groww URL is not configured: {url}")

    @staticmethod
    def _write_database(
        path: Path,
        *,
        index_version: str,
        documents: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        schemes: dict[str, Any],
        model_id: str,
        model_revision: str,
    ) -> None:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(
                """
                CREATE TABLE index_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE schemes (
                    scheme_id TEXT PRIMARY KEY,
                    canonical_name TEXT NOT NULL,
                    aliases_json TEXT NOT NULL
                );
                CREATE TABLE documents (
                    document_id TEXT PRIMARY KEY,
                    canonical_source_url TEXT NOT NULL UNIQUE,
                    final_url TEXT NOT NULL,
                    final_host TEXT NOT NULL,
                    document_checksum TEXT,
                    title TEXT NOT NULL,
                    document_type TEXT NOT NULL,
                    scheme_id TEXT REFERENCES schemes(scheme_id),
                    publication_date TEXT,
                    extraction_date TEXT,
                    status TEXT NOT NULL,
                    warnings_json TEXT NOT NULL
                );
                CREATE TABLE chunks (
                    chunk_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(document_id),
                    text TEXT NOT NULL,
                    embedding_text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    embedding BLOB NOT NULL
                );
                CREATE VIRTUAL TABLE chunk_fts USING fts5(
                    chunk_id UNINDEXED,
                    text,
                    tokenize = 'unicode61'
                );
                """
            )
            connection.executemany(
                "INSERT INTO index_metadata (key, value) VALUES (?, ?)",
                [
                    ("index_version", index_version),
                    ("model_id", model_id),
                    ("model_revision", model_revision),
                    ("document_count", str(len(documents))),
                    ("chunk_count", str(len(chunks))),
                ],
            )
            connection.executemany(
                "INSERT INTO schemes (scheme_id, canonical_name, aliases_json) "
                "VALUES (?, ?, ?)",
                [
                    (
                        scheme["scheme_id"],
                        scheme["canonical_name"],
                        json.dumps(scheme.get("search_aliases", [])),
                    )
                    for scheme in schemes["schemes"]
                ],
            )
            connection.executemany(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        document["document_id"],
                        document["canonical_source_url"],
                        document["final_url"],
                        document["final_host"],
                        document.get("document_checksum"),
                        document.get("title") or "",
                        document.get("document_type") or "",
                        document.get("scheme_id"),
                        document.get("publication_date"),
                        document.get("extraction_date"),
                        document["status"],
                        json.dumps(document.get("warnings", [])),
                    )
                    for document in documents
                ],
            )
            for chunk in chunks:
                vector = np.asarray(chunk["embedding"], dtype="<f4")
                metadata_json = json.dumps(
                    chunk["metadata"],
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                connection.execute(
                    "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        chunk["chunk_id"],
                        chunk["document_id"],
                        chunk["text"],
                        chunk["embedding_text"],
                        metadata_json,
                        vector.tobytes(),
                    ),
                )
                connection.execute(
                    "INSERT INTO chunk_fts (chunk_id, text) VALUES (?, ?)",
                    (chunk["chunk_id"], chunk["text"]),
                )

    @staticmethod
    def _validate_database(path: Path, index_version: str, expected_chunks: int) -> None:
        if not path.is_file():
            raise FileNotFoundError("Candidate SQLite database was not created")
        with closing(sqlite3.connect(path)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise ValueError(f"SQLite integrity check failed: {integrity}")
            metadata = dict(connection.execute("SELECT key, value FROM index_metadata"))
            if metadata.get("index_version") != index_version:
                raise ValueError("SQLite index version does not match the candidate")
            chunk_count = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            fts_count = connection.execute("SELECT COUNT(*) FROM chunk_fts").fetchone()[0]
            if chunk_count != expected_chunks or fts_count != expected_chunks:
                raise ValueError("SQLite chunk and FTS counts do not match")
            if not expected_chunks:
                raise ValueError("Candidate index contains no chunks")
            first_row = connection.execute(
                "SELECT embedding, text FROM chunks ORDER BY chunk_id LIMIT 1"
            ).fetchone()
            vector = np.frombuffer(first_row[0], dtype="<f4")
            if vector.shape != (EMBEDDING_DIMENSION,) or not np.isfinite(vector).all():
                raise ValueError("SQLite vector smoke test failed")
            scores = []
            for row in connection.execute("SELECT embedding FROM chunks"):
                candidate = np.frombuffer(row[0], dtype="<f4")
                scores.append(float(np.dot(vector, candidate)))
            if (
                not scores
                or not np.isfinite(scores).all()
                or not np.isclose(max(scores), 1.0, rtol=1e-4, atol=1e-4)
            ):
                raise ValueError("SQLite cosine-search smoke test failed")
            match_term = re.search(r"\w+", first_row[1], flags=re.UNICODE)
            if match_term is None or connection.execute(
                "SELECT 1 FROM chunk_fts WHERE chunk_fts MATCH ? LIMIT 1",
                (f'"{match_term.group(0)}"',),
            ).fetchone() is None:
                raise ValueError("SQLite FTS smoke test failed")

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
