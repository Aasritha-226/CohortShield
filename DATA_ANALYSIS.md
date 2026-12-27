# CohortShield data analysis

## Status and scope

This report describes aggregate checks of the four CSV files and the research calculation required by the official Dumroo Hackathon 2026 Problem 3 statement. The CSV files were read without modifying them. No patient-level values or identifiers are reproduced here.

## Files and relationships

| File | Rows (excluding header) | Columns | Key relationship |
|---|---:|---:|---|
| `patients.csv` | 3,539 | 25 | One patient per `Id` in this extract |
| `conditions.csv` | 35,874 | 6 | `PATIENT` references `patients.Id` |
| `medications.csv` | 371,210 | 13 | `PATIENT` references `patients.Id` |
| `observations.csv` | 1,480,409 | 8 | `PATIENT` references `patients.Id` |

All patient references in conditions, medications, and observations matched a patient row (zero unknown patient references in each file). Encounter identifiers are present in the clinical files; they are not needed to establish the patient foreign-key relationship.

## Missing values, duplicates, and dates

Missing values are empty cells. Counts below are per column, not mutually exclusive records.

| File | Missing columns and counts | Exact duplicate rows | Invalid date values | Reversed date ranges |
|---|---|---:|---:|---:|
| `patients.csv` | `DEATHDATE` 2,000; `DRIVERS` 55; `PASSPORT` 104; `PREFIX` 60; `SUFFIX` 3,477; `MAIDEN` 2,424; `MARITAL` 292; `ZIP` 1,660 | 0 | 0 | 0 |
| `conditions.csv` | `STOP` 22,007 | 0 | 0 | 0 |
| `medications.csv` | `STOP` 11,819; `REASONCODE` 83,270; `REASONDESCRIPTION` 83,270 | 0 | 0 | 70 |
| `observations.csv` | `ENCOUNTER` 69,531; `UNITS` 51,831 | 1,249 | 0 | Not applicable |

Dates and timestamps were checked as ISO values. For the research question, timestamp values were reduced to the calendar date written at the start of the value, as the problem statement requires. A reversed range means a non-empty `STOP` earlier than `START`; the 70 such rows occur in medications. Empty stop dates are not treated as invalid because an ongoing record can legitimately have no end date. No invalid non-empty date values were found.

The 1,249 observation duplicates are exact row repeats across all eight columns. They should be flagged and reviewed before analysis; deduplicating exact copies is reasonable for event counts, provided the original rows remain auditable. Do not merge records that merely share a patient, code, date, or value.

## Relevant clinical concepts found

The following exact code-description pairs occur in the supplied data:

| File | Code | Description | Rows |
|---|---|---|---:|
| Conditions | `44054006` | Diabetes | 382 |
| Conditions | `15777000` | Prediabetes | 1,516 |
| Medications | `860975` | 24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet | 28,065 |
| Observations | `4548-4` | Hemoglobin A1c/Hemoglobin.total in Blood | 31,234 |

Other diabetes-related condition descriptions exist, including complications and diabetes subtypes. They should not automatically be treated as the exact `Diabetes` code unless the PDF explicitly defines a broader diabetes cohort. Prediabetes is also a separate code and must not be silently included as diabetes. The A1c code above is distinct from hemoglobin measurements that do not measure glycated hemoglobin.

## Measurement units

The initial check grouped observations by exact code and description and found no observation code-description pair with more than one non-empty unit label. A second check grouped by code alone and found five codes with mixed units:

| Code | Source unit counts | Pipeline handling |
|---|---|---|
| `10834-0` | `g/L`: 12,773; `g/dL`: 10 | Convert `g/dL` values to canonical `g/L` by multiplying by 10. |
| `1742-6` | `U/L`: 14,574; `[iU]/L`: 10 | Normalize the `[iU]/L` unit label to `U/L`; no numeric conversion. |
| `1920-8` | `U/L`: 14,574; `[iU]/L`: 10 | Normalize the `[iU]/L` unit label to `U/L`; no numeric conversion. |
| `6768-6` | `U/L`: 14,574; `[iU]/L`: 10 | Normalize the `[iU]/L` unit label to `U/L`; no numeric conversion. |
| `33914-3` | `mL/min/{1.73_m2}`: 17,164; `mL/min`: 14,640 | Keep indexed values in canonical units. Retain unindexed values with their source unit and flag them as incompatible; no body-surface-area value is available to convert them. |

There are 51,831 observations with a missing unit overall. Missing units are kept as missing, not guessed. For HbA1c code `4548-4`, all 31,234 rows have `%` units and a numeric value. Only those percentage measurements are eligible for the reference HbA1c query.

## Cleaning rules to apply before cohort analysis

