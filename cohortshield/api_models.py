"""Strict request and response models for the local research API."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


ClinicalCode = Annotated[str, StringConstraints(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9.-]+$")]
GenericName = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9 .'-]*$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LabFilter(StrictModel):
    code: ClinicalCode
    operator: Literal["gt", "gte", "lt", "lte", "eq"]
    value: Decimal
    unit: Annotated[str, StringConstraints(min_length=1, max_length=48)]

    @field_validator("value")
    @classmethod
    def finite_value(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("invalid numeric threshold")
        return value


class AgeFilter(StrictModel):
    reference_date: date
    minimum: int | None = Field(default=None, ge=0, le=120)
    maximum: int | None = Field(default=None, ge=0, le=120)

    @model_validator(mode="after")
    def valid_range(self) -> "AgeFilter":
        if self.minimum is None and self.maximum is None:
            raise ValueError("one age boundary is required")
        if self.minimum is not None and self.maximum is not None and self.maximum < self.minimum:
            raise ValueError("invalid age range")
        return self


class TemporalFilter(StrictModel):
    medication_name: GenericName
    lab_code: ClinicalCode
    relationship: Literal["after", "on_or_after", "before", "on_or_before"]


class FirstMedicationAgeFilter(StrictModel):
    medication_name: GenericName
    minimum_age: int = Field(ge=0, le=120)


class ResearchQueryRequest(StrictModel):
    diagnosis_codes: list[ClinicalCode] = Field(default_factory=list, max_length=20)
    medication_names: list[GenericName] = Field(default_factory=list, max_length=20)
    labs: list[LabFilter] = Field(default_factory=list, max_length=20)
    age: AgeFilter | None = None
    temporal: TemporalFilter | None = None
    first_medication_age: FirstMedicationAgeFilter | None = None

    @model_validator(mode="after")
    def requires_filter(self) -> "ResearchQueryRequest":
        if not (self.diagnosis_codes or self.medication_names or self.labs or self.age or self.temporal or self.first_medication_age):
            raise ValueError("at least one filter is required")
        return self


class ReleaseResponse(StrictModel):
    count: int
    suppressed: Literal[False] = False
    minimum_group_size: Literal[10] = 10


class MetadataResponse(StrictModel):
    diagnoses: list[dict[str, str | None]]
    laboratories: list[dict[str, str | None]]
    generic_medication_names: list[str]


class HealthResponse(StrictModel):
    status: Literal["ok"]


class QualitySummaryResponse(StrictModel):
    input_records: dict[str, int]
    accepted_records: dict[str, int]
    removed_records: dict[str, int]
    rejected_records: dict[str, int]
    flag_events_by_source: dict[str, int] = Field(description="Audit flag-event counts by source; one source row can have multiple events.")
    flagged_records: dict[str, int] = Field(description="Distinct source-row counts with one or more flags, by source.")
    duplicate_observations_removed: int
    reversed_medication_intervals: int
    unknown_patient_references: int
    missing_patient_references: int
    invalid_date_records: int
    missing_observation_units: int
    nonnumeric_non_hba1c_observations_preserved: int
    medication_mapping: dict[str, int]
    incompatible_units_by_code: list[dict[str, str | int]]
