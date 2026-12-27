"""CSV schema, row shape, date, identifier, and number validation."""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator


EXPECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "patients.csv": (
        "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST", "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS", "CITY", "STATE", "COUNTY", "ZIP", "LAT", "LON", "HEALTHCARE_EXPENSES", "HEALTHCARE_COVERAGE",
    ),
    "conditions.csv": ("START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"),
    "medications.csv": ("START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION"),
    "observations.csv": ("DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"),
}

_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:$|[T ].+)$")
_EXTRA_FIELD = "__cohortshield_extra_fields__"


def preflight(data_dir: Path) -> dict[str, tuple[str, ...]]:
    """Check all four required files and required header columns before building."""
    headers: dict[str, tuple[str, ...]] = {}
    for filename, expected in EXPECTED_COLUMNS.items():
        path = data_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Required input file is missing: {filename}")
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                header = next(csv.reader(stream), None)
        except (OSError, UnicodeError, csv.Error) as exc:
            raise ValueError(f"Unable to read the header in {filename}.") from exc
        if not header:
            raise ValueError(f"Input file is empty or has no header: {filename}")
        normalized = tuple(value.strip() for value in header)
        missing = [column for column in expected if column not in normalized]
        if missing:
            raise ValueError(f"Input schema is missing required columns in {filename}: {', '.join(missing)}")
        extra = [column for column in normalized if column not in expected]
        if extra:
            raise ValueError(f"Input schema has unexpected columns in {filename}: {', '.join(extra)}")
        if len(set(normalized)) != len(normalized):
            raise ValueError(f"Input schema has duplicate column names in {filename}.")
        headers[filename] = normalized
    return headers


def read_records(path: Path, required_headers: tuple[str, ...]) -> Iterator[tuple[int, dict[str, str] | None, str | None]]:
    """Stream CSV rows, yielding line number and either a mapping or safe error code."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, restkey=_EXTRA_FIELD, restval=None)
        names = tuple((name or "").strip() for name in (reader.fieldnames or []))
        if any(column not in names for column in required_headers):
            raise ValueError(f"Input schema changed while reading {path.name}.")
        for line_number, row in enumerate(reader, start=2):
            if _EXTRA_FIELD in row or any(value is None for key, value in row.items() if key != _EXTRA_FIELD):
                yield line_number, None, "MALFORMED_ROW_WIDTH"
                continue
            cleaned = {str(key).strip(): str(value) for key, value in row.items() if key != _EXTRA_FIELD}
            yield line_number, cleaned, None


def parse_calendar_date(value: str | None) -> date | None:
    """Strictly parse ISO date/timestamp but retain its written calendar date.

    Timestamp timezone offsets are validated but never applied to the date.
    """
    text = (value or "").strip()
    if not text:
        return None
    match = _DATE_PREFIX.fullmatch(text)
    if match is None:
        raise ValueError("invalid ISO date or timestamp")
    date_text = match.group(1)
    try:
        calendar_day = date.fromisoformat(date_text)
    except ValueError as exc:
        raise ValueError("invalid calendar date") from exc
    if len(text) > 10:
        timestamp = text[10:]
        if timestamp.startswith(" "):
            timestamp = "T" + timestamp[1:]
        try:
            datetime.fromisoformat(date_text + timestamp.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid ISO timestamp") from exc
    return calendar_day


def parse_decimal(value: str | None) -> Decimal | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("not a numeric value") from exc
    if not number.is_finite():
        raise ValueError("numeric value is not finite")
    if number.adjusted() > 25 or number.as_tuple().exponent < -12:
        raise ValueError("numeric value is outside supported precision")
    return number


def validate_patient_identifier(value: str | None) -> str:
    identifier = (value or "").strip()
    if not identifier:
        raise ValueError("missing patient identifier")
    if len(identifier) > 512:
        raise ValueError("patient identifier exceeds the supported length")
    return identifier

