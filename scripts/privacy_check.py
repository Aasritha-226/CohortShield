"""Scan derived artifacts for exact source identifiers without printing them."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import duckdb

PATIENT_DIRECT_COLUMNS = (
    "Id", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST", "SUFFIX",
    "MAIDEN", "ADDRESS", "CITY", "COUNTY", "ZIP", "BIRTHPLACE", "LAT", "LON",
)
REPORT_NAMES = ("README.md", "DATA_ANALYSIS.md", "AI_LOG.md")


def source_literals(data_dir: Path) -> tuple[set[str], set[bytes]]:
    patient_ids: set[str] = set()
    literals: set[bytes] = set()
    with (data_dir / "patients.csv").open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        for row in reader:
            patient_id = (row.get("Id") or "").strip()
            if patient_id:
                patient_ids.add(patient_id)
            for column in PATIENT_DIRECT_COLUMNS:
                value = (row.get(column) or "").strip()
                if len(value) >= 8:
                    literals.add(value.encode("utf-8"))
    return patient_ids, literals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--outputs", type=Path, default=Path("output"))
    parser.add_argument("--key-file", type=Path, default=Path(".cohortshield.key"))
    args = parser.parse_args()
    patient_ids, literals = source_literals(args.data)
    patient_id_bytes = {value.encode("utf-8") for value in patient_ids}
    report_paths = {Path(name).resolve() for name in REPORT_NAMES if Path(name).is_file()}
    artifacts = [path for path in args.outputs.rglob("*") if path.is_file()]
    artifacts += [Path(name) for name in REPORT_NAMES if Path(name).is_file()]
    key = args.key_file.read_bytes().strip() if args.key_file.is_file() else b""
    match_count = 0
    key_match_count = 0
    temporary_artifact_count = 0
    for artifact in artifacts:
        if artifact.suffix.lower() in {".csv", ".json", ".md"}:
            content = artifact.read_bytes()
            checked = literals if artifact.resolve() in report_paths else patient_id_bytes
            match_count += sum(1 for literal in checked if literal in content)
            if key and key in content:
                key_match_count += 1
        elif artifact.suffix.lower() == ".duckdb":
            connection = duckdb.connect(str(artifact), read_only=True)
            try:
                tables = {row[0] for row in connection.execute("SHOW TABLES").fetchall()}
                expected_patient_columns = {"patient_id", "birth_date"}
                actual_patient_columns = {row[1] for row in connection.execute("PRAGMA table_info('patients')").fetchall()} if "patients" in tables else set()
                if actual_patient_columns != expected_patient_columns:
                    match_count += 1
                if patient_ids:
                    stored_ids = {row[0] for row in connection.execute("SELECT patient_id FROM patients").fetchall()}
                    match_count += len(stored_ids & patient_ids)
                    if any(not (value.startswith("pt_") and len(value) == 67) for value in stored_ids):
                        match_count += 1
                audit_columns = {row[1] for row in connection.execute("PRAGMA table_info('audit_events')").fetchall()} if "audit_events" in tables else set()
                if audit_columns != {"source_file", "safe_row_reference", "rule_id", "action", "reason"}:
                    match_count += 1
            finally:
                connection.close()
            if key and artifact.stat().st_size:
                with artifact.open("rb") as stream:
                    while block := stream.read(1024 * 1024):
                        if key in block:
                            key_match_count += 1
                            break
        if artifact.name.endswith((".tmp", ".wal", ".shm")):
            temporary_artifact_count += 1
    print(f"source_patient_ids_checked={len(patient_ids)}")
    print(f"long_direct_identifier_literals_checked={len(literals)}")
    print(f"derived_and_report_artifacts_checked={len(artifacts)}")
    print(f"exact_identifier_literal_matches={match_count}")
    print(f"key_artifact_matches={key_match_count}")
    print(f"temporary_database_artifacts_present={temporary_artifact_count}")
    return 1 if match_count or key_match_count or temporary_artifact_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
