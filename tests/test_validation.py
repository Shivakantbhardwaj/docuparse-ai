from docuparse.schemas import DocumentType, FieldConfidence, LineItem, Status
from docuparse.validation import assess


def test_consistent_confident_invoice_is_completed(invoice):
    result = assess(invoice, threshold=0.8)
    assert result.issues == []
    assert result.score == 0.95
    assert result.status == Status.COMPLETED


def test_total_mismatch_is_flagged_for_review(invoice):
    result = assess(invoice.model_copy(update={"total": 1600}), threshold=0.8)
    assert result.issues == ["Subtotal + tax = 1475.00 but total is 1600.00"]
    assert result.status == Status.NEEDS_REVIEW


def test_line_item_and_subtotal_mismatches_are_each_reported(invoice):
    items = [LineItem(description="Paper ream", quantity=2, unit_price=500, amount=900), invoice.line_items[1]]
    result = assess(invoice.model_copy(update={"line_items": items}), threshold=0.8)
    assert len(result.issues) == 2
    assert result.score == round(0.95 - 0.5, 3)


def test_small_rounding_differences_are_tolerated(invoice):
    assert assess(invoice.model_copy(update={"total": 1475.04})).issues == []


def test_low_model_confidence_alone_triggers_review(invoice):
    shaky = FieldConfidence(vendor_name=0.9, document_number=0.9, document_date=0.9, total=0.4)
    result = assess(invoice.model_copy(update={"confidence": shaky}), threshold=0.8)
    assert result.issues == []
    assert result.status == Status.NEEDS_REVIEW


def test_missing_fields_and_non_invoices_are_reported(invoice):
    other = invoice.model_copy(update={"document_type": DocumentType.OTHER, "total": None, "vendor_name": None})
    issues = assess(other).issues
    assert "Not recognised as an invoice or receipt" in issues
    assert "Total is missing" in issues
    assert "Vendor name is missing" in issues
    assert assess(other).score == round(0.95 - 3 * 0.25, 3)