1. Keep source CSVs immutable and record all transformations in derived outputs.
2. Trim whitespace for matching and treat empty strings as missing; preserve original values in the source.
3. Parse dates strictly. Flag the 70 medication intervals with `STOP < START` and exclude them from interval-duration logic. Keep their `START` dates eligible for the official first-metformin-date rule. Do not invent corrected dates.
4. Remove exact duplicate observation rows only from derived event-level analysis, while retaining an audit count. Avoid broad de-duplication on partial keys.
5. Keep missing end dates as open-ended records when the study rules permit; do not substitute a date without a stated rule.
6. Use exact code matching for diabetes, metformin, and A1c unless the official statement says to include additional codes or descriptions.
7. For A1c, validate units and parse numeric values. Exclude or separately report missing, non-numeric, or incompatible-unit values; do not infer units from value magnitude alone.
8. Enforce patient references against the patient table. Current result: zero unknown references in all three clinical tables.
9. Use patient-level grouping for a patient-level research question, and define date boundaries, baseline/follow-up selection, and missing-measure handling exactly as the PDF specifies.

## Pipeline implementation decisions

- The persistent patient table keeps only the pseudonymous ID and birth date required by the age check. Names, contact details, IDs, payer data, encounter IDs, and coordinates are not stored.
- Reversed medication intervals are retained and flagged. Their `START` remains usable for the question's first metformin date; the `interval_valid` field is false for those rows.
- Combination medication descriptions containing metformin can qualify for the metformin query, even when the full combination's generic mapping is unresolved. Unmapped rows remain visibly unmapped in aggregate summary counts.
- Observation unit profiles are calculated both by code and by code-description pair. The pair-level profile found no multi-unit pair; the code-only profile found the five mixes shown above.
- Audit output contains keyed row references and fixed reasons, never source IDs or row contents. Rejected/removed rows are audited individually; accepted rows flagged for review stay in the database and are counted as overlapping flags.

## Verified Phase 1 pipeline run

The native DuckDB pipeline was run against the supplied files. Every disposition reconciled (`accepted + rejected = input`):

| File | Input rows | Accepted rows | Rejected rows | Exact duplicates removed | Flagged rows |
|---|---:|---:|---:|---:|---:|
| Patients | 3,539 | 3,539 | 0 | 0 | 0 |
| Conditions | 35,874 | 35,874 | 0 | 0 | 0 |
| Medications | 371,210 | 371,210 | 0 | 0 | 70 |
| Observations | 1,480,409 | 1,479,160 | 1,249 | 1,249 | 14,640 |
| **Total** | **1,891,032** | **1,889,783** | **1,249** | **1,249** | **14,710** |

The 70 medication flags are reversed intervals. Their start dates remain in the research table and were used normally by the first-metformin-date query. The 14,640 observation flags are the unindexed `mL/min` values for code `33914-3`; they are retained with their source unit and excluded from calculations that require a compatible unit. Flags overlap accepted rows, so do not add the flag count to input or rejected totals.

The pipeline preserved 108,308 nonnumeric non-HbA1c observation values and 51,831 observations with no unit. HbA1c records were numeric and used `%` in this dataset. The initial Phase 1 mapper recognized 28,065 metformin records. Phase 2 added a reviewed allowlist for single-ingredient descriptions, while leaving combination products and ambiguous labels unmapped. In the final isolated rebuild, 314,482 medication rows had a supported generic mapping and 56,728 remained unmapped. This is 84.7% mapped coverage. Ten `g/dL` values were normalized to `g/L`, and 30 `[iU]/L` labels were normalized to `U/L`.

The built research database contains 3,539 patients, 35,874 conditions, 371,210 medications, and 1,479,160 deduplicated observations. Its research query returned **66**. The audit output contains 15,959 events: 1,249 duplicate removals, 70 interval flags, and 14,640 unit flags.

## Required research answer

**Answer: 66 patients.** This is the number of distinct patients that meet all three conditions in the problem statement:

1. Their first metformin date is the earliest `START` calendar date among medication rows whose code or drug description identifies metformin. The data contains 28,065 matching medication rows and 215 patients with a usable first date. None of these rows has a missing or invalid `START`.
2. They were at least 18 years old on that date and had the exact condition code `44054006` with description `Diabetes`. The condition is allowed to occur on any date, as instructed. The 215 patients with a first metformin date were all adults at that date and all had this exact diagnosis; there are 382 patients with the exact diagnosis in the full condition file.
3. They had at least one observation with LOINC code `4548-4`, unit `%`, and numeric value strictly greater than `5.7`, on a calendar day later than their first metformin date. The HbA1c code has 31,234 rows; 9,563 are later than the first metformin date, and 658 of these rows are above 5.7%. Those rows belong to 66 distinct patients.

