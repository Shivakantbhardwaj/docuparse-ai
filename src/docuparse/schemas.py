"""Schemas for what the model extracts and what the API returns."""

from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class DocumentType(StrEnum):
    INVOICE = "invoice"
    RECEIPT = "receipt"
    OTHER = "other"


class LineItem(BaseModel):
    description: str
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None


class FieldConfidence(BaseModel):
    """The model's own 0-1 confidence that each key field was read correctly."""

    vendor_name: float = Field(ge=0, le=1)
    document_number: float = Field(ge=0, le=1)
    document_date: float = Field(ge=0, le=1)
    total: float = Field(ge=0, le=1)


class Extraction(BaseModel):
    """Structured output the model must return. Missing values are null, never guessed."""

    document_type: DocumentType
    vendor_name: str | None = Field(description="Seller or merchant name as printed")
    document_number: str | None = Field(description="Invoice or receipt number")
    document_date: date | None = Field(description="Issue date")
    currency: str | None = Field(description="ISO 4217 code, e.g. INR, USD")
    line_items: list[LineItem]
    subtotal: float | None
    tax: float | None
    total: float | None
    confidence: FieldConfidence


class Status(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class DocumentOut(BaseModel):
    id: UUID
    filename: str
    status: Status
    attempts: int
    extraction: Extraction | None = None
    confidence_score: float | None = None
    issues: list[str] = []
    error: str | None = None
    created_at: datetime
    updated_at: datetime
