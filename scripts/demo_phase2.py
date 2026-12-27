"""Reproducible, synthetic-only Phase 2 API and bad-input demonstration."""

from __future__ import annotations

import csv
import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from cohortshield.api import create_app
from cohortshield.config import BuildConfig
from cohortshield.ingestion import build_pipeline
from cohortshield.validation import EXPECTED_COLUMNS


DEMO_KEY = b"cohortshield-synthetic-demo-key-32-bytes-min"


def row(filename: str, **values: str) -> dict[str, str]:
    item = {column: "" for column in EXPECTED_COLUMNS[filename]}
    item.update(values)
    return item


def write_synthetic_data(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    records = {name: [] for name in EXPECTED_COLUMNS}
    for index in range(30):
        patient = f"DEMO_SYNTH_{index}"
        birth = "2002-01-01" if index == 0 else "2002-01-02" if index == 1 else "1990-01-01"
        records["patients.csv"].append(row("patients.csv", Id=patient, BIRTHDATE=birth))
        diagnosis = "44054006" if index < 20 else "70004"
        description = "Diabetes" if index < 20 else "Synthetic comparison group"
        records["conditions.csv"].append(row("conditions.csv", START="2020-01-02", PATIENT=patient, CODE=diagnosis, DESCRIPTION=description))
        if index < 12:
            records["conditions.csv"].append(row("conditions.csv", START="2020-01-02", PATIENT=patient, CODE="70001", DESCRIPTION="Synthetic attack cohort A"))
        if index < 5:
            records["conditions.csv"].append(row("conditions.csv", START="2020-01-02", PATIENT=patient, CODE="70003", DESCRIPTION="Synthetic small group"))
        records["medications.csv"].append(row(
            "medications.csv", START="2020-01-01", PATIENT=patient, CODE="999001",
            DESCRIPTION="Metformin hydrochloride 500 MG Oral Tablet",
        ))
        observation_date = "2020-01-01" if index == 1 else "2020-01-02"
        value = "5.7" if index == 0 else "6.1"
        records["observations.csv"].append(row(
            "observations.csv", DATE=observation_date, PATIENT=patient, CODE="4548-4",
            DESCRIPTION="Hemoglobin A1c/Hemoglobin.total in Blood", VALUE=value, UNITS="%", TYPE="numeric",
        ))

    # Deliberately bad inputs: impossible dates, unknown patient, incompatible unit,
    # exact duplicate observation, and a reversed medication interval.
    records["conditions.csv"].append(row(
        "conditions.csv", START="2020-02-30", PATIENT="DEMO_SYNTH_25", CODE="70005", DESCRIPTION="Synthetic bad date"
    ))
    records["conditions.csv"].append(row(
        "conditions.csv", START="2020-02-01", PATIENT="DEMO_UNKNOWN", CODE="70005", DESCRIPTION="Synthetic unknown patient"
    ))
    records["observations.csv"].append(row(
        "observations.csv", DATE="2020-01-03", PATIENT="DEMO_SYNTH_26", CODE="4548-4",
        DESCRIPTION="Hemoglobin A1c/Hemoglobin.total in Blood", VALUE="6.0", UNITS="mmol/mol", TYPE="numeric",
    ))
    records["observations.csv"].append(records["observations.csv"][2].copy())
    records["medications.csv"].append(row(
        "medications.csv", START="2020-01-01", STOP="2019-12-31", PATIENT="DEMO_SYNTH_29",
        CODE="999001", DESCRIPTION="Metformin hydrochloride 500 MG Oral Tablet",
    ))

    for filename, items in records.items():
        with (folder / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader()
            writer.writerows(items)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cohortshield-demo-") as temporary:
        root = Path(temporary)
        source = root / "synthetic-data"
        output = root / "synthetic-output"
        write_synthetic_data(source)
        summary = build_pipeline(BuildConfig(source, output), supplied_key=DEMO_KEY)
        print("SYNTHETIC DEMO DATA ONLY")
        print("Bad input dispositions:", json.dumps(summary["audit_events_by_rule"], sort_keys=True))

        client = TestClient(create_app(
            output / "cohortshield.duckdb", output / "release-history.sqlite3",
            supplied_key=DEMO_KEY, version="synthetic-demo-v1",
        ))
        reference = client.post("/research/reference")
        flexible = client.post("/research/query", json={
            "diagnosis_codes": ["44054006"],
            "medication_names": ["metformin"],
            "labs": [{"code": "4548-4", "operator": "gt", "value": 5.7, "unit": "%"}],
            "temporal": {"medication_name": "metformin", "lab_code": "4548-4", "relationship": "after"},
            "first_medication_age": {"medication_name": "metformin", "minimum_age": 18},
        })
        print("Synthetic compulsory-rule endpoint:", reference.status_code, reference.json())
        print("Synthetic flexible query:", flexible.status_code, flexible.json())

        small = client.post("/research/query", json={"diagnosis_codes": ["70003"]})
        print("Synthetic small cohort attack:", small.status_code, small.json())

        attack_client = TestClient(create_app(
            output / "cohortshield.duckdb", output / "attack-history.sqlite3",
            supplied_key=DEMO_KEY, version="synthetic-demo-v1",
        ))
        base = attack_client.post("/research/query", json={"diagnosis_codes": ["44054006"]})
        differencing = attack_client.post("/research/query", json={"diagnosis_codes": ["70001"]})
        print("Synthetic differencing base:", base.status_code, base.json())
        print("Synthetic differencing attempt:", differencing.status_code, differencing.json())

        malicious = client.post("/research/query", json={"sql": "SELECT * FROM patients"})
        print("Synthetic arbitrary-SQL attempt:", malicious.status_code, malicious.json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