The comparison is strictly `observation calendar date > first metformin calendar date`. An HbA1c on the same date does not count. A value equal to `5.7` does not count. The final answer counts patients once even if they have multiple qualifying measurements. Exact duplicate observation rows do not change this at-least-one patient count.

The computation uses the input files and rules; it does not store the result or patient IDs as constants. Age is calculated from the patient's birth date and first metformin calendar date, with birthday boundaries handled explicitly.

## Privacy and reproducibility

This report contains aggregate counts and clinical code descriptions only. Patient identifiers and direct identifiers are not printed. A privacy check confirmed that all stored patient keys match the local HMAC map, no source IDs appear in patient-key columns, no direct-identifier columns are present, and no exact tested direct-identifier strings occur in derived text. The key is absent from the audit and summary outputs.

Git was initialized locally with no remote. `git check-ignore` confirmed the four source CSVs, generated output folder, local key file, and virtual environment are ignored. No commit or push was made.

At the end of Phase 1, the project metadata incorrectly required Python 3.11 even though the workspace provided Python 3.10.11. Phase 2 verified the declared dependency set and tests under Python 3.10.11 and lowered the supported minimum to Python 3.10.

## Phase 2 review and final verification

### Measurement and medication review

The incompatible-unit total is entirely code `33914-3`, source unit `mL/min`, with 14,640 rows. These values are retained for review with a null canonical unit. They cannot satisfy a numeric filter. For the other mixed-unit codes:

| Code | Source category and count | Classification |
|---|---|---|
| `10834-0` | `g/L`: 12,773; `g/dL`: 10 | Convertible equivalent representations. The `g/dL` number is multiplied by 10 and stored in `g/L`. |
| `1742-6` | `U/L`: 14,574; `[iU]/L`: 10 | Equivalent unit labels. The alias becomes `U/L`; no numeric conversion. |
| `1920-8` | `U/L`: 14,574; `[iU]/L`: 10 | Equivalent unit labels. The alias becomes `U/L`; no numeric conversion. |
| `6768-6` | `U/L`: 14,574; `[iU]/L`: 10 | Equivalent unit labels. The alias becomes `U/L`; no numeric conversion. |
| `33914-3` | `mL/min/{1.73_m2}`: 17,164; `mL/min`: 14,640 | The unindexed unit is incompatible with the indexed unit. No conversion is possible without body-surface-area data. |

The generic mapper accepts a description only when it has exactly one ingredient from the reviewed allowlist and no combination separator. It does not infer an ingredient from an unfamiliar label. The final mapping is 314,482 of 371,210 medication records; 56,728 stay unmapped. Metformin-containing combination prescriptions can still establish the first metformin date without being falsely assigned a single generic ingredient.

### Query and API verification

The reusable query engine supports diagnosis codes, generic medication names, lab numeric comparisons with canonical units, age minimum/maximum at an explicit reference date, temporal lab-to-first-medication relationships, and minimum age at first medication. It compiles only fixed SQL shapes with bound values and allowlisted operators. `EXISTS` clauses return each patient at most once. When a temporal relationship and lab threshold target the same lab code, the threshold applies to that same observation. A synthetic regression case where a high lab occurs before medication and a lower lab occurs after medication confirmed this boundary.

The compulsory question was rerun through `POST /research/reference` on a newly built isolated database with a fresh privacy history. It returned 66. Repeating the identical query returned 66 again, as identical membership has zero set difference. The pipeline build summary no longer contains this count; research count releases go through the API Firewall.

The synthetic demo produced a released reference count of 18 and flexible count of 18. It blocked a five-person cohort and a 20-to-12 nested cohort differencing attempt with the same generic 403 response. It rejected an arbitrary SQL field with HTTP 422. Its bad-input build counted one each of an impossible date, unknown patient, incompatible HbA1c unit, duplicate observation, and reversed medication interval. These are synthetic counts, not official-data results.

### Firewall and deployment assumptions

The Firewall blocks cohorts below 10 and compares HMAC-derived internal member tokens in both directions against every prior released cohort for the same DuckDB file hash. A nonzero difference below 10 blocks release. SQLite `BEGIN IMMEDIATE` makes membership comparison and history insertion atomic across concurrent requests. History is separate from API output and persists across process restarts. There is no public clear or bypass route.

The prototype assumes a trusted local user, protected filesystem ACLs, and loopback access. It has no authentication. Pairwise differencing checks do not provide formal differential privacy and can miss inference across multiple queries, collusion, external data, or prior knowledge. Repeated queries can grow history, and legitimate small-difference queries can be blocked. The pseudonymized database remains sensitive.

