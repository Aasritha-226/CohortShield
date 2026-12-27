from __future__ import annotations

import csv
from pathlib import Path

import duckdb
import pytest

from cohortshield.config import BuildConfig
from cohortshield.ingestion import build_pipeline
from cohortshield.normalization import generic_drug_name, normalize_observation
from cohortshield.privacy import pseudonymize_patient
from cohortshield.research import answer_research_question
from cohortshield.validation import EXPECTED_COLUMNS, parse_calendar_date


KEY = b"synthetic-test-key-that-is-at-least-32-bytes"


def patient_row(identifier: str, birth: str = "1990-01-01") -> dict[str, str]:
    row = {column: "" for column in EXPECTED_COLUMNS["patients.csv"]}
    row.update({"Id": identifier, "BIRTHDATE": birth, "DEATHDATE": "", "SSN": f"TEST_SSN_{identifier}", "FIRST": f"TEST_NAME_{identifier}", "LAST": "Example", "ADDRESS": "Synthetic Test Address"})
    return row


def condition_row(identifier: str, start: str = "2022-01-01", code: str = "44054006", description: str = "Diabetes") -> dict[str, str]:
    return {"START": start, "STOP": "", "PATIENT": identifier, "ENCOUNTER": "ENCOUNTER_PRIVATE", "CODE": code, "DESCRIPTION": description}


def medication_row(identifier: str, start: str = "2020-01-01", stop: str = "", description: str = "Metformin hydrochloride 500 MG Oral Tablet", code: str = "999001") -> dict[str, str]:
    return {"START": start, "STOP": stop, "PATIENT": identifier, "PAYER": "PAYER_PRIVATE", "ENCOUNTER": "ENCOUNTER_PRIVATE", "CODE": code, "DESCRIPTION": description, "BASE_COST": "", "PAYER_COVERAGE": "", "DISPENSES": "", "TOTALCOST": "", "REASONCODE": "", "REASONDESCRIPTION": ""}


def observation_row(identifier: str, date: str = "2020-01-02", value: str = "6.1", unit: str = "%", code: str = "4548-4", description: str = "Hemoglobin A1c/Hemoglobin.total in Blood") -> dict[str, str]:
    return {"DATE": date, "PATIENT": identifier, "ENCOUNTER": "ENCOUNTER_PRIVATE", "CODE": code, "DESCRIPTION": description, "VALUE": value, "UNITS": unit, "TYPE": "numeric"}


