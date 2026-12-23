"""Field-level accuracy of the extractor on the labelled samples.

Calls the real model, so each run costs money (printed at the end). No database or queue needed.
Run: uv run python eval/run_eval.py
"""

import asyncio
import json
import time
from pathlib import Path

from docuparse.api import sniff_media_type
from docuparse.extractor import ClaudeExtractor
from docuparse.validation import assess

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["vendor_name", "document_number", "document_date", "currency", "line_items", "total", "status"]


def score_case(expected: dict, got: dict) -> dict[str, bool]:
    return {
        "vendor_name": expected["vendor_name"].lower() in (got["vendor_name"] or "").lower(),
        "document_number": expected["document_number"] in (got["document_number"] or ""),
        "document_date": expected["document_date"] == got["document_date"],
        "currency": expected["currency"] == got["currency"],
        "line_items": expected["line_items"] == got["line_items"],
        "total": got["total"] is not None and abs(expected["total"] - got["total"]) < 0.01,
        "status": expected["status"] == got["status"],
    }


async def main() -> None:
    extractor = ClaudeExtractor()
    cases = json.loads((ROOT / "eval/expected.json").read_text())
    correct = dict.fromkeys(FIELDS, 0)
    total_cost = 0.0

    for case in cases:
        content = (ROOT / "samples" / case["file"]).read_bytes()
        started = time.perf_counter()
        result = await extractor.extract(content, sniff_media_type(content))
        elapsed = time.perf_counter() - started
        x = result.extraction
        verdict = assess(x)
        got = {
            "vendor_name": x.vendor_name,
            "document_number": x.document_number,
            "document_date": x.document_date.isoformat() if x.document_date else None,
            "currency": x.currency,
            "line_items": len(x.line_items),
            "total": x.total,
            "status": verdict.status.value,
        }
        checks = score_case(case, got)
        for field, ok in checks.items():
            correct[field] += ok
        total_cost += result.usage.cost_usd
        misses = [f"{f}: expected {case[f]!r}, got {got[f]!r}" for f, ok in checks.items() if not ok]
        print(f"{'PASS' if not misses else 'FAIL'}  {case['file']}  ({elapsed:.1f}s, score {verdict.score})")
        for miss in misses:
            print(f"      {miss}")

    print("\nField accuracy:")
    for field in FIELDS:
        print(f"  {field:<16} {correct[field]}/{len(cases)}")
    print(f"Total cost: ${total_cost:.4f}")


if __name__ == "__main__":
    asyncio.run(main())
