"""HTTP API: upload a document, then poll for its extraction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Protocol
from uuid import UUID

import aio_pika
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, status
from psycopg_pool import AsyncConnectionPool

from . import queue
from .config import settings
from .db import PostgresRepository, Repository
from .extractor import SUPPORTED_TYPES
from .schemas import DocumentOut

# File signatures, so the declared Content-Type can't smuggle in another format.
MAGIC = {
    b"%PDF-": "application/pdf",
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF8": "image/gif",
}


class Publisher(Protocol):
    async def __call__(self, doc_id: UUID) -> None: ...


def sniff_media_type(content: bytes) -> str | None:
    for signature, media_type in MAGIC.items():
        if content.startswith(signature):
            return media_type
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncConnectionPool(settings.database_url, open=False) as pool:
        repo = PostgresRepository(pool)
        await repo.ensure_schema()
        connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        async with connection:
            channel = await connection.channel(publisher_confirms=True)
            await queue.declare(channel)
            app.state.repo = repo
            app.state.publish = lambda doc_id: queue.publish(channel, doc_id)
            yield


app = FastAPI(title="DocuParse AI", version="0.1.0", lifespan=lifespan)


def get_repo(request: Request) -> Repository:
    return request.app.state.repo


def get_publisher(request: Request) -> Publisher:
    return request.app.state.publish


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/documents", status_code=status.HTTP_202_ACCEPTED, response_model=DocumentOut)
async def upload_document(
    file: UploadFile,
    repo: Annotated[Repository, Depends(get_repo)],
    publish: Annotated[Publisher, Depends(get_publisher)],
) -> DocumentOut:
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File exceeds {settings.max_upload_bytes} bytes")
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "File is empty")
    media_type = sniff_media_type(content)
    if media_type not in SUPPORTED_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Upload a PDF, PNG, JPEG, WEBP or GIF file")

    filename = (file.filename or "upload")[:255]
    document = await repo.create(filename, media_type, content)
    await publish(document.id)
    return document


@app.get("/documents/{doc_id}", response_model=DocumentOut)
async def get_document(doc_id: UUID, repo: Annotated[Repository, Depends(get_repo)]) -> DocumentOut:
    document = await repo.get(doc_id)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document
