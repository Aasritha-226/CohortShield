from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from cohortshield.api import _safe_quality_summary, create_app
from cohortshield.api_models import QualitySummaryResponse
from cohortshield.config import BuildConfig
from cohortshield.ingestion import build_pipeline
from cohortshield.privacy_firewall import PrivacyBlocked, PrivacyFirewall
from cohortshield.query_engine import (
    AgeCriterion, CohortQuery, FirstMedicationAgeCriterion, LabCriterion,
    TemporalCriterion, cohort_patient_ids,
)
from cohortshield.validation import EXPECTED_COLUMNS


KEY = b"phase-two-synthetic-key-at-least-32-bytes"


def _row(columns: tuple[str, ...], **values: str) -> dict[str, str]:
    row = {column: "" for column in columns}
    row.update(values)
    return row


def make_dataset(folder: Path, count: int = 30) -> dict[str, list[dict[str, str]]]:
    folder.mkdir(parents=True, exist_ok=True)
    rows = {name: [] for name in EXPECTED_COLUMNS}
    for i in range(count):
        patient = f"PHASE2_SYNTH_{i}"
        birth = "2002-01-01" if i == 0 else "2002-01-02" if i == 1 else "1990-01-01"
        rows["patients.csv"].append(_row(EXPECTED_COLUMNS["patients.csv"], Id=patient, BIRTHDATE=birth))
        if i < 20:
            rows["conditions.csv"].append(_row(EXPECTED_COLUMNS["conditions.csv"], START="2020-01-02", PATIENT=patient, CODE="44054006", DESCRIPTION="Diabetes"))
        if i < 12:
            rows["conditions.csv"].append(_row(EXPECTED_COLUMNS["conditions.csv"], START="2020-01-02", PATIENT=patient, CODE="70001", DESCRIPTION="Synthetic cohort A"))
        if 8 <= i < 20:
            rows["conditions.csv"].append(_row(EXPECTED_COLUMNS["conditions.csv"], START="2020-01-02", PATIENT=patient, CODE="70002", DESCRIPTION="Synthetic cohort B"))
        if i < 5:
            rows["conditions.csv"].append(_row(EXPECTED_COLUMNS["conditions.csv"], START="2020-01-02", PATIENT=patient, CODE="70003", DESCRIPTION="Synthetic small cohort"))
        rows["medications.csv"].append(_row(
            EXPECTED_COLUMNS["medications.csv"], START="2020-01-01", PATIENT=patient,
            CODE="999001", DESCRIPTION="Metformin hydrochloride 500 MG Oral Tablet",
        ))
        lab_date = "2020-01-02"
        lab_value = "5.7" if i == 0 else "6.1"
        if i == 1:
            lab_date = "2020-01-01"
        rows["observations.csv"].append(_row(
            EXPECTED_COLUMNS["observations.csv"], DATE=lab_date, PATIENT=patient,
            CODE="4548-4", DESCRIPTION="Hemoglobin A1c/Hemoglobin.total in Blood",
            VALUE=lab_value, UNITS="%", TYPE="numeric",
        ))
        if i < 10:
            rows["observations.csv"].append(_row(
                EXPECTED_COLUMNS["observations.csv"], DATE="2020-01-02", PATIENT=patient,
                CODE="33914-3", DESCRIPTION="eGFR", VALUE="80", UNITS="mL/min/{1.73_m2}", TYPE="numeric",
            ))
        if 10 <= i < 20:
            rows["observations.csv"].append(_row(
                EXPECTED_COLUMNS["observations.csv"], DATE="2020-01-02", PATIENT=patient,
                CODE="33914-3", DESCRIPTION="eGFR", VALUE="80", UNITS="mL/min", TYPE="numeric",
            ))
    for filename, records in rows.items():
        with (folder / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader()
            writer.writerows(records)
    return rows


def build_db(folder: Path, output: Path) -> Path:
    build_pipeline(BuildConfig(data_dir=folder, output_dir=output), supplied_key=KEY)
    return output / "cohortshield.duckdb"


def test_quality_api_aggregates_reconcile_and_separate_flag_events(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    make_dataset(folder)
    database = build_db(folder, tmp_path / "out")
    connection = duckdb.connect(str(database))
    try:
        flagged = connection.execute(
            "SELECT source_file, safe_row_reference FROM audit_events WHERE action='flagged' LIMIT 1"
        ).fetchone()
        assert flagged is not None
        connection.execute(
            "INSERT INTO audit_events VALUES (?, ?, ?, 'flagged', ?)",
            [flagged[0], flagged[1], "SYNTHETIC_SECOND_FLAG_EVENT", "Synthetic test event for one existing flagged row."],
        )
    finally:
        connection.close()
    response = QualitySummaryResponse.model_validate(_safe_quality_summary(database))

    for source, input_count in response.input_records.items():
        assert input_count == (
            response.accepted_records.get(source, 0)
            + response.removed_records.get(source, 0)
            + response.rejected_records.get(source, 0)
        )
    assert response.flag_events_by_source["observations.csv"] == 11
    assert response.flagged_records["observations.csv"] == 10


@pytest.fixture
def synthetic_db(tmp_path: Path) -> Path:
    make_dataset(tmp_path / "data")
    return build_db(tmp_path / "data", tmp_path / "out")


def test_diagnosis_only_medication_only_and_lab_only_queries(synthetic_db: Path) -> None:
    connection = duckdb.connect(str(synthetic_db), read_only=True)
    try:
        assert len(cohort_patient_ids(connection, CohortQuery(diagnosis_codes=("44054006",)))) == 20
        assert len(cohort_patient_ids(connection, CohortQuery(medication_names=("metformin",)))) == 30
        assert len(cohort_patient_ids(connection, CohortQuery(labs=(LabCriterion("4548-4", "gt", Decimal("5.7"), "%"),)))) == 29
    finally:
        connection.close()


def test_combined_filters_temporal_filter_and_first_medication_age(synthetic_db: Path) -> None:
    query = CohortQuery(
        diagnosis_codes=("44054006",),
        medication_names=("metformin",),
        labs=(LabCriterion("4548-4", "gt", Decimal("5.7"), "%"),),
        temporal=TemporalCriterion("metformin", "4548-4", "after"),
        first_medication_age=FirstMedicationAgeCriterion("metformin", 18),
    )
    connection = duckdb.connect(str(synthetic_db), read_only=True)
    try:
        members = cohort_patient_ids(connection, query)
        assert len(members) == 18
        assert len(cohort_patient_ids(connection, CohortQuery(temporal=TemporalCriterion("metformin", "4548-4", "after")))) == 29
    finally:
        connection.close()


def test_temporal_filter_applies_threshold_to_the_same_laboratory_measurement(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    rows = make_dataset(folder)
    later = next(item for item in rows["observations.csv"] if item["PATIENT"] == "PHASE2_SYNTH_2")
    later["VALUE"] = "5.0"
    rows["observations.csv"].append({
        **later,
        "DATE": "2019-12-31",
        "VALUE": "6.5",
    })
    for filename, records in rows.items():
        with (folder / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader()
            writer.writerows(records)
    database = build_db(folder, tmp_path / "out")
    query = CohortQuery(
        diagnosis_codes=("44054006",),
        labs=(LabCriterion("4548-4", "gt", Decimal("5.7"), "%"),),
        temporal=TemporalCriterion("metformin", "4548-4", "after"),
        first_medication_age=FirstMedicationAgeCriterion("metformin", 18),
    )
    connection = duckdb.connect(str(database), read_only=True)
    try:
        assert len(cohort_patient_ids(connection, query)) == 17
    finally:
        connection.close()


def test_exact_age_boundary_strict_threshold_and_same_day_exclusion(synthetic_db: Path) -> None:
    connection = duckdb.connect(str(synthetic_db), read_only=True)
    try:
        age = CohortQuery(first_medication_age=FirstMedicationAgeCriterion("metformin", 18))
        aged = cohort_patient_ids(connection, age)
        assert len(aged) == 29
        assert "pt_not-used-here" not in aged
        reference = CohortQuery(
            diagnosis_codes=("44054006",),
            labs=(LabCriterion("4548-4", "gt", Decimal("5.7"), "%"),),
            temporal=TemporalCriterion("metformin", "4548-4", "after"),
            first_medication_age=FirstMedicationAgeCriterion("metformin", 18),
        )
        assert len(cohort_patient_ids(connection, reference)) == 18
        exact_ref_date = CohortQuery(age=AgeCriterion(date(2020, 1, 1), minimum=18, maximum=18))
        assert len(cohort_patient_ids(connection, exact_ref_date)) == 1
    finally:
        connection.close()


def test_distinct_patient_count_and_invalid_units_are_excluded(synthetic_db: Path, tmp_path: Path) -> None:
    connection = duckdb.connect(str(synthetic_db), read_only=True)
    try:
        assert len(cohort_patient_ids(connection, CohortQuery(diagnosis_codes=("44054006",)))) == 20
        valid_egfr = CohortQuery(labs=(LabCriterion("33914-3", "gt", Decimal("60"), "mL/min/{1.73_m2}"),))
        assert len(cohort_patient_ids(connection, valid_egfr)) == 10
        from cohortshield.query_engine import validate_supported_query
        with pytest.raises(ValueError):
            validate_supported_query(connection, CohortQuery(labs=(LabCriterion("33914-3", "gt", Decimal("60"), "mL/min"),)))
    finally:
        connection.close()


@pytest.mark.parametrize("size", [0, 1, 9])
def test_zero_one_and_nine_counts_are_suppressed(tmp_path: Path, size: int) -> None:
    firewall = PrivacyFirewall(tmp_path / "history.sqlite3", KEY, "version-a")
    with pytest.raises(PrivacyBlocked):
        firewall.release_count({f"SYNTH_{i}" for i in range(size)})


def test_exactly_ten_is_permitted_in_isolated_history(tmp_path: Path) -> None:
    firewall = PrivacyFirewall(tmp_path / "history.sqlite3", KEY, "version-a")
    assert firewall.release_count({f"SYNTH_{i}" for i in range(10)}) == 10


def test_nested_and_non_nested_small_directional_differences_are_blocked(tmp_path: Path) -> None:
    nested = PrivacyFirewall(tmp_path / "nested.sqlite3", KEY, "version-a")
    base = {f"N_{i}" for i in range(20)}
    assert nested.release_count(base) == 20
    with pytest.raises(PrivacyBlocked):
        nested.release_count({f"N_{i}" for i in range(12)})

    nonnested = PrivacyFirewall(tmp_path / "nonnested.sqlite3", KEY, "version-a")
    first = {f"A_{i}" for i in range(10)}
    second = {f"A_{i}" for i in range(1, 10)} | {"different-member"}
    assert nonnested.release_count(first) == 10
    with pytest.raises(PrivacyBlocked):
        nonnested.release_count(second)


def test_identical_cohort_and_equal_size_membership_are_compared_correctly(tmp_path: Path) -> None:
    firewall = PrivacyFirewall(tmp_path / "history.sqlite3", KEY, "version-a")
    cohort = {f"I_{i}" for i in range(12)}
    assert firewall.release_count(cohort) == 12
    assert firewall.release_count(set(cohort)) == 12

    equal_size = PrivacyFirewall(tmp_path / "equal.sqlite3", KEY, "version-a")
    first = {f"E_{i}" for i in range(10)}
    second = {f"E_{i}" for i in range(1, 10)} | {"E_new"}
    assert len(first) == len(second) == 10
    assert equal_size.release_count(first) == 10
    with pytest.raises(PrivacyBlocked):
        equal_size.release_count(second)


def test_history_survives_restart_and_isolated_by_dataset_version(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    base = {f"P_{i}" for i in range(20)}
    first = PrivacyFirewall(path, KEY, "version-a")
    assert first.release_count(base) == 20
    restarted = PrivacyFirewall(path, KEY, "version-a")
    with pytest.raises(PrivacyBlocked):
        restarted.release_count({f"P_{i}" for i in range(12)})
    unrelated_version = PrivacyFirewall(path, KEY, "version-b")
    assert unrelated_version.release_count({f"P_{i}" for i in range(12)}) == 12


def test_concurrent_requests_cannot_bypass_check_and_record(tmp_path: Path) -> None:
    history = tmp_path / "concurrent.sqlite3"
    firewall = PrivacyFirewall(history, KEY, "version-a")
    base = {f"C_{i}" for i in range(20)}
    assert firewall.release_count(base) == 20
    cohorts = [{f"C_{i}" for i in range(start, start + 12)} for start in range(8)]

    def run(members: set[str]) -> bool:
        try:
            PrivacyFirewall(history, KEY, "version-a").release_count(members)
            return True
        except PrivacyBlocked:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, cohorts))
    assert not any(results)


def test_api_metadata_quality_validation_privacy_and_reference_firewall(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    values = make_dataset(folder)
    # Compulsory-reference membership is 18; synthetic alternate cohort has 12 rows.
    for i in range(20, 30):
        values["conditions.csv"].append(_row(
            EXPECTED_COLUMNS["conditions.csv"], START="2020-01-02", PATIENT=f"PHASE2_SYNTH_{i}", CODE="70004", DESCRIPTION="Other synthetic diagnosis"
        ))
    for filename, records in values.items():
        with (folder / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader(); writer.writerows(records)
    db = build_db(folder, tmp_path / "out")
    client = TestClient(create_app(db, tmp_path / "history.sqlite3", supplied_key=KEY, version="api-test"))

    assert client.get("/health").json() == {"status": "ok"}
    metadata = client.get("/metadata").json()
    assert "44054006" in {item["code"] for item in metadata["diagnoses"]}
    assert "metformin" in metadata["generic_medication_names"]
    quality = client.get("/quality/summary").json()
    assert quality["medication_mapping"]["mapped"] == 30
    assert set(quality["removed_records"]) <= set(quality["input_records"])
    assert set(quality["rejected_records"]) <= set(quality["input_records"])
    assert set(quality["flagged_records"]) <= set(quality["input_records"])
    for source, input_count in quality["input_records"].items():
        disposition_count = (
            quality["accepted_records"].get(source, 0)
            + quality["removed_records"].get(source, 0)
            + quality["rejected_records"].get(source, 0)
        )
        assert disposition_count == input_count
    assert quality["flag_events_by_source"]["observations.csv"] == 10
    assert quality["flagged_records"]["observations.csv"] == 10
    assert quality["unknown_patient_references"] == 0
    assert quality["missing_patient_references"] == 0
    assert quality["invalid_date_records"] == 0
    assert "PHASE2_SYNTH_0" not in str(metadata) + str(quality)

    released = client.post("/research/query", json={"diagnosis_codes": ["70001"]})
    assert released.status_code == 200 and released.json()["count"] == 12
    blocked_reference = client.post("/research/reference")
    assert blocked_reference.status_code == 403
    assert "12" not in blocked_reference.text
    assert "PHASE2_SYNTH_" not in released.text

    malicious = client.post("/research/query", json={"sql": "select * from patients"})
    assert malicious.status_code == 422
    assert "select * from patients" not in malicious.text
    invalid_code = client.post("/research/query", json={"diagnosis_codes": ["PHASE2-SYNTH-0"]})
    assert invalid_code.status_code == 400
    assert "PHASE2-SYNTH-0" not in invalid_code.text

