"""FastAPI application with structured queries and mandatory privacy release checks."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import duckdb
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .api_models import (
    HealthResponse, MetadataResponse, QualitySummaryResponse,
    ReleaseResponse, ResearchQueryRequest,
)
from .config import resolve_secret_key
from .privacy_firewall import PrivacyBlocked, PrivacyFirewall, database_version
from .query_engine import (
    AgeCriterion, CohortQuery, FirstMedicationAgeCriterion, LabCriterion,
    TemporalCriterion, cohort_patient_ids, supported_metadata, validate_supported_query,
)


def _database_path(path: Path) -> Path:
    return path.resolve()


def _query_from_request(request: ResearchQueryRequest) -> CohortQuery:
    return CohortQuery(
        diagnosis_codes=tuple(dict.fromkeys(request.diagnosis_codes)),
        medication_names=tuple(dict.fromkeys(request.medication_names)),
        labs=tuple(LabCriterion(lab.code, lab.operator, lab.value, lab.unit) for lab in request.labs),
        age=(AgeCriterion(request.age.reference_date, request.age.minimum, request.age.maximum) if request.age else None),
        temporal=(
            TemporalCriterion(request.temporal.medication_name, request.temporal.lab_code, request.temporal.relationship)
            if request.temporal else None
        ),
        first_medication_age=(
            FirstMedicationAgeCriterion(request.first_medication_age.medication_name, request.first_medication_age.minimum_age)
            if request.first_medication_age else None
        ),
    )


def _reference_query() -> CohortQuery:
    return CohortQuery(
        diagnosis_codes=("44054006",),
        labs=(LabCriterion("4548-4", "gt", 5.7, "%"),),
        temporal=TemporalCriterion("metformin", "4548-4", "after"),
        first_medication_age=FirstMedicationAgeCriterion("metformin", 18),
    )


def _safe_quality_summary(db_path: Path) -> dict[str, object]:
    connection = duckdb.connect(str(db_path), read_only=True)
    try:
        accepted_counts = {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("patients", "conditions", "medications", "observations")
        }
        audit_counts = dict(connection.execute(
            "SELECT rule_id, COUNT(*) FROM audit_events GROUP BY rule_id"
        ).fetchall())
        disposition_counts = connection.execute(
            "SELECT action, source_file, COUNT(*) FROM audit_events "
            "WHERE action IN ('removed','rejected','flagged') GROUP BY action, source_file"
        ).fetchall()
        by_action: dict[str, dict[str, int]] = {"removed": {}, "rejected": {}, "flagged": {}}
        for action, source_file, count in disposition_counts:
            by_action[str(action)][str(source_file)] = int(count)
        removed_by_file = by_action["removed"]
        rejected_by_file = by_action["rejected"]
        unique_flagged_by_file = dict(connection.execute(
            "SELECT source_file, COUNT(DISTINCT safe_row_reference) FROM audit_events "
            "WHERE action='flagged' GROUP BY source_file"
        ).fetchall())
        input_counts = {
            "patients.csv": accepted_counts["patients"] + int(removed_by_file.get("patients.csv", 0)) + int(rejected_by_file.get("patients.csv", 0)),
            "conditions.csv": accepted_counts["conditions"] + int(removed_by_file.get("conditions.csv", 0)) + int(rejected_by_file.get("conditions.csv", 0)),
            "medications.csv": accepted_counts["medications"] + int(removed_by_file.get("medications.csv", 0)) + int(rejected_by_file.get("medications.csv", 0)),
            "observations.csv": accepted_counts["observations"] + int(removed_by_file.get("observations.csv", 0)) + int(rejected_by_file.get("observations.csv", 0)),
        }
        missing_units = int(connection.execute(
            "SELECT COUNT(*) FROM observations WHERE source_unit IS NULL"
        ).fetchone()[0])
        nonnumeric = int(connection.execute(
            "SELECT COUNT(*) FROM observations WHERE code <> '4548-4' "
            "AND value_text IS NOT NULL AND numeric_value IS NULL"
        ).fetchone()[0])
        medication_total = int(connection.execute("SELECT COUNT(*) FROM medications").fetchone()[0])
        mapped = int(connection.execute("SELECT COUNT(*) FROM medications WHERE generic_name IS NOT NULL").fetchone()[0])
        bad_units = [
            {"code": code, "source_unit": unit, "records": int(count)}
            for code, unit, count in connection.execute(
                "SELECT code, COALESCE(source_unit, ''), COUNT(*) FROM observations "
                "WHERE source_unit IS NOT NULL AND canonical_unit IS NULL "
                "GROUP BY code, source_unit ORDER BY code, source_unit"
            ).fetchall()
        ]
        unknown_references = int(audit_counts.get("UNKNOWN_PATIENT_REFERENCE", 0))
        missing_references = int(audit_counts.get("MISSING_PATIENT_REFERENCE", 0))
        invalid_dates = sum(int(audit_counts.get(rule, 0)) for rule in (
            "INVALID_PATIENT_DATE", "INVALID_CONDITION_DATE",
            "INVALID_MEDICATION_DATE", "INVALID_OBSERVATION_DATE",
        ))
        return {
            "input_records": input_counts,
            "accepted_records": {f"{name}.csv": count for name, count in accepted_counts.items()},
            "removed_records": by_action["removed"],
            "rejected_records": by_action["rejected"],
            "flag_events_by_source": by_action["flagged"],
            "flagged_records": {str(source): int(count) for source, count in unique_flagged_by_file.items()},
            "duplicate_observations_removed": int(audit_counts.get("DUPLICATE_OBSERVATION", 0)),
            "reversed_medication_intervals": int(audit_counts.get("MEDICATION_STOP_BEFORE_START", 0)),
            "unknown_patient_references": unknown_references,
            "missing_patient_references": missing_references,
            "invalid_date_records": invalid_dates,
            "missing_observation_units": missing_units,
            "nonnumeric_non_hba1c_observations_preserved": nonnumeric,
            "medication_mapping": {"mapped": mapped, "unmapped": medication_total - mapped},
            "incompatible_units_by_code": bad_units,
        }
    finally:
        connection.close()


def create_app(
    db_path: Path | str = Path("output/cohortshield.duckdb"),
    history_path: Path | str = Path("output/privacy_history.sqlite3"),
    key_file: Path | str = Path(".cohortshield.key"),
    supplied_key: bytes | None = None,
    version: str | None = None,
) -> FastAPI:
    database_file = _database_path(Path(db_path))
    history_file = Path(history_path).resolve()
    secret_key = resolve_secret_key(Path(key_file), supplied_key)
    dataset_version = version or (database_version(database_file) if database_file.is_file() else "unavailable")
    firewall = PrivacyFirewall(history_file, secret_key, dataset_version)

    app = FastAPI(
        title="CohortShield Research API",
        version="0.2.0",
        description=(
            "Structured patient cohort counts with a minimum-size and pairwise "
            "differencing release firewall. Individual records are never returned."
        ),
    )
    app.state.database_path = database_file
    app.state.firewall = firewall

    @app.exception_handler(RequestValidationError)
    async def safe_validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "Invalid request format or unsupported filter."})

    def release(query: CohortQuery) -> ReleaseResponse:
        if not database_file.is_file():
            raise ValueError("Research database is unavailable.")
        connection = duckdb.connect(str(database_file), read_only=True)
        try:
            validate_supported_query(connection, query)
            members = cohort_patient_ids(connection, query)
        finally:
            connection.close()
        count = firewall.release_count(members)
        return ReleaseResponse(count=count)

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        if not database_file.is_file():
            return JSONResponse(status_code=503, content={"detail": "Research service is unavailable."})  # type: ignore[return-value]
        return HealthResponse(status="ok")

    @app.get("/metadata", response_model=MetadataResponse, tags=["metadata"])
    def metadata() -> dict[str, object]:
        if not database_file.is_file():
            raise ValueError("Research database is unavailable.")
        connection = duckdb.connect(str(database_file), read_only=True)
        try:
            return supported_metadata(connection)
        finally:
            connection.close()

    @app.get("/quality/summary", response_model=QualitySummaryResponse, tags=["metadata"])
    def quality_summary() -> dict[str, object]:
        if not database_file.is_file():
            raise ValueError("Research database is unavailable.")
        return _safe_quality_summary(database_file)

    @app.post("/research/query", response_model=ReleaseResponse, tags=["research"])
    def research_query(request: ResearchQueryRequest) -> ReleaseResponse:
        return release(_query_from_request(request))

    @app.post("/research/reference", response_model=ReleaseResponse, tags=["research"])
    def reference_query() -> ReleaseResponse:
        return release(_reference_query())

    @app.exception_handler(PrivacyBlocked)
    async def privacy_block(_: Request, __: PrivacyBlocked) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": "The request cannot be released under current privacy controls."})

    @app.exception_handler(ValueError)
    async def safe_value_error(_: Request, __: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": "The requested filters are not supported."})

    @app.exception_handler(sqlite3.Error)
    async def safe_history_error(_: Request, __: sqlite3.Error) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "Research service is unavailable."})

    @app.exception_handler(duckdb.Error)
    async def safe_database_error(_: Request, __: duckdb.Error) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "Research service is unavailable."})

    return app


app = create_app(
    db_path=os.environ.get("COHORTSHIELD_DB_PATH", "output/cohortshield.duckdb"),
    history_path=os.environ.get("COHORTSHIELD_PRIVACY_HISTORY_PATH", "output/privacy_history.sqlite3"),
    key_file=os.environ.get("COHORTSHIELD_KEY_FILE", ".cohortshield.key"),
)
