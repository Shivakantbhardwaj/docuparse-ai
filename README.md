# DocuParse AI – Document Extraction Pipeline

A FastAPI service that turns invoices and receipts (PDFs or images) into structured, validated JSON using a multimodal LLM. Uploads are processed asynchronously by RabbitMQ workers with retries and a dead-letter queue. Every result gets a confidence score, and anything doubtful is flagged for human review instead of being trusted blindly.

**Stack:** Python 3.12 · FastAPI · Pydantic · Claude vision (Anthropic SDK, structured outputs) · RabbitMQ (aio-pika) · PostgreSQL (psycopg 3) · Docker · pytest · uv

## How it works

```
POST /documents ──► FastAPI ──► PostgreSQL (status: queued)
                       │
                       └──► RabbitMQ  documents.extract
                                 │
                           worker (aio-pika, prefetch 4)
                                 │  Claude vision + Pydantic-schema structured output
                                 ▼
                     validation + confidence score
                                 │
          ┌──────────────────────┼─────────────────────────┐
     completed             needs_review                 error
                                                          │
                         transient: documents.extract.retry (10 s delay, max 3 attempts)
                         permanent / exhausted: documents.extract.dlq  (status: failed)

GET /documents/{id} ──► status, extraction, confidence score, issues
```

- **Extraction:** The worker sends the PDF (as a document block) or image (as an image block) to Claude with a Pydantic schema as the structured output format, so the response is parsed and validated into typed fields: vendor, document number, date, currency, line items, subtotal, tax, total, and the model's own per-field confidence. The prompt tells the model to return `null` for anything missing instead of guessing.
- **Validation and confidence:** Cross-checks catch extraction errors the model can't see: line items vs subtotal, quantity × unit price vs amount, subtotal + tax vs total (with rounding tolerance), plus missing key fields. The confidence score is the weakest field confidence minus a penalty per failed check. Below the threshold (0.8 by default), or with any failed check, the document is marked `needs_review`.
- **Reliability:** Errors are classified. Rate limits, 5xx errors, network failures, schema-enforcement failures and unexpected errors are retried through a TTL delay queue that dead-letters back into the work queue. Refusals, bad requests and exhausted retries go to the dead-letter queue with the reason stored on the document. Duplicate deliveries are skipped, because a document is only claimed while it is queued or processing. On a safety refusal, the API's server-side fallback reruns the request on another model.
- **Upload safety:** The file type is detected from the file's own signature (magic bytes), not the client's `Content-Type`. Uploads are capped at 10 MB and empty files are rejected.
- **Observability:** Each extraction logs tokens, latency and USD cost as JSON and stores them with the document.

All sample documents are fictional.

## Run it locally

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/), and Claude API access.

```bash
docker compose up -d          # PostgreSQL on 5434, RabbitMQ on 5673 (UI on http://localhost:15673, guest/guest)
uv sync
ant auth login                # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

uv run uvicorn docuparse.api:app --reload      # terminal 1: API on http://localhost:8000/docs
uv run python -m docuparse.worker              # terminal 2: worker
```

Try it:

```bash
curl -F "file=@samples/invoice-northwind.pdf" localhost:8000/documents     # returns {"id": ..., "status": "queued"}
curl localhost:8000/documents/<id>                                          # poll until completed / needs_review
```

`samples/invoice-apex-total-mismatch.pdf` has a total that doesn't add up, so it should come back as `needs_review`.

To run everything in containers instead: `ANTHROPIC_API_KEY=... docker compose --profile app up -d --build`.

## Tests and evaluation

```bash
uv run pytest            # 25 unit tests with a fake model, database and broker: no network, no cost
uv run python eval/run_eval.py   # field accuracy on the labelled samples; calls the real model, prints the cost
```

## Configuration

Settings come from environment variables (or `.env`):

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5434/docuparse` | PostgreSQL |
| `RABBITMQ_URL` | `amqp://guest:guest@localhost:5673/` | RabbitMQ |
| `CLAUDE_MODEL` | `claude-opus-5-6` | Extraction model |
| `MAX_ATTEMPTS` | `3` | Attempts before a document goes to the dead-letter queue |
| `RETRY_DELAY_MS` | `10000` | Delay between attempts |
| `REVIEW_THRESHOLD` | `0.8` | Minimum confidence score for `completed` |

Note: `claude-opus-5-6` requires 30-day data retention on the Anthropic account. Under zero data retention, set `CLAUDE_MODEL=claude-opus-5-5`.

## Project structure

```
src/docuparse/
  api.py          upload and status endpoints, file-type sniffing
  worker.py       RabbitMQ consumer, retry / dead-letter routing
  extractor.py    Claude vision call, structured output, error classification, cost
  validation.py   arithmetic cross-checks and confidence scoring
  schemas.py      Pydantic models for the extraction and the API
  db.py           PostgreSQL repository
  queue.py        queue topology (work, delay, dead-letter)
tests/            unit tests
eval/             labelled expectations and the evaluation runner
samples/          fictional invoices and a receipt
```
