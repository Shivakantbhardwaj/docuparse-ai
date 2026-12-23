from uuid import uuid4

from docuparse.db import StoredFile
from docuparse.extractor import ExtractionResult, PermanentError, RetryableError, Usage
from docuparse.schemas import Status
from docuparse.worker import Outcome, process_document


class FakeRepo:
    def __init__(self, attempts=1, exists=True):
        self.stored = StoredFile(b"%PDF-", "application/pdf", attempts) if exists else None
        self.results = []
        self.errors = []

    async def start_attempt(self, doc_id):
        return self.stored

    async def save_result(self, doc_id, extraction, score, issues, status, usage):
        self.results.append((status, score, issues, usage))

    async def save_error(self, doc_id, error, status):
        self.errors.append((status, error))


class FakeExtractor:
    def __init__(self, outcome):
        self.outcome = outcome

    async def extract(self, content, media_type):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


async def test_successful_extraction_is_scored_and_saved(invoice):
    repo = FakeRepo()
    extractor = FakeExtractor(ExtractionResult(invoice, Usage(input_tokens=1000, output_tokens=200), "claude-opus-5-6"))

    assert await process_document(uuid4(), repo, extractor) == Outcome.DONE
    status, score, issues, usage = repo.results[0]
    assert (status, score, issues) == (Status.COMPLETED, 0.95, [])
    assert usage["cost_usd"] == 0.008


async def test_transient_failure_is_retried_until_attempts_run_out():
    error = RetryableError("rate limited")
    first = FakeRepo(attempts=1)
    assert await process_document(uuid4(), first, FakeExtractor(error), max_attempts=3) == Outcome.RETRY
    assert first.errors[0][0] == Status.QUEUED

    last = FakeRepo(attempts=3)
    assert await process_document(uuid4(), last, FakeExtractor(error), max_attempts=3) == Outcome.FAILED
    assert last.errors[0] == (Status.FAILED, "Gave up after 3 attempts: rate limited")


async def test_permanent_failure_is_not_retried():
    repo = FakeRepo(attempts=1)
    assert await process_document(uuid4(), repo, FakeExtractor(PermanentError("refused"))) == Outcome.FAILED
    assert repo.errors == [(Status.FAILED, "refused")]


async def test_unexpected_errors_get_the_same_bounded_retries():
    # e.g. the SDK raises TypeError when no credentials are configured
    error = TypeError("Could not resolve authentication method")
    assert await process_document(uuid4(), FakeRepo(attempts=1), FakeExtractor(error), max_attempts=3) == Outcome.RETRY
    last = FakeRepo(attempts=3)
    assert await process_document(uuid4(), last, FakeExtractor(error), max_attempts=3) == Outcome.FAILED
    assert last.errors[0][1].startswith("Gave up after 3 attempts: TypeError")


async def test_finished_or_unknown_documents_are_skipped():
    assert await process_document(uuid4(), FakeRepo(exists=False), FakeExtractor(None)) == Outcome.SKIPPED
