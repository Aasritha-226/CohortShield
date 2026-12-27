"""Strict readers for approved aggregate quality-summary fields."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


class QualitySummaryError(ValueError):
    """Required API aggregates are missing or malformed."""


@dataclass(frozen=True)
class SourceDisposition:
    source: str
    input: int
    accepted: int
    removed: int | None
    rejected: int | None
    known_duplicate_removed: int
    unclassified: int


@dataclass(frozen=True)
class DispositionSummary:
    rows: tuple[SourceDisposition, ...]
    complete: bool
    issue: str | None
    known_duplicate_total: int | None

    @property
    def input_total(self) -> int:
        return sum(row.input for row in self.rows)

    @property
    def accepted_total(self) -> int:
        return sum(row.accepted for row in self.rows)

    @property
    def removed_total(self) -> int | None:
        return sum(row.removed or 0 for row in self.rows) if self.complete else None

    @property
    def rejected_total(self) -> int | None:
        return sum(row.rejected or 0 for row in self.rows) if self.complete else None


@dataclass(frozen=True)
class FlagSummary:
    event_total: int | None
    unique_record_total: int | None
    known_legacy_event_total: int | None
    legacy_categories_complete: bool
    complete: bool
    issue: str | None


def _valid_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def optional_count(summary: Mapping[str, object], field: str) -> int | None:
    """Return a validated count, or None when the API omitted/malformed it."""
    value = summary.get(field)
    return value if _valid_count(value) else None


def optional_count_map(summary: Mapping[str, object], field: str) -> dict[str, int] | None:
    """Return a validated sparse count map, or None when it is unavailable."""
    raw = summary.get(field)
    if not isinstance(raw, dict):
        return None
    if any(not isinstance(key, str) or not _valid_count(value) for key, value in raw.items()):
        return None
    return dict(raw)


def summarize_flags(summary: Mapping[str, object]) -> FlagSummary:
    """Keep event and distinct-record counts separate; never invent missing totals."""
    events = optional_count_map(summary, "flag_events_by_source")
    unique = optional_count_map(summary, "flagged_records")
    event_total = sum(events.values()) if events is not None else None
    unique_total = sum(unique.values()) if unique is not None else None
    if events is not None and unique is not None:
        if any(unique.get(source, 0) > events.get(source, 0) for source in set(events) | set(unique)):
            return FlagSummary(None, None, None, False, False, "Flagged-record totals exceed flag-event totals.")
        return FlagSummary(event_total, unique_total, None, False, True, None)

    unit_rows = summary.get("incompatible_units_by_code")
    unit_total: int | None = None
    if isinstance(unit_rows, list) and all(
        isinstance(item, dict)
        and _valid_count(item.get("records"))
        and isinstance(item.get("code"), str)
        for item in unit_rows
    ):
        unit_total = sum(int(item["records"]) for item in unit_rows)
    reversed_intervals = optional_count(summary, "reversed_medication_intervals")
    categories = [value for value in (unit_total, reversed_intervals) if value is not None]
    known_total = sum(categories) if categories else None
    categories_complete = unit_total is not None and reversed_intervals is not None
    issue = "API response does not provide both flag-event and unique flagged-record aggregates."
    return FlagSummary(event_total, None, known_total, categories_complete, False, issue)


def summarize_dispositions(summary: Mapping[str, object]) -> DispositionSummary:
    """Reconcile input = accepted + removed + rejected without inventing zeros.

    If disposition detail is missing or inconsistent, retain the input and
    accepted aggregates and classify the remainder as unclassified.
    """
    input_raw = summary.get("input_records")
    accepted_raw = summary.get("accepted_records")
    if not isinstance(input_raw, dict) or not isinstance(accepted_raw, dict):
        raise QualitySummaryError("The API did not provide usable input and accepted record maps.")
    if any(not isinstance(source, str) or not _valid_count(count) for source, count in input_raw.items()):
        raise QualitySummaryError("The API input record map contains invalid values.")
    if any(not isinstance(source, str) or not _valid_count(count) for source, count in accepted_raw.items()):
        raise QualitySummaryError("The API accepted record map contains invalid values.")

    sources = set(input_raw)
    if not sources or sources != set(accepted_raw):
        raise QualitySummaryError("The API input and accepted record maps do not contain the same sources.")
    for source in sources:
        if accepted_raw[source] > input_raw[source]:
            raise QualitySummaryError("Accepted records exceed the input total for a source.")

    removed = optional_count_map(summary, "removed_records")
    rejected = optional_count_map(summary, "rejected_records")
    issue: str | None = None
    if "removed_records" not in summary or "rejected_records" not in summary:
        missing = [field for field in ("removed_records", "rejected_records") if field not in summary]
        issue = "API response is missing " + " and ".join(missing) + "."
    elif removed is None or rejected is None:
        issue = "API disposition fields are malformed."
    elif not set(removed).issubset(sources) or not set(rejected).issubset(sources):
        issue = "API disposition fields include unknown sources."
    elif any(
        int(accepted_raw[source]) + removed.get(source, 0) + rejected.get(source, 0) != int(input_raw[source])
        for source in sources
    ):
        issue = "API dispositions do not reconcile to input totals."

    known_duplicate_total = optional_count(summary, "duplicate_observations_removed")
    if known_duplicate_total is not None:
        observation_nonaccepted = (
            int(input_raw.get("observations.csv", 0)) - int(accepted_raw.get("observations.csv", 0))
            if "observations.csv" in sources else 0
        )
        if known_duplicate_total > observation_nonaccepted:
            issue = "Reported duplicate removals exceed nonaccepted observations."
            known_duplicate_total = None
    known_duplicate_value = known_duplicate_total or 0
    known_duplicate_by_source = {
        source: known_duplicate_value if source == "observations.csv" else 0
        for source in sources
    }
    complete = issue is None
    rows: list[SourceDisposition] = []
    for source in sorted(sources):
        input_count = int(input_raw[source])
        accepted_count = int(accepted_raw[source])
        nonaccepted = input_count - accepted_count
        known_duplicate = known_duplicate_by_source.get(source, 0)
        if complete:
            remaining = 0
        else:
            remaining = max(0, nonaccepted - known_duplicate)
        rows.append(SourceDisposition(
            source=source,
            input=input_count,
            accepted=accepted_count,
            removed=removed.get(source, 0) if complete and removed is not None else None,
            rejected=rejected.get(source, 0) if complete and rejected is not None else None,
            known_duplicate_removed=known_duplicate,
            unclassified=remaining,
        ))
    return DispositionSummary(tuple(rows), complete, issue, known_duplicate_total)
