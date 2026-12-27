"""Native DuckDB bulk ingestion with in-memory identifiable staging only."""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from .auditing import AuditRecorder
from .config import BuildConfig, resolve_secret_key
from .database import connect_database, insert_many
from .normalization import generic_name_case_sql
from .privacy import pseudonymize_patient
from .research import answer_research_question
from .validation import EXPECTED_COLUMNS, parse_calendar_date, preflight, validate_patient_identifier


def _sql_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


def _raw_table(connection: duckdb.DuckDBPyConnection, name: str, path: Path) -> None:
    try:
        connection.execute(
            f"""CREATE TEMP TABLE {name} AS
                SELECT row_number() OVER ()::BIGINT AS __source_row, *
                FROM read_csv(?, header=true, all_varchar=true, strict_mode=true,
                              parallel=false, null_padding=false)""",
            [_sql_path(path)],
        )
    except duckdb.Error as exc:
        raise ValueError(f"{path.name} could not be parsed strictly. The build stopped without accepting malformed rows.") from exc


def _calendar_date_sql(alias: str, column: str) -> str:
    value = f"trim(coalesce({alias}.\"{column}\", ''))"
    return f"""CASE
        WHEN {value} = '' THEN NULL
        WHEN length({value}) = 10
             AND regexp_matches({value}, '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$')
          THEN try_cast({value} AS DATE)
        WHEN regexp_matches({value}, '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[T ]')
             AND try_cast({value} AS TIMESTAMPTZ) IS NOT NULL
          THEN try_cast(substr({value}, 1, 10) AS DATE)
        ELSE NULL
    END"""


def _collect_issue_rows(connection: duckdb.DuckDBPyConnection, table: str, filename: str, audit: AuditRecorder) -> Counter[str]:
    counts: Counter[str] = Counter()
    cursor = connection.execute(
        f"SELECT __source_row, issue_rule, issue_reason FROM {table} WHERE issue_rule IS NOT NULL ORDER BY __source_row"
    )
    while True:
        batch = cursor.fetchmany(10_000)
        if not batch:
            break
        for source_row, rule, reason in batch:
            duplicate = str(rule).startswith("DUPLICATE_")
            audit.add(filename, int(source_row), str(rule), "removed" if duplicate else "rejected", str(reason))
            counts[str(rule)] += 1
    return counts


def _collect_flag_rows(connection: duckdb.DuckDBPyConnection, table: str, filename: str, audit: AuditRecorder) -> Counter[str]:
    counts: Counter[str] = Counter()
    cursor = connection.execute(
        f"SELECT __source_row, flag_rule, flag_reason FROM {table} WHERE flag_rule IS NOT NULL ORDER BY __source_row"
    )
    while True:
        batch = cursor.fetchmany(10_000)
        if not batch:
            break
        for source_row, rule, reason in batch:
            audit.add(filename, int(source_row), str(rule), "flagged", str(reason))
            counts[str(rule)] += 1
    return counts


def _stage_patient_map(connection: duckdb.DuckDBPyConnection, key: bytes, audit: AuditRecorder) -> tuple[int, int]:
    cursor = connection.execute("SELECT * FROM raw_patients ORDER BY __source_row")
    names = [column[0] for column in cursor.description]
    groups: dict[str, list[tuple[int, tuple[str, ...], dict[str, str]]]] = defaultdict(list)
    rejected = 0
    for values in cursor.fetchall():  # Patient extract is small; raw values stay in memory only.
        row = dict(zip(names, values))
        source_row = int(row.pop("__source_row"))
        row = {name: "" if value is None else str(value).strip() for name, value in row.items()}
        try:
            original_id = validate_patient_identifier(row.get("Id"))
        except ValueError:
            audit.add("patients.csv", source_row, "MISSING_OR_INVALID_PATIENT_ID", "rejected", "Required patient identifier is missing or invalid.")
            rejected += 1
            continue
        raw_values = tuple(row.get(column, "") for column in EXPECTED_COLUMNS["patients.csv"])
        groups[original_id].append((source_row, raw_values, row))

    candidates: dict[str, tuple[int, tuple[str, ...], date]] = {}
    for original_id, records in groups.items():
        distinct_values = {record[1] for record in records}
        if len(distinct_values) > 1:
            for source_row, _, _ in records:
                audit.add("patients.csv", source_row, "CONFLICTING_PATIENT_ID", "rejected", "Conflicting patient records excluded from the research store.")
                rejected += 1
            continue
        source_row, raw_values, row = records[0]
        try:
            birth_date = parse_calendar_date(row.get("BIRTHDATE"))
            death_date = parse_calendar_date(row.get("DEATHDATE"))
            if birth_date is None or (row.get("DEATHDATE") and death_date is None):
                raise ValueError("patient date invalid")
            if death_date is not None and death_date < birth_date:
                raise ValueError("patient dates reversed")
        except ValueError:
            audit.add("patients.csv", source_row, "INVALID_PATIENT_DATE", "rejected", "Required patient date is missing or invalid.")
            rejected += 1
        else:
            candidates[original_id] = (source_row, raw_values, birth_date)
        for duplicate_row, _, _ in records[1:]:
            audit.add("patients.csv", duplicate_row, "DUPLICATE_PATIENT_ROW", "removed", "Exact repeated patient record removed.")
            rejected += 1

    patient_map = [
        (original_id, pseudonymize_patient(original_id, key), record[2])
        for original_id, record in candidates.items()
    ]
    connection.execute("CREATE TEMP TABLE patient_map (source_id VARCHAR, patient_id VARCHAR, birth_date DATE)")
    insert_many(connection, "INSERT INTO patient_map VALUES", patient_map)
    connection.execute("INSERT INTO research.patients SELECT patient_id, birth_date FROM patient_map")
    accepted = len(patient_map)
    candidates.clear()
    return accepted, rejected


