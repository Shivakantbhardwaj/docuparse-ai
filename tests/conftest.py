from datetime import date

import pytest

from docuparse.schemas import DocumentType, Extraction, FieldConfidence, LineItem


@pytest.fixture
def invoice() -> Extraction:
    """A consistent invoice: 2 x 500 + 1 x 250 = 1250, + 225 tax = 1475."""
    return Extraction(
        document_type=DocumentType.INVOICE,
        vendor_name="Northwind Supplies",
        document_number="INV-1042",
        document_date=date(2026, 11, 3),
        currency="INR",
        line_items=[
            LineItem(description="Paper ream", quantity=2, unit_price=500, amount=1000),
            LineItem(description="Toner", quantity=1, unit_price=250, amount=250),
        ],
        subtotal=1250,
        tax=225,
        total=1475,
        confidence=FieldConfidence(vendor_name=0.98, document_number=0.95, document_date=0.97, total=0.99),
    )