The aggregate privacy check examined 3,539 source patient IDs and 27,509 long direct-identifier literals against output/report text, checked the database patient and audit schemas, and checked 11 derived/report artifacts. It found zero exact identifier matches, zero key matches, and zero leftover `.tmp`, `.wal`, or `.shm` database artifacts. The check reports only totals; it never prints a source value. Encounter and payer fields are absent from the persistent table schemas.

### Python support and test results

The code uses Python 3.10 syntax, so the declared minimum is now Python 3.10. The pipeline, FastAPI, Pydantic, Uvicorn, and tests ran under the workspace's Python 3.10.11. Final test run: 25 passed. The test process emitted two dependency deprecation warnings from the current Starlette/HTTPX integration; no test failed.

## Phase 3 dashboard verification

The Streamlit dashboard has five sections: Command Center, Research Studio, Data Quality Observatory, Privacy Attack Lab, and Trust & Transparency. It calls the FastAPI service only; it does not open DuckDB. Source totals and data-quality numbers use the approved `/quality/summary` response, while query options use `/metadata`. Research results are requested only after the user clicks the Run control and are not cached.

The Privacy Attack Lab uses the production Firewall class with random-key synthetic cohorts and temporary, separate SQLite histories. Reset clears only synthetic UI state. The lab demonstrates minimum-size blocking, nested differencing, equal-size membership differences, identical-query acceptance, and unsupported SQL rejection using synthetic inputs.

The PowerShell startup script successfully started or recognized Uvicorn and Streamlit against the already processed `output/phase2-final` database without rebuilding source CSVs. A Streamlit `AppTest` clicked the official preset against a fresh isolated API history and received the released count **66**. All five pages loaded without exceptions in offline smoke tests. The complete test suite now has **31 passing tests**, including API-client error handling and synthetic simulation isolation.

The backend and dashboard HTTP health routes returned successfully. No browser automation or screenshot inspection tool was available, so visual screenshot review remains pending. The app uses a restrained navy/teal/white theme with amber quality indicators and Plotly aggregate charts; the actual rendered layout has not been visually inspected in a browser.

## Dashboard polish review

The navigation cause was confirmed in source: Streamlit auto-discovers a sibling `pages/` directory, while `dashboard/app.py` also owns a custom navigation radio. Page renderers now live in `dashboard/views/`, leaving one custom navigation system. The original CSV files and clinical query semantics are unchanged.

The quality summary API now reports removed, rejected, and flagged aggregate counts separately by source. Accepted + removed + rejected reconciles to input per source. Flagged rows are presented separately because those flags can overlap accepted records. The dashboard uses the requested navy and teal palette, a shield logo, compact page heroes, equalized metric cards, explicit release status, readable charts, and expandable technical explanations. Research responses are still shown only after an explicit submission and blocked responses do not display counts.

The Attack Lab now has a scenario selector and visual synthetic member grids. The 18-versus-17 nested cohort example and equal-sized changed-membership example use the production `PrivacyFirewall` against random-key temporary histories. Those invented membership examples are separate from official data and do not touch persistent research history.

For this polish pass, in-process calls to the FastAPI route functions against the existing processed database and a fresh temporary Firewall history returned a released official reference count of **66**; a custom query released; a small or differenced query was blocked; and arbitrary SQL was rejected. This route-level check did not use HTTP and reused the existing database; only the privacy history was fresh and isolated.

Test status for the polish pass: 11 pipeline tests passed; 13 Phase 2 tests passed with the HTTP `TestClient` test deselected; 5 dashboard API-client and synthetic-Firewall tests passed. The full collection contains 33 tests, but the 3 Streamlit AppTest checks and 1 FastAPI HTTP test could not complete in this Windows workspace. A minimal Python `socket.socketpair()` also stalled in `socket.accept()`, preventing Streamlit's local test runner and server from starting. Browser inspection and 1366×768 / 1920×1080 screenshots were not performed. See the dated entry in `AI_LOG.md` for the exact scope and errors.

## Quality-summary reconciliation follow-up

The current read-only aggregate summary from the existing processed database reconciles **1,891,032 input = 1,889,783 accepted + 1,249 removed + 0 rejected**. The removed count includes the 1,249 exact observation duplicates. The quality API exposes event counts separately from distinct flagged source rows: **14,710 flag events** and **14,710 unique flagged rows** for this dataset (70 reversed medication intervals and 14,640 incompatible-unit observation events). A source row can have multiple flag events, so the dashboard displays both quantities separately.

The previous UI treated missing fields from an older API process as empty dictionaries and displayed their totals as zero. It now marks missing or inconsistent fields as unavailable, shows known duplicate removals separately, and labels any unclassified nonaccepted rows instead of assigning them to rejected or removed. This workspace had no listener on ports 8000, 8001, 8501, or 8502 during the check; the user's running service response could not be queried here. The current local database was only read; it was not rebuilt.