def _create_classified_conditions(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    start = _calendar_date_sql("r", "START")
    stop = _calendar_date_sql("r", "STOP")
    connection.execute(f"""CREATE TEMP TABLE classified_conditions AS
      WITH raw AS (
        SELECT row_number() OVER ()::BIGINT AS __source_row, *
        FROM read_csv(?, header=true, all_varchar=true, strict_mode=true, parallel=false, null_padding=false)
      ), parsed AS (
        SELECT r.__source_row, trim(coalesce(r."PATIENT", '')) AS source_id,
               pm.patient_id, {start} AS start_date, {stop} AS stop_date,
               trim(coalesce(r."STOP", '')) AS stop_text,
               trim(coalesce(r."CODE", '')) AS code,
               nullif(trim(coalesce(r."DESCRIPTION", '')), '') AS description
        FROM raw r LEFT JOIN patient_map pm
          ON trim(coalesce(r."PATIENT", '')) = pm.source_id
      )
      SELECT *,
        CASE WHEN source_id = '' THEN 'MISSING_PATIENT_REFERENCE'
             WHEN patient_id IS NULL THEN 'UNKNOWN_PATIENT_REFERENCE'
             WHEN code = '' THEN 'MISSING_CLINICAL_CODE'
             WHEN start_date IS NULL OR (stop_text <> '' AND stop_date IS NULL) THEN 'INVALID_CONDITION_DATE'
             ELSE NULL END AS issue_rule,
        CASE WHEN source_id = '' THEN 'Required patient reference is empty.'
             WHEN patient_id IS NULL THEN 'Patient reference does not resolve to one valid patient.'
             WHEN code = '' THEN 'Required condition code is empty.'
             WHEN start_date IS NULL OR (stop_text <> '' AND stop_date IS NULL) THEN 'Condition date is missing or invalid.'
             ELSE NULL END AS issue_reason
      FROM parsed""", [_sql_path(path)])


def _create_classified_medications(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    start = _calendar_date_sql("r", "START")
    stop = _calendar_date_sql("r", "STOP")
    generic_name = generic_name_case_sql("description")
    connection.execute(f"""CREATE TEMP TABLE classified_medications AS
      WITH raw AS (
        SELECT row_number() OVER ()::BIGINT AS __source_row, *
        FROM read_csv(?, header=true, all_varchar=true, strict_mode=true, parallel=false, null_padding=false)
      ), parsed AS (
        SELECT r.__source_row, trim(coalesce(r."PATIENT", '')) AS source_id,
               pm.patient_id, {start} AS start_date, {stop} AS stop_date,
               trim(coalesce(r."STOP", '')) AS stop_text,
               trim(coalesce(r."CODE", '')) AS code,
               nullif(trim(coalesce(r."DESCRIPTION", '')), '') AS description
        FROM raw r LEFT JOIN patient_map pm
          ON trim(coalesce(r."PATIENT", '')) = pm.source_id
      ), tagged AS (
        SELECT *, contains(lower(coalesce(description, '')), 'metformin') AS contains_metformin,
               {generic_name} AS generic_name
        FROM parsed
      )
      SELECT *,
        CASE WHEN source_id = '' THEN 'MISSING_PATIENT_REFERENCE'
             WHEN patient_id IS NULL THEN 'UNKNOWN_PATIENT_REFERENCE'
             WHEN code = '' THEN 'MISSING_CLINICAL_CODE'
             WHEN start_date IS NULL OR (stop_text <> '' AND stop_date IS NULL) THEN 'INVALID_MEDICATION_DATE'
             ELSE NULL END AS issue_rule,
        CASE WHEN source_id = '' THEN 'Required patient reference is empty.'
             WHEN patient_id IS NULL THEN 'Patient reference does not resolve to one valid patient.'
             WHEN code = '' THEN 'Required medication code is empty.'
             WHEN start_date IS NULL OR (stop_text <> '' AND stop_date IS NULL) THEN 'Medication date is missing or invalid.'
             ELSE NULL END AS issue_reason,
        (stop_date IS NULL OR stop_date >= start_date) AS interval_valid,
        CASE WHEN stop_date IS NOT NULL AND start_date IS NOT NULL AND stop_date < start_date
             THEN 'MEDICATION_STOP_BEFORE_START' ELSE NULL END AS flag_rule,
        'Reversed interval flagged; START remains available to the question''s first-start rule.' AS flag_reason
      FROM tagged""", [_sql_path(path)])


def _create_classified_observations(connection: duckdb.DuckDBPyConnection, path: Path) -> None:
    columns = ", ".join(f'"{column}"' for column in EXPECTED_COLUMNS["observations.csv"])
    observation_date = _calendar_date_sql("r", "DATE")
    connection.execute(f"""CREATE TEMP TABLE classified_observations AS
      WITH raw AS (
        SELECT row_number() OVER ()::BIGINT AS __source_row, *
        FROM read_csv(?, header=true, all_varchar=true, strict_mode=true, parallel=false, null_padding=false)
      ), ranked AS (
        SELECT *, row_number() OVER (PARTITION BY {columns} ORDER BY __source_row) AS duplicate_rank
        FROM raw
      ), parsed AS (
        SELECT r.__source_row, r.duplicate_rank,
               trim(coalesce(r."PATIENT", '')) AS source_id, pm.patient_id,
               {observation_date} AS observation_date,
               trim(coalesce(r."CODE", '')) AS code,
               nullif(trim(coalesce(r."DESCRIPTION", '')), '') AS description,
               nullif(trim(coalesce(r."VALUE", '')), '') AS value_text,
               nullif(trim(coalesce(r."UNITS", '')), '') AS source_unit,
               nullif(trim(coalesce(r."TYPE", '')), '') AS observation_type,
               try_cast(nullif(trim(coalesce(r."VALUE", '')), '') AS DECIMAL(38, 12)) AS parsed_value
        FROM ranked r LEFT JOIN patient_map pm
          ON trim(coalesce(r."PATIENT", '')) = pm.source_id
      ), normalized AS (
        SELECT *,
          CASE WHEN code = '10834-0' AND lower(source_unit) = 'g/dl' AND parsed_value IS NOT NULL
               THEN parsed_value * 10 ELSE parsed_value END AS numeric_value,
          CASE
            WHEN source_unit IS NULL THEN NULL
            WHEN code = '10834-0' AND lower(source_unit) IN ('g/l', 'g/dl') THEN 'g/L'
            WHEN code IN ('1742-6', '1920-8', '6768-6') AND lower(source_unit) IN ('u/l', '[iu]/l') THEN 'U/L'
            WHEN code = '33914-3' AND lower(source_unit) = 'ml/min/{{1.73_m2}}' THEN 'mL/min/{{1.73_m2}}'
            WHEN code = '33914-3' THEN NULL
            WHEN code = '4548-4' AND source_unit = '%' THEN '%'
            WHEN code = '4548-4' THEN NULL
            ELSE source_unit
          END AS canonical_unit
        FROM parsed
      )
      SELECT *,
        CASE WHEN duplicate_rank > 1 THEN 'DUPLICATE_OBSERVATION'
             WHEN source_id = '' THEN 'MISSING_PATIENT_REFERENCE'
             WHEN patient_id IS NULL THEN 'UNKNOWN_PATIENT_REFERENCE'
             WHEN code = '' THEN 'MISSING_CLINICAL_CODE'
             WHEN observation_date IS NULL THEN 'INVALID_OBSERVATION_DATE'
             ELSE NULL END AS issue_rule,
        CASE WHEN duplicate_rank > 1 THEN 'Exact repeated observation removed.'
             WHEN source_id = '' THEN 'Required patient reference is empty.'
             WHEN patient_id IS NULL THEN 'Patient reference does not resolve to one valid patient.'
             WHEN code = '' THEN 'Required observation code is empty.'
             WHEN observation_date IS NULL THEN 'Observation date is missing or invalid.'
             ELSE NULL END AS issue_reason,
        CASE WHEN code = '4548-4' AND source_unit IS NULL THEN 'HBA1C_MISSING_UNIT'
             WHEN code = '4548-4' AND source_unit <> '%' THEN 'HBA1C_UNIT_INCOMPATIBLE'
             WHEN code = '4548-4' AND numeric_value IS NULL THEN 'HBA1C_NON_NUMERIC_VALUE'
             WHEN code = '10834-0' AND source_unit IS NOT NULL AND lower(source_unit) NOT IN ('g/l', 'g/dl') THEN 'UNIT_INCOMPATIBLE_WITH_CODE'
             WHEN code IN ('1742-6', '1920-8', '6768-6') AND source_unit IS NOT NULL AND lower(source_unit) NOT IN ('u/l', '[iu]/l') THEN 'UNIT_INCOMPATIBLE_WITH_CODE'
             WHEN code = '33914-3' AND source_unit IS NOT NULL AND lower(source_unit) <> 'ml/min/{{1.73_m2}}' THEN 'UNIT_INCOMPATIBLE_WITH_CODE'
             ELSE NULL END AS flag_rule,
        'Observation retained with its source unit; excluded from incompatible research calculations.' AS flag_reason,
        (code = '4548-4' AND source_unit = '%' AND numeric_value IS NOT NULL) AS valid_hba1c
      FROM normalized""", [_sql_path(path)])


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def build_pipeline(config: BuildConfig, supplied_key: bytes | None = None) -> dict[str, Any]:
    preflight(config.data_dir)
    config.output_dir.mkdir(parents=True, exist_ok=True)
    key = resolve_secret_key(config.key_file, supplied_key)
    audit = AuditRecorder(key)
    counts: dict[str, dict[str, int]] = {
        name: {"input": 0, "accepted": 0, "rejected": 0, "duplicates_removed": 0, "flagged_records": 0}
        for name in EXPECTED_COLUMNS
    }
    normalized: Counter[str] = Counter()
    unmapped: Counter[str] = Counter()
    temporary_db = config.database_path.with_name(config.database_path.name + ".building")
    for path in (temporary_db, Path(str(temporary_db) + ".wal")):
        if path.exists():
            path.unlink()
    stage: duckdb.DuckDBPyConnection | None = None
    try:
        target = connect_database(temporary_db)
        target.close()
        stage = duckdb.connect(":memory:")
        research_path = _sql_path(temporary_db).replace("'", "''")
        stage.execute(f"ATTACH '{research_path}' AS research")
        stage.execute("SET preserve_insertion_order=true")
        stage.execute("BEGIN TRANSACTION")
        _raw_table(stage, "raw_patients", config.data_dir / "patients.csv")

        counts["patients.csv"]["input"] = int(stage.execute("SELECT COUNT(*) FROM raw_patients").fetchone()[0])
        cursor = stage.execute("SELECT * FROM raw_patients ORDER BY __source_row")
        names = [field[0] for field in cursor.description]
        patient_candidates: dict[str, tuple[int, tuple[str, ...], date]] = {}
        conflicted: set[str] = set()
        for values in cursor.fetchall():
            row = dict(zip(names, values))
            source_row = int(row.pop("__source_row"))
            row = {name: "" if value is None else str(value).strip() for name, value in row.items()}
            try:
                original_id = validate_patient_identifier(row.get("Id"))
            except ValueError:
                audit.add("patients.csv", source_row, "MISSING_OR_INVALID_PATIENT_ID", "rejected", "Required patient identifier is missing or invalid.")
                counts["patients.csv"]["rejected"] += 1
                continue
            if original_id in conflicted:
                audit.add("patients.csv", source_row, "CONFLICTING_PATIENT_ID", "rejected", "Patient ID has conflicting source records.")
                counts["patients.csv"]["rejected"] += 1
                continue
            raw_values = tuple(row.get(column, "") for column in EXPECTED_COLUMNS["patients.csv"])
            previous = patient_candidates.get(original_id)
            if previous is not None:
                if previous[1] == raw_values:
                    audit.add("patients.csv", source_row, "DUPLICATE_PATIENT_ROW", "removed", "Exact repeated patient record removed.")
                    counts["patients.csv"]["rejected"] += 1
                    counts["patients.csv"]["duplicates_removed"] += 1
                    continue
                del patient_candidates[original_id]
                conflicted.add(original_id)
                for conflict_row in (previous[0], source_row):
                    audit.add("patients.csv", conflict_row, "CONFLICTING_PATIENT_ID", "rejected", "Conflicting patient records excluded from the research store.")
                    counts["patients.csv"]["rejected"] += 1
                continue
            try:
                birth_date = parse_calendar_date(row.get("BIRTHDATE"))
                death_date = parse_calendar_date(row.get("DEATHDATE"))
                if birth_date is None or (row.get("DEATHDATE") and death_date is None):
                    raise ValueError("patient date is missing or invalid")
                if death_date is not None and death_date < birth_date:
                    raise ValueError("patient date range is invalid")
            except ValueError:
                audit.add("patients.csv", source_row, "INVALID_PATIENT_DATE", "rejected", "Required patient date is missing or invalid.")
                counts["patients.csv"]["rejected"] += 1
                continue
            patient_candidates[original_id] = (source_row, raw_values, birth_date)
        patient_map = [(original_id, pseudonymize_patient(original_id, key), item[2]) for original_id, item in patient_candidates.items()]
        stage.execute("CREATE TEMP TABLE patient_map (source_id VARCHAR, patient_id VARCHAR, birth_date DATE)")
        insert_many(stage, "INSERT INTO patient_map VALUES", patient_map)
        stage.execute("INSERT INTO research.patients SELECT patient_id, birth_date FROM patient_map")
        counts["patients.csv"]["accepted"] = len(patient_map)
        patient_candidates.clear()
        conflicted.clear()
        stage.execute("DROP TABLE raw_patients")

        for filename, classified, creator in (
            ("conditions.csv", "classified_conditions", _create_classified_conditions),
            ("medications.csv", "classified_medications", _create_classified_medications),
            ("observations.csv", "classified_observations", _create_classified_observations),
        ):
            try:
                creator(stage, config.data_dir / filename)
            except duckdb.Error as exc:
                raise ValueError(f"{filename} could not be parsed strictly. The build stopped without accepting malformed rows.") from exc
            counts[filename]["input"] = int(stage.execute(f"SELECT COUNT(*) FROM {classified}").fetchone()[0])
            issue_cursor = stage.execute(f"SELECT __source_row, issue_rule, issue_reason FROM {classified} WHERE issue_rule IS NOT NULL ORDER BY __source_row")
            while True:
                issue_rows = issue_cursor.fetchmany(10_000)
                if not issue_rows:
                    break
                for source_row, rule, reason in issue_rows:
                    duplicate = str(rule).startswith("DUPLICATE_")
                    audit.add(filename, int(source_row), str(rule), "removed" if duplicate else "rejected", str(reason))
                    counts[filename]["rejected"] += 1
                    if duplicate:
                        counts[filename]["duplicates_removed"] += 1
            if filename != "conditions.csv":
                flag_cursor = stage.execute(f"SELECT __source_row, flag_rule, flag_reason FROM {classified} WHERE issue_rule IS NULL AND flag_rule IS NOT NULL ORDER BY __source_row")
                while True:
                    flag_rows = flag_cursor.fetchmany(10_000)
                    if not flag_rows:
                        break
                    for source_row, rule, reason in flag_rows:
                        audit.add(filename, int(source_row), str(rule), "flagged", str(reason))
                        counts[filename]["flagged_records"] += 1
            counts[filename]["accepted"] = int(stage.execute(f"SELECT COUNT(*) FROM {classified} WHERE issue_rule IS NULL").fetchone()[0])
            if filename == "conditions.csv":
                stage.execute("""INSERT INTO research.conditions
                    SELECT patient_id, start_date, stop_date, code, description
                    FROM classified_conditions WHERE issue_rule IS NULL""")
            elif filename == "medications.csv":
                stage.execute("""INSERT INTO research.medications
                    SELECT patient_id, start_date, stop_date, code, generic_name, contains_metformin,
                           description, interval_valid FROM classified_medications WHERE issue_rule IS NULL""")
                normalized["generic_medication_name"] = int(stage.execute("SELECT COUNT(*) FROM classified_medications WHERE issue_rule IS NULL AND generic_name IS NOT NULL").fetchone()[0])
                unmapped.update({str(code): int(n) for code, n in stage.execute("SELECT code, COUNT(*) FROM classified_medications WHERE issue_rule IS NULL AND generic_name IS NULL GROUP BY code ORDER BY code").fetchall()})
            else:
                stage.execute("""INSERT INTO research.observations
                    SELECT patient_id, observation_date, code, description, value_text, numeric_value,
                           source_unit, canonical_unit, observation_type,
                           (valid_hba1c AND issue_rule IS NULL)
                    FROM classified_observations WHERE issue_rule IS NULL""")
                normalized["10834-0:g/dL_to_g/L"] = int(stage.execute("SELECT COUNT(*) FROM classified_observations WHERE issue_rule IS NULL AND code='10834-0' AND lower(source_unit)='g/dl'").fetchone()[0])
                normalized["enzyme_unit_alias_to_U/L"] = int(stage.execute("SELECT COUNT(*) FROM classified_observations WHERE issue_rule IS NULL AND code IN ('1742-6','1920-8','6768-6') AND lower(source_unit)='[iu]/l'").fetchone()[0])
                unit_mixes = stage.execute("""SELECT code, COUNT(DISTINCT source_unit),
                        COUNT(*) FILTER (WHERE source_unit IS NOT NULL)
                    FROM classified_observations GROUP BY code
                    HAVING COUNT(DISTINCT source_unit) > 1 ORDER BY code""").fetchall()
                code_desc_mix = int(stage.execute("""SELECT COUNT(*) FROM (
                    SELECT code, description FROM classified_observations
                    GROUP BY code, description
                    HAVING COUNT(DISTINCT source_unit) > 1)""").fetchone()[0])
                missing_units = int(stage.execute("SELECT COUNT(*) FROM classified_observations WHERE source_unit IS NULL").fetchone()[0])
                nonnumeric = int(stage.execute("""SELECT COUNT(*) FROM classified_observations
                    WHERE issue_rule IS NULL AND code <> '4548-4'
                      AND value_text IS NOT NULL AND numeric_value IS NULL""").fetchone()[0])
            stage.execute(f"DROP TABLE {classified}")

        for filename, disposition in counts.items():
            if disposition["input"] != disposition["accepted"] + disposition["rejected"]:
                raise RuntimeError(f"Input and output dispositions do not reconcile for {filename}.")
        insert_many(stage, "INSERT INTO research.audit_events VALUES", audit.events)
        stage.execute("COMMIT")
        stage.execute("CHECKPOINT research")
        stage.close()
        stage = None

        result_db = duckdb.connect(str(temporary_db), read_only=True)
        try:
            research = answer_research_question(result_db)
            table_counts = {
                table: int(result_db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("patients", "conditions", "medications", "observations", "audit_events")
            }
        finally:
            result_db.close()
        os.replace(temporary_db, config.database_path)
    except BaseException:
        if stage is not None:
            try:
                stage.execute("ROLLBACK")
            except Exception:
                pass
            stage.close()
        for path in (temporary_db, Path(str(temporary_db) + ".wal")):
            if path.exists():
                path.unlink()
        raise

    summary = {
        "files": counts,
        "normalized_values": dict(sorted(normalized.items())),
        "flagged_by_rule": dict(sorted(audit.flags_by_rule.items())),
        "unmapped_medication_rows_by_code": dict(sorted(unmapped.items())),
        "missing_observation_unit_rows": missing_units,
        "non_numeric_non_hba1c_observation_rows_preserved": nonnumeric,
        "unit_variation": {
            "codes_with_multiple_nonmissing_unit_labels": [
                {"code": code, "distinct_nonmissing_units": int(distinct), "observations_with_unit": int(n)}
                for code, distinct, n in unit_mixes
            ],
            "code_count": len(unit_mixes),
            "code_description_pair_count": code_desc_mix,
        },
        "audit_event_count": len(audit.events),
        "audit_events_by_rule": dict(sorted(audit.by_rule.items())),
        "database_table_rows": table_counts,
        "research_question": {
            "query_available": True,
            "patient_count_release_requires_api": True,
            "minimum_group_size": research.minimum_group_size,
        },
        "database_file": config.database_name,
    }
    audit.write_csv(config.audit_path)
    temporary_summary = config.summary_path.with_name(config.summary_path.name + ".tmp")
    temporary_summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary_summary, config.summary_path)
    return summary

