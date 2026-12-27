"""Structured, parameterized patient cohort queries for the research store."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import duckdb


OPERATORS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "eq": "="}
TEMPORAL_OPERATORS = {"after": ">", "on_or_after": ">=", "before": "<", "on_or_before": "<="}


@dataclass(frozen=True)
class LabCriterion:
    code: str
    operator: str
    value: Decimal
    unit: str


@dataclass(frozen=True)
class AgeCriterion:
    reference_date: date
    minimum: int | None = None
    maximum: int | None = None


@dataclass(frozen=True)
class TemporalCriterion:
    medication_name: str
    lab_code: str
    relationship: str


@dataclass(frozen=True)
class FirstMedicationAgeCriterion:
    medication_name: str
    minimum_age: int


@dataclass(frozen=True)
class CohortQuery:
    diagnosis_codes: tuple[str, ...] = ()
    medication_names: tuple[str, ...] = ()
    labs: tuple[LabCriterion, ...] = ()
    age: AgeCriterion | None = None
    temporal: TemporalCriterion | None = None
    first_medication_age: FirstMedicationAgeCriterion | None = None

    def has_filter(self) -> bool:
        return bool(
            self.diagnosis_codes or self.medication_names or self.labs or self.age
            or self.temporal or self.first_medication_age
        )


def _age_expression(birth_expr: str, date_expr: str) -> str:
    return f"""(EXTRACT(YEAR FROM {date_expr}) - EXTRACT(YEAR FROM {birth_expr})
        - CASE WHEN strftime({date_expr}, '%m-%d') < strftime({birth_expr}, '%m-%d')
               THEN 1 ELSE 0 END)"""


def _medication_match(alias: str, name: str) -> tuple[str, list[object]]:
    if name == "metformin":
        return f"({alias}.generic_name = ? OR {alias}.contains_metformin = TRUE)", [name]
    return f"{alias}.generic_name = ?", [name]


def cohort_patient_ids(connection: duckdb.DuckDBPyConnection, query: CohortQuery) -> frozenset[str]:
    """Return internal membership only. Public layers must pass it to PrivacyFirewall."""
    if not query.has_filter():
        raise ValueError("At least one supported cohort filter is required.")

    clauses = ["TRUE"]
    params: list[object] = []

    if query.diagnosis_codes:
        placeholders = ",".join("?" for _ in query.diagnosis_codes)
        clauses.append(
            f"EXISTS (SELECT 1 FROM conditions c WHERE c.patient_id=p.patient_id AND c.code IN ({placeholders}))"
        )
        params.extend(query.diagnosis_codes)

    for name in query.medication_names:
        match, match_params = _medication_match("m", name)
        clauses.append(f"EXISTS (SELECT 1 FROM medications m WHERE m.patient_id=p.patient_id AND {match})")
        params.extend(match_params)

    for lab in query.labs:
        operator = OPERATORS.get(lab.operator)
        if operator is None:
            raise ValueError("Unsupported laboratory comparison.")
        clauses.append(f"""EXISTS (
            SELECT 1 FROM observations o WHERE o.patient_id=p.patient_id
              AND o.code=? AND o.numeric_value IS NOT NULL
              AND o.canonical_unit IS NOT NULL AND o.canonical_unit=?
              AND o.numeric_value {operator} ?
        )""")
        params.extend((lab.code, lab.unit, lab.value))

    if query.age is not None:
        expression = _age_expression("p.birth_date", "?")
        if query.age.minimum is not None:
            clauses.append(f"{expression} >= ?")
            params.extend((query.age.reference_date, query.age.reference_date, query.age.minimum))
        if query.age.maximum is not None:
            clauses.append(f"{expression} <= ?")
            params.extend((query.age.reference_date, query.age.reference_date, query.age.maximum))

    if query.temporal is not None:
        relation = TEMPORAL_OPERATORS.get(query.temporal.relationship)
        if relation is None:
            raise ValueError("Unsupported temporal relationship.")
        match, match_params = _medication_match("m", query.temporal.medication_name)
        same_lab_filters = [lab for lab in query.labs if lab.code == query.temporal.lab_code]
        measurement_clauses: list[str] = []
        measurement_params: list[object] = []
        for lab in same_lab_filters:
            operator = OPERATORS.get(lab.operator)
            if operator is None:
                raise ValueError("Unsupported laboratory comparison.")
            measurement_clauses.append(f"o.canonical_unit=? AND o.numeric_value {operator} ?")
            measurement_params.extend((lab.unit, lab.value))
        measurement_sql = " AND " + " AND ".join(measurement_clauses) if measurement_clauses else ""
        clauses.append(f"""EXISTS (
            SELECT 1 FROM observations o
            WHERE o.patient_id=p.patient_id AND o.code=?
              AND o.numeric_value IS NOT NULL AND o.canonical_unit IS NOT NULL
              {measurement_sql}
              AND o.observation_date {relation} (
                  SELECT MIN(m.start_date) FROM medications m
                  WHERE m.patient_id=p.patient_id AND {match}
              )
        )""")
        params.extend((query.temporal.lab_code, *measurement_params, *match_params))

    if query.first_medication_age is not None:
        criterion = query.first_medication_age
        match, match_params = _medication_match("m", criterion.medication_name)
        first_start = f"(SELECT MIN(m.start_date) FROM medications m WHERE m.patient_id=p.patient_id AND {match})"
        clauses.append(f"{first_start} IS NOT NULL")
        clauses.append(f"{_age_expression('p.birth_date', first_start)} >= ?")
        params.extend((*match_params, *match_params, *match_params, criterion.minimum_age))

    sql = "SELECT p.patient_id FROM patients p WHERE " + " AND ".join(clauses)
    rows = connection.execute(sql, params).fetchall()
    return frozenset(str(row[0]) for row in rows)


def supported_metadata(connection: duckdb.DuckDBPyConnection) -> dict[str, object]:
    diagnoses = connection.execute(
        "SELECT DISTINCT code, description FROM conditions WHERE description IS NOT NULL ORDER BY code, description"
    ).fetchall()
    labs = connection.execute(
        "SELECT DISTINCT code, description, canonical_unit FROM observations "
        "WHERE canonical_unit IS NOT NULL AND numeric_value IS NOT NULL "
        "ORDER BY code, description, canonical_unit"
    ).fetchall()
    medications = connection.execute(
        "SELECT DISTINCT generic_name FROM medications WHERE generic_name IS NOT NULL ORDER BY generic_name"
    ).fetchall()
    return {
        "diagnoses": [{"code": code, "description": description} for code, description in diagnoses],
        "laboratories": [
            {"code": code, "description": description, "canonical_unit": unit}
            for code, description, unit in labs
        ],
        "generic_medication_names": [row[0] for row in medications],
    }


def validate_supported_query(connection: duckdb.DuckDBPyConnection, query: CohortQuery) -> None:
    """Reject filters outside the data-backed allowlists without echoing input."""
    diagnosis_codes = {row[0] for row in connection.execute("SELECT DISTINCT code FROM conditions").fetchall()}
    medication_names = {
        row[0] for row in connection.execute(
            "SELECT DISTINCT generic_name FROM medications WHERE generic_name IS NOT NULL"
        ).fetchall()
    }
    lab_pairs = {
        (row[0], row[1]) for row in connection.execute(
            "SELECT DISTINCT code, canonical_unit FROM observations "
            "WHERE numeric_value IS NOT NULL AND canonical_unit IS NOT NULL"
        ).fetchall()
    }
    if any(code not in diagnosis_codes for code in query.diagnosis_codes):
        raise ValueError("Unsupported diagnosis filter.")
    names = list(query.medication_names)
    if query.temporal:
        names.append(query.temporal.medication_name)
    if query.first_medication_age:
        names.append(query.first_medication_age.medication_name)
    if any(name not in medication_names for name in names):
        raise ValueError("Unsupported medication filter.")
    if any((lab.code, lab.unit) not in lab_pairs for lab in query.labs):
        raise ValueError("Unsupported laboratory code or canonical unit.")
    if query.temporal and not any(code == query.temporal.lab_code for code, _ in lab_pairs):
        raise ValueError("Unsupported temporal laboratory code.")
