from types import SimpleNamespace

import anthropic
import httpx
import pytest

from docuparse.extractor import ClaudeExtractor, PermanentError, RetryableError, Usage, document_block


def response(stop_reason, parsed=None):
    usage = SimpleNamespace(
        input_tokens=1000, output_tokens=200, cache_creation_input_tokens=None, cache_read_input_tokens=None
    )
    return SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed, usage=usage, model="claude-opus-5-6")


class FakeClient:
    """Stands in for AsyncAnthropic: records the request and returns or raises what it was given."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self.parse))

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def api_error(cls, status):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("error", response=httpx.Response(status, request=request), body=None)


async def test_returns_parsed_extraction_with_usage_and_sends_the_pdf(invoice):
    client = FakeClient(response("end_turn", invoice))
    result = await ClaudeExtractor(client).extract(b"%PDF-1.7 ...", "application/pdf")

    assert result.extraction == invoice
    assert result.usage == Usage(input_tokens=1000, output_tokens=200)
    assert result.usage.cost_usd == pytest.approx(0.008)
    request = client.calls[0]
    assert request["fallbacks"] == "default"
    assert request["messages"][0]["content"][0]["type"] == "document"


@pytest.mark.parametrize("stop_reason", ["schema_enforcement_failed", "end_turn"])
async def test_unusable_output_is_retryable(stop_reason):
    with pytest.raises(RetryableError):
        await ClaudeExtractor(FakeClient(response(stop_reason))).extract(b"\x89PNG", "image/png")


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
async def test_refusals_and_truncation_are_permanent(stop_reason):
    with pytest.raises(PermanentError):
        await ClaudeExtractor(FakeClient(response(stop_reason))).extract(b"\x89PNG", "image/png")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (api_error(anthropic.RateLimitError, 429), RetryableError),
        (api_error(anthropic.InternalServerError, 500), RetryableError),
        (api_error(anthropic.BadRequestError, 400), PermanentError),
    ],
)
async def test_api_errors_are_classified(error, expected):
    with pytest.raises(expected):
        await ClaudeExtractor(FakeClient(error)).extract(b"\x89PNG", "image/png")


def test_images_become_image_blocks_and_other_types_are_rejected():
    assert document_block(b"x", "image/jpeg")["type"] == "image"
    with pytest.raises(PermanentError):
        document_block(b"x", "text/html")
