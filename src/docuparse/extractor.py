"""Calls Claude with the document (image or PDF) and returns a schema-validated Extraction."""

import base64
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import pydantic

from .config import PRICING_PER_MTOK, settings
from .schemas import Extraction

IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
PDF_TYPE = "application/pdf"
SUPPORTED_TYPES = IMAGE_TYPES | {PDF_TYPE}

SYSTEM_PROMPT = """You extract data from invoices and receipts.
Read only what is printed in the document. If a value is missing or unreadable, return null for it;
never guess or compute a value that is not printed. Copy numbers exactly as amounts (no currency symbols
or thousands separators). Dates are ISO (YYYY-MM-DD). For each key field, give your confidence from 0 to 1
that you read it correctly: lower it for blurry, handwritten, cut-off or ambiguous text, and give 0 when
the value is null. If the document is not an invoice or receipt, set document_type to "other"."""


class RetryableError(Exception):
    """Transient failure: the job can be tried again."""


class PermanentError(Exception):
    """Trying again will not help."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    @property
    def cost_usd(self) -> float:
        return (
            self.input_tokens * PRICING_PER_MTOK["input"]
            + self.output_tokens * PRICING_PER_MTOK["output"]
            + self.cache_write_tokens * PRICING_PER_MTOK["cache_write"]
            + self.cache_read_tokens * PRICING_PER_MTOK["cache_read"]
        ) / 1_000_000


@dataclass(frozen=True)
class ExtractionResult:
    extraction: Extraction
    usage: Usage
    model: str


class Extractor(Protocol):
    async def extract(self, content: bytes, media_type: str) -> ExtractionResult: ...


def document_block(content: bytes, media_type: str) -> dict[str, Any]:
    data = base64.standard_b64encode(content).decode("ascii")
    if media_type == PDF_TYPE:
        return {"type": "document", "source": {"type": "base64", "media_type": PDF_TYPE, "data": data}}
    if media_type in IMAGE_TYPES:
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
    raise PermanentError(f"Unsupported media type: {media_type}")


class ClaudeExtractor:
    def __init__(self, client: anthropic.AsyncAnthropic | None = None) -> None:
        self._client = client or anthropic.AsyncAnthropic()

    async def extract(self, content: bytes, media_type: str) -> ExtractionResult:
        try:
            response = await self._client.beta.messages.parse(
                model=settings.claude_model,
                max_tokens=settings.max_output_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # on a safety refusal, the API retries on a suitable model
                system=SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            document_block(content, media_type),
                            {"type": "text", "text": "Extract the fields from this document."},
                        ],
                    }
                ],
                output_format=Extraction,
            )
        except pydantic.ValidationError as exc:  # cut-short or out-of-range JSON
            raise RetryableError(f"Model output failed validation: {exc.error_count()} errors") from exc
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
            raise RetryableError(f"{type(exc).__name__}: {exc}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise RetryableError(f"Claude API {exc.status_code}") from exc
            raise PermanentError(f"Claude API {exc.status_code}: {exc.message}") from exc

        match response.stop_reason:
            case "end_turn" if response.parsed_output is not None:
                pass
            case "schema_enforcement_failed" | "end_turn":
                raise RetryableError(f"No usable output (stop_reason={response.stop_reason})")
            case "refusal":
                raise PermanentError("The model declined to process this document")
            case other:
                raise PermanentError(f"Unexpected stop_reason: {other}")

        u = response.usage
        usage = Usage(
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
        )
        return ExtractionResult(extraction=response.parsed_output, usage=usage, model=response.model)
