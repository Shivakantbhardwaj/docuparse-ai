"""Consumes document ids from RabbitMQ, extracts them with Claude, and stores the result."""

import asyncio
import json
import logging
import time
from enum import StrEnum
from uuid import UUID

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from psycopg_pool import AsyncConnectionPool

from . import queue
from .config import settings
from .db import PostgresRepository, Repository
from .extractor import ClaudeExtractor, Extractor, PermanentError, RetryableError
from .schemas import Status
from .validation import assess

log = logging.getLogger("docuparse.worker")


class Outcome(StrEnum):
    DONE = "done"
    RETRY = "retry"
    FAILED = "failed"
    SKIPPED = "skipped"


async def process_document(
    doc_id: UUID, repo: Repository, extractor: Extractor, max_attempts: int = settings.max_attempts
) -> Outcome:
    stored = await repo.start_attempt(doc_id)
    if stored is None:
        return Outcome.SKIPPED  # unknown id or already finished (duplicate delivery)

    started = time.perf_counter()
    try:
        result = await extractor.extract(stored.content, stored.media_type)
    except PermanentError as exc:
        await repo.save_error(doc_id, str(exc), Status.FAILED)
        return Outcome.FAILED
    except Exception as exc:  # transient, or unexpected (e.g. missing credentials): retry, but only max_attempts times
        if isinstance(exc, RetryableError):
            reason = str(exc)
        else:
            log.exception("unexpected error extracting document %s", doc_id)
            reason = f"{type(exc).__name__}: {exc}"
        if stored.attempts < max_attempts:
            log.warning("document %s attempt %d failed, will retry: %s", doc_id, stored.attempts, reason)
            await repo.save_error(doc_id, reason, Status.QUEUED)
            return Outcome.RETRY
        await repo.save_error(doc_id, f"Gave up after {stored.attempts} attempts: {reason}", Status.FAILED)
        return Outcome.FAILED

    verdict = assess(result.extraction)
    usage = {
        "model": result.model,
        "input_tokens": result.usage.input_tokens,
        "output_tokens": result.usage.output_tokens,
        "cost_usd": round(result.usage.cost_usd, 6),
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }
    await repo.save_result(doc_id, result.extraction, verdict.score, verdict.issues, verdict.status, usage)
    log.info(json.dumps({"document_id": str(doc_id), "status": verdict.status, "score": verdict.score, **usage}))
    return Outcome.DONE


async def handle(
    message: AbstractIncomingMessage, channel: AbstractChannel, repo: Repository, extractor: Extractor
) -> None:
    async with message.process(requeue=False):  # ack when the block exits, reject if it raises
        try:
            doc_id = UUID(message.body.decode())
        except ValueError:
            log.error("dropping malformed message %r", message.body[:100])
            return
        try:
            outcome = await process_document(doc_id, repo, extractor)
        except Exception:
            # Unexpected (e.g. database down): park the id on the delay queue instead of losing it.
            log.exception("document %s crashed the worker", doc_id)
            await queue.publish(channel, doc_id, queue.RETRY)
            return
        if outcome == Outcome.RETRY:
            await queue.publish(channel, doc_id, queue.RETRY)
        elif outcome == Outcome.FAILED:
            await queue.publish(channel, doc_id, queue.DEAD)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    async with AsyncConnectionPool(settings.database_url, open=False) as pool:
        repo = PostgresRepository(pool)
        await repo.ensure_schema()
        extractor = ClaudeExtractor()
        connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        async with connection:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=4)
            main_queue = await queue.declare(channel)
            await main_queue.consume(lambda message: handle(message, channel, repo, extractor))
            log.info("worker listening on %s", queue.MAIN)
            await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