def write_dataset(folder: Path, count: int = 12) -> dict[str, list[dict[str, str]]]:
    folder.mkdir(parents=True, exist_ok=True)
    patients = []
    conditions = []
    medications = []
    observations = []
    for index in range(count):
        identifier = f"SYNTH_ID_{index}"
        birth = "2002-01-01" if index == 0 else "1990-01-01"
        patients.append(patient_row(identifier, birth))
        conditions.append(condition_row(identifier, "2022-01-01"))  # Diagnosis can be after first medication.
        medications.append(medication_row(identifier))
        observations.append(observation_row(identifier))
    values = {"patients.csv": patients, "conditions.csv": conditions, "medications.csv": medications, "observations.csv": observations}
    for filename, rows in values.items():
        with (folder / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader()
            writer.writerows(rows)
    return values


def build(data_dir: Path, output_dir: Path, key: bytes = KEY) -> dict:
    return build_pipeline(BuildConfig(data_dir=data_dir, output_dir=output_dir), supplied_key=key)


def reference_count(output_dir: Path) -> int | None:
    connection = duckdb.connect(str(output_dir / "cohortshield.duckdb"), read_only=True)
    try:
        result = answer_research_question(connection)
        return None if result.suppressed else result.count
    finally:
        connection.close()


def test_full_reference_rules_boundaries_duplicates_and_reversed_start(tmp_path: Path) -> None:
    values = write_dataset(tmp_path / "source")
    # A later prescription must not replace the patient's first metformin day.
    values["medications.csv"].append(medication_row("SYNTH_ID_0", start="2021-01-01"))
    # The reversed interval's START is still usable for the first-start rule.
    values["medications.csv"].append(medication_row("SYNTH_ID_1", start="2019-12-01", stop="2019-11-30"))
    # Multiple later qualifying labs remain one patient in the count.
    values["observations.csv"].append(observation_row("SYNTH_ID_0", date="2021-01-03", value="7.2"))
    # Exact duplicate observation is removed.
    values["observations.csv"].append(values["observations.csv"][2].copy())
    source = tmp_path / "source"
    with (source / "medications.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS["medications.csv"])
        writer.writeheader(); writer.writerows(values["medications.csv"])
    with (source / "observations.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS["observations.csv"])
        writer.writeheader(); writer.writerows(values["observations.csv"])

    result = build(source, tmp_path / "out")
    assert result["research_question"]["patient_count_release_requires_api"] is True
    assert reference_count(tmp_path / "out") == 12
    assert result["files"]["observations.csv"]["duplicates_removed"] == 1
    assert result["files"]["medications.csv"]["flagged_records"] == 1
    assert result["files"]["medications.csv"]["input"] == result["files"]["medications.csv"]["accepted"] + result["files"]["medications.csv"]["rejected"]
    connection = duckdb.connect(str(tmp_path / "out" / "cohortshield.duckdb"), read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 13
        assert connection.execute("SELECT COUNT(*) FROM medications WHERE interval_valid = false").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM medications WHERE stop_date IS NULL").fetchone()[0] == 13
        pseudo = connection.execute("SELECT patient_id FROM patients WHERE birth_date = DATE '2002-01-01'").fetchone()[0]
        assert pseudo == pseudonymize_patient("SYNTH_ID_0", KEY)
        assert connection.execute("SELECT COUNT(*) FROM medications WHERE patient_id = ?", [pseudo]).fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM conditions WHERE patient_id = ?", [pseudo]).fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM observations WHERE patient_id = ?", [pseudo]).fetchone()[0] == 2
    finally:
        connection.close()


def test_underage_same_day_equal_threshold_and_bad_unit_are_excluded(tmp_path: Path) -> None:
    values = write_dataset(tmp_path / "data", 14)
    # Make one patient younger than 18 at the medication start date.
    values["patients.csv"][1]["BIRTHDATE"] = "2005-01-02"
    # One value equals the strict threshold; one is on the same calendar day.
    values["observations.csv"][2]["VALUE"] = "5.7"
    values["observations.csv"][3]["DATE"] = "2020-01-01T22:30:00-05:00"
    # Unsupported HbA1c unit must be retained but not used in the answer.
    values["observations.csv"][4]["UNITS"] = "mmol/mol"
    for filename in ("patients.csv", "observations.csv"):
        with (tmp_path / "data" / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader(); writer.writerows(values[filename])

    result = build(tmp_path / "data", tmp_path / "out")
    assert reference_count(tmp_path / "out") == 10
    assert result["flagged_by_rule"]["HBA1C_UNIT_INCOMPATIBLE"] == 1
    connection = duckdb.connect(str(tmp_path / "out" / "cohortshield.duckdb"), read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM observations WHERE code = '4548-4' AND valid_hba1c").fetchone()[0] == 13
        assert connection.execute("SELECT COUNT(*) FROM observations WHERE canonical_unit IS NULL AND source_unit = 'mmol/mol'").fetchone()[0] == 1
    finally:
        connection.close()


def test_suppresses_zero_and_small_counts(tmp_path: Path) -> None:
    write_dataset(tmp_path / "data", 9)
    result = build(tmp_path / "data", tmp_path / "out")
    assert reference_count(tmp_path / "out") is None


def test_zero_research_count_is_suppressed(tmp_path: Path) -> None:
    write_dataset(tmp_path / "data", 12)
    with (tmp_path / "data" / "conditions.csv").open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerow(EXPECTED_COLUMNS["conditions.csv"])
    build(tmp_path / "data", tmp_path / "out")
    assert reference_count(tmp_path / "out") is None


def test_invalid_dates_unknown_references_and_malformed_rows_are_audited(tmp_path: Path) -> None:
    values = write_dataset(tmp_path / "data", 10)
    values["observations.csv"].append(observation_row("SYNTH_ID_0", date="2020-02-30"))
    values["conditions.csv"].append(condition_row("UNKNOWN_SOURCE_ID"))
    values["conditions.csv"].append(condition_row("SYNTH_ID_0", start="2020-02-30"))
    for filename in ("observations.csv", "conditions.csv"):
        with (tmp_path / "data" / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS[filename])
            writer.writeheader(); writer.writerows(values[filename])
    result = build(tmp_path / "data", tmp_path / "out")
    assert result["files"]["observations.csv"]["rejected"] == 1
    assert result["files"]["conditions.csv"]["rejected"] == 2
    assert result["audit_events_by_rule"]["UNKNOWN_PATIENT_REFERENCE"] == 1
    assert result["audit_events_by_rule"]["INVALID_CONDITION_DATE"] == 1
    assert result["audit_events_by_rule"]["INVALID_OBSERVATION_DATE"] == 1
    with (tmp_path / "data" / "conditions.csv").open("a", encoding="utf-8", newline="") as stream:
        stream.write("too,few,fields\n")
    with pytest.raises(ValueError, match="could not be parsed strictly"):
        build(tmp_path / "data", tmp_path / "malformed-output")
    assert not (tmp_path / "malformed-output" / "cohortshield.duckdb").exists()


def test_conflicting_and_duplicate_patient_rows_are_detected(tmp_path: Path) -> None:
    values = write_dataset(tmp_path / "data", 10)
    values["patients.csv"].append(values["patients.csv"][0].copy())
    conflict = values["patients.csv"][1].copy()
    conflict["LAST"] = "DifferentSyntheticLastName"
    values["patients.csv"].append(conflict)
    with (tmp_path / "data" / "patients.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS["patients.csv"])
        writer.writeheader(); writer.writerows(values["patients.csv"])
    result = build(tmp_path / "data", tmp_path / "out")
    assert result["files"]["patients.csv"]["duplicates_removed"] == 1
    assert result["files"]["patients.csv"]["rejected"] == 3
    assert result["audit_events_by_rule"]["CONFLICTING_PATIENT_ID"] == 2
    connection = duckdb.connect(str(tmp_path / "out" / "cohortshield.duckdb"), read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 9
        assert connection.execute("SELECT COUNT(*) FROM conditions").fetchone()[0] == 9
    finally:
        connection.close()


def test_invalid_date_does_not_hide_patient_id_conflict(tmp_path: Path) -> None:
    values = write_dataset(tmp_path / "data", 10)
    invalid = values["patients.csv"][0].copy()
    invalid["BIRTHDATE"] = "not-a-date"
    values["patients.csv"].append(invalid)
    with (tmp_path / "data" / "patients.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=EXPECTED_COLUMNS["patients.csv"])
        writer.writeheader()
        writer.writerows(values["patients.csv"])

    result = build(tmp_path / "data", tmp_path / "out")
    assert result["files"]["patients.csv"]["accepted"] == 9
    assert result["files"]["patients.csv"]["rejected"] == 2
    assert result["audit_events_by_rule"]["CONFLICTING_PATIENT_ID"] == 2


def test_outputs_do_not_contain_original_ids_or_direct_identifiers(tmp_path: Path) -> None:
    write_dataset(tmp_path / "data", 10)
    output = tmp_path / "out"
    build(tmp_path / "data", output)
    output_bytes = b"".join(path.read_bytes() for path in output.iterdir() if path.is_file())
    for forbidden in (b"SYNTH_ID_0", b"TEST_SSN_SYNTH_ID_0", b"TEST_NAME_SYNTH_ID_0", b"Synthetic Test Address", b"ENCOUNTER_PRIVATE", b"PAYER_PRIVATE"):
        assert forbidden not in output_bytes
    assert KEY not in output_bytes


def test_repeated_build_and_different_data_folder_are_safe(tmp_path: Path) -> None:
    first = tmp_path / "first-data"
    alternate = tmp_path / "alternate-layout"
    write_dataset(first, 10)
    write_dataset(alternate, 11)
    output = tmp_path / "out"
    build(first, output)
    assert reference_count(output) == 10
    build(alternate, output)
    assert reference_count(output) == 11
    connection = duckdb.connect(str(output / "cohortshield.duckdb"), read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 11
        assert connection.execute("SELECT COUNT(*) FROM conditions").fetchone()[0] == 11
    finally:
        connection.close()


def test_calendar_date_is_preserved_without_timezone_conversion() -> None:
    assert str(parse_calendar_date("2020-01-01T23:30:00-05:00")) == "2020-01-01"
    with pytest.raises(ValueError):
        parse_calendar_date("2020-02-30")


def test_normalization_aliases_conversion_and_metformin_mapping() -> None:
    assert generic_drug_name("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet") == "metformin"
    assert generic_drug_name("metformin 500 MG / another drug 20 MG") is None
    value, numeric, unit, flag = normalize_observation("10834-0", "2.4", "g/dL")
    assert (value, numeric, unit, flag) == ("2.4", 24, "g/L", None)
    _, _, unit, flag = normalize_observation("33914-3", "75", "mL/min")
    assert unit is None and flag == "UNIT_INCOMPATIBLE_WITH_CODE"
    _, _, unit, flag = normalize_observation("4548-4", "6.2", "mmol/mol")
    assert unit is None and flag == "HBA1C_UNIT_INCOMPATIBLE"
