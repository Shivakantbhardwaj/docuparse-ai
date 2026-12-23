from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest

from docuparse.api import app, get_publisher, get_repo
from docuparse.schemas import DocumentOut, Status


class FakeRepo:
    def __init__(self):
        self.docs = {}

    async def create(self, filename, media_type, content):
        now = datetime.now(UTC)
        doc = DocumentOut(
            id=uuid4(), filename=filename, status=Status.QUEUED, attempts=0, created_at=now, updated_at=now
        )
        self.docs[doc.id] = (doc, media_type)
        return doc

    async def get(self, doc_id):
        entry = self.docs.get(doc_id)
        return entry[0] if entry else None


@pytest.fixture
def setup():
    repo, published = FakeRepo(), []

    async def publish(doc_id):
        published.append(doc_id)

    app.dependency_overrides = {get_repo: lambda: repo, get_publisher: lambda: publish}
    # ASGITransport does not run the lifespan, so no database or broker is needed.
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    yield client, repo, published
    app.dependency_overrides = {}


async def test_upload_stores_and_queues_the_document(setup):
    client, repo, published = setup
    response = await client.post("/documents", files={"file": ("bill.pdf", b"%PDF-1.7 body", "application/pdf")})

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert published == [repo.docs[next(iter(repo.docs))][0].id]

    fetched = await client.get(f"/documents/{body['id']}")
    assert fetched.json()["filename"] == "bill.pdf"


async def test_declared_type_is_ignored_in_favour_of_file_contents(setup):
    client, _, published = setup
    response = await client.post("/documents", files={"file": ("x.pdf", b"<html>not a pdf</html>", "application/pdf")})
    assert response.status_code == 415
    assert published == []


async def test_png_is_detected_from_its_signature(setup):
    client, repo, _ = setup
    await client.post("/documents", files={"file": ("r.bin", b"\x89PNG\r\n\x1a\n...", "application/octet-stream")})
    assert next(iter(repo.docs.values()))[1] == "image/png"


async def test_empty_and_oversized_uploads_are_rejected(setup, monkeypatch):
    client, _, _ = setup
    assert (await client.post("/documents", files={"file": ("e.pdf", b"", "application/pdf")})).status_code == 400

    monkeypatch.setattr("docuparse.api.settings.max_upload_bytes", 10)
    big = await client.post("/documents", files={"file": ("b.pdf", b"%PDF-" + b"x" * 20, "application/pdf")})
    assert big.status_code == 413


async def test_unknown_document_is_404_and_bad_id_is_422(setup):
    client, _, _ = setup
    assert (await client.get(f"/documents/{uuid4()}")).status_code == 404
    assert (await client.get("/documents/not-a-uuid")).status_code == 422
