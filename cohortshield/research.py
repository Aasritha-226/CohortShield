"""Compulsory research question routed through the reusable cohort engine."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import duckdb

from .query_engine import CohortQuery, FirstMedicationAgeCriterion, LabCriterion, TemporalCriterion, cohort_patient_ids


@dataclass(frozen=True)
class ResearchResult:
    count: int | None
    suppressed: bool
    minimum_group_size: int


def reference_query() -> CohortQuery:
    return CohortQuery(
        diagnosis_codes=("44054006",),
        labs=(LabCriterion("4548-4", "gt", Decimal("5.7"), "%"),),
        temporal=TemporalCriterion("metformin", "4548-4", "after"),
        first_medication_age=FirstMedicationAgeCriterion("metformin", 18),
    )


def answer_research_question(connection: duckdb.DuckDBPyConnection, minimum_group_size: int = 10) -> ResearchResult:
    count = len(cohort_patient_ids(connection, reference_query()))
    if count < minimum_group_size:
        return ResearchResult(count=None, suppressed=True, minimum_group_size=minimum_group_size)
    return ResearchResult(count=count, suppressed=False, minimum_group_size=minimum_group_size)

