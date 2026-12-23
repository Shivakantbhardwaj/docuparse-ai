"""Checks an extraction against itself and turns it into a confidence score and review decision."""

from dataclasses import dataclass

from .config import settings
from .schemas import DocumentType, Extraction, Status

# Allow rounding differences of up to 1% (min 0.05) when cross-checking totals.
TOLERANCE_RATIO = 0.01
TOLERANCE_MIN = 0.05
ISSUE_PENALTY = 0.25


@dataclass(frozen=True)
class Assessment:
    score: float
    issues: list[str]
    status: Status


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(TOLERANCE_MIN, TOLERANCE_RATIO * max(abs(a), abs(b)))


def find_issues(x: Extraction) -> list[str]:
    issues: list[str] = []
    if x.document_type == DocumentType.OTHER:
        issues.append("Not recognised as an invoice or receipt")
    if x.total is None:
        issues.append("Total is missing")
    if x.vendor_name is None:
        issues.append("Vendor name is missing")
    if x.document_date is None:
        issues.append("Date is missing")

    amounts = [item.amount for item in x.line_items]
    if amounts and None not in amounts and x.subtotal is not None and not _close(sum(amounts), x.subtotal):
        issues.append(f"Line items sum to {sum(amounts):.2f} but subtotal is {x.subtotal:.2f}")
    for item in x.line_items:
        complete = None not in (item.quantity, item.unit_price, item.amount)
        if complete and not _close(item.quantity * item.unit_price, item.amount):
            issues.append(f"'{item.description}': {item.quantity} x {item.unit_price} != {item.amount}")
    if None not in (x.subtotal, x.tax, x.total) and not _close(x.subtotal + x.tax, x.total):
        issues.append(f"Subtotal + tax = {x.subtotal + x.tax:.2f} but total is {x.total:.2f}")
    return issues


def assess(x: Extraction, threshold: float = settings.review_threshold) -> Assessment:
    """Score = the weakest field confidence, minus a penalty per failed check."""
    c = x.confidence
    issues = find_issues(x)
    base = min(c.vendor_name, c.document_number, c.document_date, c.total)
    score = round(max(0.0, base - ISSUE_PENALTY * len(issues)), 3)
    status = Status.COMPLETED if score >= threshold and not issues else Status.NEEDS_REVIEW
    return Assessment(score=score, issues=issues, status=status)
