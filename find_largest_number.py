import argparse
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pdfplumber


logging.getLogger("pdfminer").setLevel(logging.ERROR)


NUMBER_PATTERN = re.compile(
    r"""
    (?<![\w.])
    (?:
        \([-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)
        |
        [-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?
    )
    (?![\w.])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True)
class NumberCandidate:
    raw_text: str
    raw_value: float
    adjusted_value: float
    multiplier: int
    page_number: int
    context: str
    source: str


@dataclass(frozen=True)
class AnalysisResult:
    largest_raw: NumberCandidate | None
    largest_adjusted: NumberCandidate | None
    candidates: list[NumberCandidate]


def find_numeric_candidates(text: str) -> Iterable[re.Match[str]]:
    """Find number-like substrings in extracted PDF text."""
    return NUMBER_PATTERN.finditer(text)


def parse_number(raw_text: str) -> float:
    """Convert matched number text into a Python number."""
    cleaned = raw_text.strip("()").replace(",", "")
    value = float(cleaned)
    return abs(value)


def get_context(text: str, match: re.Match[str], window: int = 160) -> str:
    """Return nearby text around a number match."""
    start = max(match.start() - window, 0)
    end = min(match.end() + window, len(text))
    return " ".join(text[start:end].split())


def is_table_multiplier_context(context: str) -> bool:
    """Return whether text looks like a table-level unit label."""
    context = context.lower()
    return bool(
        re.search(
            r"(?:dollars|\$)\s+in\s+(?:thousands?|millions?|billions?|trillions?)",
            context,
        )
    )


def detect_multiplier(context: str) -> int:
    """Infer whether nearby text indicates values are scaled."""
    context = context.lower()

    if is_table_multiplier_context(context):
        return 1
    if "trillion" in context:
        return 1_000_000_000_000
    if "billion" in context:
        return 1_000_000_000
    if "million" in context:
        return 1_000_000
    if "thousand" in context:
        return 1_000

    return 1


def detect_table_multiplier(context: str) -> int:
    """Infer whether table text indicates values are scaled."""
    context = context.lower()

    if re.search(r"(?:dollars|\$)?\s*in\s+trillions?", context):
        return 1_000_000_000_000
    if re.search(r"(?:dollars|\$)?\s*in\s+billions?", context):
        return 1_000_000_000
    if re.search(r"(?:dollars|\$)?\s*in\s+millions?", context):
        return 1_000_000
    if re.search(r"(?:dollars|\$)?\s*in\s+thousands?", context):
        return 1_000

    return 1


def is_likely_year(raw_text: str, raw_value: float) -> bool:
    """Return whether a number looks like a calendar/fiscal year."""
    return (
        raw_text.isdigit()
        and "." not in raw_text
        and "," not in raw_text
        and 1700 <= raw_value <= 2400
    )


def is_unformatted_integer(raw_text: str) -> bool:
    """Return whether text is a plain integer without commas or decimals."""
    return raw_text.strip("()").lstrip("+-").isdigit()


def is_likely_table_code(raw_text: str, raw_value: float) -> bool:
    """Return whether a table number looks more like an identifier than a value."""
    return is_unformatted_integer(raw_text) and (
        is_likely_year(raw_text, raw_value) or raw_value >= 1_000
    )


def is_percentage_match(text: str, match: re.Match[str]) -> bool:
    """Return whether a numeric match is followed by a percent sign."""
    index = match.end()
    while index < len(text) and text[index].isspace():
        index += 1
    return index < len(text) and text[index] == "%"


def is_table_like_line(line: str) -> bool:
    """Return whether a line looks like a table data row."""
    matches = [
        match
        for match in find_numeric_candidates(line)
        if not is_percentage_match(line, match)
    ]
    decimal_or_comma_numbers = [
        match for match in matches if "." in match.group() or "," in match.group()
    ]
    return len(matches) >= 3 and len(decimal_or_comma_numbers) >= 2


def table_to_text(table: list[list[str | None]]) -> str:
    """Flatten a pdfplumber table into searchable text."""
    cells: list[str] = []

    for row in table:
        for cell in row:
            if cell:
                cells.append(" ".join(cell.split()))

    return " ".join(cells)


def build_candidate(
    raw_text: str,
    raw_value: float,
    multiplier: int,
    page_number: int,
    context: str,
    source: str,
) -> NumberCandidate:
    """Create a NumberCandidate from parsed values."""
    return NumberCandidate(
        raw_text=raw_text,
        raw_value=raw_value,
        adjusted_value=raw_value * multiplier,
        multiplier=multiplier,
        page_number=page_number,
        context=context,
        source=source,
    )


def find_text_candidates(text: str, page_number: int) -> Iterable[NumberCandidate]:
    """Find number candidates in regular page text."""
    for match in find_numeric_candidates(text):
        raw_text = match.group()
        raw_value = parse_number(raw_text)
        context = get_context(text, match)
        multiplier = detect_multiplier(context)

        if multiplier != 1 and is_likely_year(raw_text, raw_value):
            multiplier = 1

        yield build_candidate(
            raw_text=raw_text,
            raw_value=raw_value,
            multiplier=multiplier,
            page_number=page_number,
            context=context,
            source="text",
        )


def find_table_candidates(
    page: pdfplumber.page.Page,
    page_number: int,
) -> Iterable[NumberCandidate]:
    """Find number candidates inside extracted tables."""
    for table in page.find_tables():
        table_text = table_to_text(table.extract())
        x0, top, x1, bottom = table.bbox
        header_text = page.crop((0, 0, page.width, top)).extract_text() or ""
        table_context = f"{header_text} {table_text}"
        table_multiplier = detect_table_multiplier(table_context)

        for match in find_numeric_candidates(table_text):
            raw_text = match.group()
            raw_value = parse_number(raw_text)

            if table_multiplier != 1 and is_likely_table_code(raw_text, raw_value):
                continue

            context = get_context(table_text, match)
            local_multiplier = detect_multiplier(context)
            multiplier = local_multiplier if local_multiplier != 1 else table_multiplier

            if multiplier != 1 and is_likely_year(raw_text, raw_value):
                multiplier = 1

            yield build_candidate(
                raw_text=raw_text,
                raw_value=raw_value,
                multiplier=multiplier,
                page_number=page_number,
                context=context,
                source="table",
            )


def find_table_text_candidates(text: str, page_number: int) -> Iterable[NumberCandidate]:
    """Find table-like rows in extracted text when PDF table detection misses them."""
    table_multiplier = detect_table_multiplier(text)

    if table_multiplier == 1:
        return

    unit_label_seen = False

    for line in text.splitlines():
        if detect_table_multiplier(line) != 1:
            unit_label_seen = True
            continue

        if not unit_label_seen or not is_table_like_line(line):
            continue

        for match in find_numeric_candidates(line):
            if is_percentage_match(line, match):
                continue

            raw_text = match.group()
            raw_value = parse_number(raw_text)

            if is_likely_table_code(raw_text, raw_value):
                continue

            context = " ".join(line.split())

            yield build_candidate(
                raw_text=raw_text,
                raw_value=raw_value,
                multiplier=table_multiplier,
                page_number=page_number,
                context=context,
                source="table text",
            )


def analyze_pdf(pdf_path: Path) -> AnalysisResult:
    """Find the largest raw and context-adjusted numbers in a PDF."""
    candidates: list[NumberCandidate] = []

    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            text = page.extract_text(layout=True) or ""

            candidates.extend(find_text_candidates(text, page_number))
            candidates.extend(find_table_candidates(page, page_number))
            candidates.extend(find_table_text_candidates(text, page_number))

    if not candidates:
        return AnalysisResult(
            largest_raw=None,
            largest_adjusted=None,
            candidates=[],
        )

    return AnalysisResult(
        largest_raw=max(candidates, key=lambda candidate: candidate.raw_value),
        largest_adjusted=max(candidates, key=lambda candidate: candidate.adjusted_value),
        candidates=candidates,
    )


def print_candidate(label: str, candidate: NumberCandidate | None) -> None:
    """Print a result in a readable format."""
    print(f"{label}:")

    if candidate is None:
        print("  No number found.")
        return

    print(f"  value: {candidate.adjusted_value:,.2f}")
    print(f"  raw text: {candidate.raw_text}")
    print(f"  raw value: {candidate.raw_value:,.2f}")
    print(f"  multiplier: {candidate.multiplier:,}")
    print(f"  page: {candidate.page_number}")
    print(f"  source: {candidate.source}")
    print(f"  context: {candidate.context}")


def print_page_candidates(
    candidates: list[NumberCandidate],
    page_number: int,
    limit: int = 10,
) -> None:
    """Print the largest adjusted candidates found on one page."""
    page_candidates = [
        candidate for candidate in candidates if candidate.page_number == page_number
    ]

    print(f"Top {limit} adjusted candidates on page {page_number}")
    print("=" * 48)

    if not page_candidates:
        print("No numbers found.")
        return

    sorted_candidates = sorted(
        page_candidates,
        key=lambda candidate: candidate.adjusted_value,
        reverse=True,
    )

    for index, candidate in enumerate(sorted_candidates[:limit], start=1):
        context = candidate.context
        if len(context) > 240:
            context = f"{context[:237]}..."

        print(f"{index}. adjusted value: {candidate.adjusted_value:,.2f}")
        print(f"   raw text:       {candidate.raw_text}")
        print(f"   raw value:      {candidate.raw_value:,.2f}")
        print(f"   multiplier:     {candidate.multiplier:,}")
        print(f"   source:         {candidate.source}")
        print(f"   context:        {context}")
        print()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find the largest raw and context-adjusted numbers in a PDF."
    )
    parser.add_argument("pdf_path", type=Path, help="Path to the PDF to analyze.")
    parser.add_argument(
        "--page-number",
        type=int,
        help="Print the top adjusted candidates found on a specific page.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Number of page candidates to print when --page-number is provided.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = analyze_pdf(args.pdf_path)

    if args.page_number is not None:
        print_page_candidates(result.candidates, args.page_number, args.limit)
        print()

    print_candidate("Largest raw number", result.largest_raw)
    print()
    print_candidate("Largest adjusted number", result.largest_adjusted)


if __name__ == "__main__":
    main()
