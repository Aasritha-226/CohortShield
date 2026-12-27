"""Privacy-safe row audit events and aggregate disposition counts."""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .privacy import safe_row_reference


@dataclass
class AuditRecorder:
    key: bytes
    events: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    by_rule: Counter[str] = field(default_factory=Counter)
    by_file: Counter[str] = field(default_factory=Counter)
    flags_by_rule: Counter[str] = field(default_factory=Counter)
    duplicates_removed: Counter[str] = field(default_factory=Counter)

    def add(self, source_file: str, row_number: int, rule_id: str, action: str, reason: str) -> None:
        row_ref = safe_row_reference(source_file, row_number, self.key)
        self.events.append((source_file, row_ref, rule_id, action, reason))
        self.by_rule[rule_id] += 1
        self.by_file[source_file] += 1
        if action == "flagged":
            self.flags_by_rule[rule_id] += 1
        if action == "removed" and rule_id.startswith("DUPLICATE_"):
            self.duplicates_removed[source_file] += 1

    def write_csv(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("source_file", "safe_row_reference", "rule_id", "action", "reason"))
            writer.writerows(self.events)

