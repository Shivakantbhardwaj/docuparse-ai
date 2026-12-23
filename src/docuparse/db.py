"""PostgreSQL storage for uploaded documents and their extraction results."""

import json
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .schemas import DocumentOut, Extraction, Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    filename         text NOT NULL,
    media_type       text NOT NULL,
    content          bytea NOT NULL,
    status           text NOT NULL,
    attempts         integer NOT NULL DEFAULT 0,
    extraction       jsonb,
    confidence_score real,
    issues           jsonb NOT NULL DEFAULT '[]',
    error            text,
    usage            jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_status_idx ON documents (status);
"""

PUBLIC_COLUMNS = "id, filename, status, attempts, extraction, confidence_score, issues, error, created_at, updated_at"


@dataclass(frozen=True)
class StoredFile:
    content: bytes
    media_type: str
    attempts: int


class Repository(Protocol):
    async def create(self, filename: str, media_type: str, content: bytes) -> DocumentOut: ...
    async def get(self, doc_id: UUID) -> DocumentOut | None: ...
    async def start_attempt(self, doc_id: UUID) -> StoredFile | None: ...
    async def save_result(
        self,
        doc_id: UUID,
        extraction: Extraction,
        score: float,
        issues: list[str],
        status: Status,
        usage: dict[str, Any],
    ) -> None: ...
    async def save_error(self, doc_id: UUID, error: str, status: Status) -> None: ...


class PostgresRepository:
    # shortcut: file bytes live in a bytea column, move them to object storage (S3) for large volumes.
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(SCHEMA)

    async def create(self, filename: str, media_type: str, content: bytes) -> DocumentOut:
        async with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"INSERT INTO documents (filename, media_type, content, status) VALUES (%s, %s, %s, %s) "
                f"RETURNING {PUBLIC_COLUMNS}",
                (filename, media_type, content, Status.QUEUED),
            )
            return DocumentOut.model_validate(await cur.fetchone())

    async def get(self, doc_id: UUID) -> DocumentOut | None:
        async with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(f"SELECT {PUBLIC_COLUMNS} FROM documents WHERE id = %s", (doc_id,))
            row = await cur.fetchone()
            return DocumentOut.model_validate(row) if row else None

    async def start_attempt(self, doc_id: UUID) -> StoredFile | None:
        """Mark a document as processing and count the attempt. None if it is already finished."""
        async with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "UPDATE documents SET status = %s, attempts = attempts + 1, updated_at = now() "
                "WHERE id = %s AND status IN (%s, %s) RETURNING content, media_type, attempts",
                (Status.PROCESSING, doc_id, Status.QUEUED, Status.PROCESSING),
            )
            row = await cur.fetchone()
            return StoredFile(row["content"], row["media_type"], row["attempts"]) if row else None

    async def save_result(
        self,
        doc_id: UUID,
        extraction: Extraction,
        score: float,
        issues: list[str],
        status: Status,
        usage: dict[str, Any],
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = %s, extraction = %s, confidence_score = %s, issues = %s, "
                "usage = %s, error = NULL, updated_at = now() WHERE id = %s",
                (status, extraction.model_dump_json(), score, json.dumps(issues), json.dumps(usage), doc_id),
            )

    async def save_error(self, doc_id: UUID, error: str, status: Status) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE documents SET status = %s, error = %s, updated_at = now() WHERE id = %s",
                (status, error, doc_id),
            )
