# CohortShield

CohortShield is a Python clinical research pipeline, FastAPI service, and five-page Streamlit dashboard. It validates and normalizes the four clinical CSV files, writes a pseudonymized DuckDB store, and releases cohort counts through a persistent Privacy Firewall. The dashboard communicates only with the API and never opens DuckDB.

## Problem statement and project goal

This project addresses **Dumroo Hackathon 2026, Problem 3: Mini Clinical Data Platform**. The goal is to turn supplied patient, condition, medication, and observation CSVs into a clean research store, then let a researcher ask aggregate cohort questions without exposing patient-level rows.

The required reference question counts distinct adults who had the exact diabetes diagnosis (SNOMED `44054006`), were at least 18 on their earliest metformin prescription date, and had an HbA1c result (LOINC `4548-4`) greater than 5.7% on a strictly later calendar day. The query uses the supplied rules and the Privacy Firewall; the result is not embedded in code.

## Original innovation

CohortShield combines a reproducible clinical ingestion pipeline with a **patient-membership-aware release firewall**. For each released aggregate, the firewall keeps keyed internal membership tokens in a separate SQLite history. Before another aggregate is released, it checks whether either directional difference against a prior cohort contains 1–9 members. A small difference is blocked even if both cohort sizes pass the minimum threshold. Identical membership is allowed. Synthetic demonstrations exercise the production firewall class with separate temporary histories.

This is a practical differencing-risk heuristic. It is not formal differential privacy and does not guarantee anonymity.

## Architecture

```mermaid
flowchart LR
    CSV[Four supplied CSV files] --> PIPE[Python validation and normalization]
    PIPE -->|HMAC pseudonyms| DB[(DuckDB research store)]
    API[FastAPI] --> DB
    API <--> HIST[(SQLite release history)]
    API -->|approved aggregate responses| UI[Streamlit and Plotly dashboard]
    UI -->|structured query only| API
```

The pipeline owns data loading; FastAPI owns query execution and release decisions; the dashboard only calls FastAPI. DuckDB and SQLite files stay local and are excluded from Git.

## Dataset acquisition and attribution

For the hackathon workflow, obtain the four CSV files (`patients.csv`, `conditions.csv`, `medications.csv`, and `observations.csv`) from the official challenge materials and place them together in a local folder such as `data/`. The pipeline validates the expected columns and reports a safe error if a file is missing or structurally incompatible. To use another copy, pass its folder to `--data`; do not rename columns to make a mismatched extract appear compatible.

The challenge data is attributed to the **Synthea Coherent Data Set**, managed by The MITRE Corporation and published under the Creative Commons Attribution 4.0 International License. See the [dataset registry entry](https://registry.opendata.aws/synthea-coherent-data/) and [CC BY 4.0 terms](https://creativecommons.org/licenses/by/4.0/). The public registry may offer a larger or different snapshot than the challenge’s four-file extract. Use the challenge-supplied extract to reproduce the challenge result; a different snapshot can produce different counts.

Do not add downloaded CSVs to this repository. Dataset acquisition and storage are local steps; the README does not redistribute the records.

## Requirements

- Python 3.10 or later. Python 3.10.11 was verified with the declared runtime packages.
- DuckDB, FastAPI, Pydantic, Uvicorn, Streamlit, and Plotly (installed from `requirements.txt`)
- Pytest and HTTPX (installed with the test extra)

## Setup on Windows PowerShell

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -e ".[test]"
```

Python 3.10 is the minimum because the code uses Python 3.10 union type syntax. The complete dependency set, including Streamlit and Plotly, is installed and verified under Python 3.10.11.

## Build

From the project folder, run:

```powershell
python -m cohortshield build --data data --output output/phase2-final
```

For a separately supplied CSV folder, substitute its path while keeping the output directory aligned with the launcher defaults:

```powershell
python -m cohortshield build --data "D:\clinical-csv" --output output/phase2-final
```

Optional `--output` and `--key-file` arguments change the output and local secret paths; if you choose a different output directory, pass its database/history locations to `run_dashboard.ps1` or configure them for the manual API command. The build summary does not include an unfirewalled research count; use the API for research releases.

The command creates:

- `output/phase2-final/cohortshield.duckdb`: connected tables with pseudonymous patient keys and only research-relevant fields.
- `output/phase2-final/audit_events.csv`: rejected, removed, or flagged rows, with keyed row references and fixed rule explanations. It contains no source patient identifiers or raw row values.
- `output/phase2-final/build_summary.json`: aggregate counts and normalization outcomes. It states that research count release requires the API.
- `.cohortshield.key`: a randomly generated 256-bit HMAC key if `COHORTSHIELD_HMAC_KEY` is unset and no key file exists.

The database is built in a temporary output file and atomically replaces the previous database after success. Raw identifiable staging tables are never written to the persistent database. Output files and the local key are ignored by Git.

## Code layout

- `config.py`: paths and HMAC key loading or generation.
- `validation.py`: required schemas, strict date helpers, and patient-key checks.
- `privacy.py`: stable HMAC pseudonyms and keyed audit row references.
- `normalization.py`: reusable medication and observation-unit rules.
- `bulk_ingestion.py`: one-file-at-a-time native DuckDB scans, audit classification, and clean persistence.
- `ingestion.py`: small public import wrapper for the pipeline.
- `database.py`: persistent table definitions and batched writes.
- `auditing.py`: safe row events and audit CSV output.
- `query_engine.py`: parameterized structured cohort query compiler and allowlists.
- `privacy_firewall.py`: minimum size, persistent pairwise membership checks, and dataset versioning.
- `api.py` and `api_models.py`: FastAPI routes, strict Pydantic models, and safe errors.
- `research.py`: compulsory reference question using the reusable query engine.
- `dashboard/app.py`: one custom sidebar navigation system.
- `dashboard/views/`: five page renderers; this folder name avoids Streamlit's automatic `pages/` discovery.
- `dashboard/theme.py` and `dashboard/api_client.py`: shared accessible styling and safe API calls.
- `run_dashboard.ps1`: starts the local API and dashboard against an existing processed database.
- `cli.py` and `__main__.py`: command-line interface.

## Privacy and key handling

Patient identifiers are replaced with full HMAC-SHA256 pseudonyms before clinical rows are persisted. The same secret produces stable pseudonyms across all four tables and across runs. Keep the same secret to keep the same pseudonyms. A different secret produces different pseudonyms.

You can provide the key through the `COHORTSHIELD_HMAC_KEY` environment variable or a local key file. The local key file is created with restrictive POSIX permissions where supported; on Windows, protect it with the account's filesystem ACL. Back up the key securely if stable pseudonyms are needed after moving the project. Do not include the key in a submission.

Pseudonymization is not full anonymization. The derived database contains detailed clinical records linked by stable pseudonyms and must still be protected as sensitive data.

## Validation and normalization rules

- Required files and required schema columns are checked before outputs are built. DuckDB reads CSV fields as strings, so clinical codes stay strings.
- DuckDB scans and classifies one input file at a time in a separate in-memory connection. A structurally malformed CSV aborts the build with a safe message; it is never silently skipped or published as a partial database.
- Patient rows with invalid required dates or identifiers are rejected. Exact repeated patient records are removed. If one patient ID has conflicting records, all rows for that ID are excluded. Child rows with missing or unknown patient references are rejected.
- Dates and ISO timestamps are strictly parsed. The calendar date written in the source is retained; timezone offsets are validated but never applied to shift the date. Empty `STOP` values remain `NULL`.
- Medication intervals with `STOP < START` stay available for the first-start rule, are marked `interval_valid=false`, and receive an audit flag. Their `START` dates remain eligible for the official question.
- Exact duplicate observation rows are removed when all eight source fields match, using DuckDB partitioning over those fields. Partial-key matches are retained.
- Generic medication names come from a reviewed ingredient allowlist. A description is mapped only when exactly one known ingredient is present; combination products and unfamiliar labels remain unmapped. Metformin-containing combinations still count for the first-metformin rule without asserting a single generic ingredient. Unmapped medication rows are counted by code without inventing names.
- Observation units are profiled by code. For LOINC `10834-0`, `g/dL` is converted to canonical `g/L` by multiplying the value by 10. For `1742-6`, `1920-8`, and `6768-6`, `[iU]/L` is treated as a unit-label alias for `U/L`. For `33914-3`, unindexed `mL/min` cannot be converted to the indexed unit without body-surface-area information, so the original observation is retained and flagged as incompatible. HbA1c code `4548-4` requires a numeric value and `%` unit for the reference query. Other nonnumeric and unitless observations remain in the database where they can be legitimate.
- Audit counts distinguish accepted and rejected dispositions. `accepted + rejected = input` per file. Duplicate removals are a subset of rejected records. Flags overlap accepted records because flagged records remain in the database.

## Structured research queries

`POST /research/query` supports diagnosis codes, generic medication names, numeric lab comparisons with canonical units, age ranges at an explicit date, temporal lab relationships to the first prescription of a medication, and minimum age at first medication. Filter groups are joined with AND. Each filter is implemented with `EXISTS`, so repeated source events do not multiply a patient. SQL operators come from an allowlist; all data values use bound parameters. User-supplied SQL, patient identifiers, unsupported fields, and unsupported clinical code/unit pairs are rejected.

Only observations with a numeric value and canonical unit can participate in numerical comparisons. Data-backed lab code/unit pairs are checked before query execution. `POST /research/reference` runs the compulsory rule through the same Firewall as general queries: exact diagnosis `44054006`, at least 18 on earliest metformin start date, and an HbA1c (`4548-4`) above `5.7%` on a strictly later calendar date. The source date is retained as written. Counts below 10, including zero, are blocked. The supplied dataset yields 66 through a fresh isolated API history; the value is not hardcoded.

## API and Firewall behavior

Start the local API against an explicit database and history file:

```powershell
$env:COHORTSHIELD_DB_PATH = "output/phase2-final/cohortshield.duckdb"
$env:COHORTSHIELD_PRIVACY_HISTORY_PATH = "output/phase2-final/privacy_history.sqlite3"
$env:COHORTSHIELD_KEY_FILE = ".cohortshield.key"
python -m uvicorn cohortshield.api:app --host 127.0.0.1 --port 8000
```

Swagger documentation is at `http://127.0.0.1:8000/docs`. Available routes:

| Method and route | Output |
|---|---|
| `GET /health` | Readiness only. |
| `GET /metadata` | Safe descriptions and supported diagnosis/lab codes, canonical units, and generic medication names; no counts. |
| `GET /quality/summary` | Approved aggregate input, accepted, removed, rejected, flag-event, distinct-flagged-record, and normalization totals. Dispositions reconcile; flags remain separate. |
| `POST /research/query` | A filtered count, or the fixed generic privacy block response. |
| `POST /research/reference` | The compulsory question using the same release control. |

Example request:

```json
{
  "diagnosis_codes": ["44054006"],
  "medication_names": ["metformin"],
  "labs": [{"code": "4548-4", "operator": "gt", "value": 5.7, "unit": "%"}],
  "age": {"reference_date": "2024-01-01", "minimum": 18, "maximum": 80},
  "temporal": {"medication_name": "metformin", "lab_code": "4548-4", "relationship": "after"},
  "first_medication_age": {"medication_name": "metformin", "minimum_age": 18}
}
```

The Firewall checks all prior released patient sets for the current database file version. If either directional set difference is 1 through 9, the new result is blocked. It compares actual HMAC-derived member tokens, not counts. Identical membership is allowed. History is stored separately in SQLite, survives restart, and is protected by a single atomic `BEGIN IMMEDIATE` transaction. It stores no query text or source identifiers. There is no endpoint to clear history.

The prototype assumes a trusted local operator, protected filesystem ACLs, and loopback access. It has no authentication or role management. The pairwise rule is a heuristic, not formal differential privacy or a guarantee of anonymity. It may miss inferences from multiple releases, collusion, outside knowledge, or auxiliary data. An attacker can grow history and cause denial of service. Legitimate queries can be blocked when their membership differs by fewer than 10. Pseudonymized clinical data remains sensitive.

## Streamlit dashboard

The dashboard has five sections:

- **Command Center:** actual API-reported source totals, disposition, medication mapping, API status, and source distribution chart.
- **Research Studio:** four official-question criteria, metadata-backed custom builder, and readable query preview. Research calls occur only after a Run button is pressed and always go through FastAPI and the Firewall. Results are not cached.
- **Data Quality Observatory:** separate accepted, removed, rejected, and overlapping flagged totals; unit, duplicate, date/reference checks; and medication mapping.
- **Privacy Attack Lab:** scenario selector for small cohorts, pairwise differencing, equal-size membership changes, identical repeats, and invalid input. Visual examples use invented members with the production Firewall and temporary isolated history. Reset cannot touch real history.
- **Trust & Transparency:** visual architecture, pseudonymization, validation, Firewall rules, assumptions, and limitations.

The dashboard uses `COHORTSHIELD_API_URL`, defaulting to `http://127.0.0.1:8000`. API errors are mapped to fixed safe messages; response bodies are not shown. Research counts stay only in the current Streamlit render and are not cached.

### Start without rebuilding data

After one successful build into `output/phase2-final`, run:

```powershell
.\run_dashboard.ps1
```

The script prefers `.venv\Scripts\python.exe`, checks Python and required packages, verifies the API's quality-summary schema, and starts Uvicorn and Streamlit on loopback if needed. Defaults are API port 8000 and dashboard port 8501. To use dashboard port 8502:

```powershell
.\run_dashboard.ps1 -DashboardPort 8502
```

To choose both ports:

```powershell
.\run_dashboard.ps1 -ApiPort 8001 -DashboardPort 8502
```

The launcher reports occupied ports and listener PIDs; it never stops a process automatically. It does not rebuild the CSV files or database.

Manual commands, in two PowerShell windows:

```powershell
$env:COHORTSHIELD_DB_PATH = "output/phase2-final/cohortshield.duckdb"
$env:COHORTSHIELD_PRIVACY_HISTORY_PATH = "output/phase2-final/privacy_history.sqlite3"
$env:COHORTSHIELD_KEY_FILE = ".cohortshield.key"
python -m uvicorn cohortshield.api:app --host 127.0.0.1 --port 8000
```

```powershell
$env:COHORTSHIELD_API_URL = "http://127.0.0.1:8000"
python -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 8501
```

The dashboard does not reveal database paths or secret material. The API remains on loopback by default.

## Synthetic demonstration

The demo creates temporary synthetic data and shows the compulsory query, a flexible query, a small-cohort block, a pairwise differencing block, an arbitrary SQL rejection, and bad input handling for an impossible date, unknown patient, incompatible HbA1c unit, duplicate row, and reversed medication interval:

```powershell
python -m scripts.demo_phase2
```

The printed counts in this demo come only from invented records and are labelled synthetic.

## Tests

```powershell
python -m pytest
```

Tests create invented records in temporary folders and do not use the supplied patient data. They cover structured query behavior, API responses, Firewall persistence/differencing/concurrency, safe API-client failures, synthetic isolation, dashboard import checks, and aggregate quality reconciliation. Four tests use local server/socket behavior (three Streamlit `AppTest` cases and one FastAPI `TestClient` case); in the current Windows workspace these were not verified because the local Python socket path stalled. The non-server suite is run separately as described below when that limitation applies.

### Verified results and verification status

- The independently evaluated reference question returns **66 distinct patients** for the supplied challenge extract. This is computed through the research query, not hardcoded.
- The verified disposition totals are **1,891,032 input = 1,889,783 accepted + 1,249 removed + 0 rejected**. Duplicate removals are part of the non-accepted disposition; flagged records are reported separately and may overlap accepted records.
- The local aggregate summary reports **14,710 flag events** and **14,710 distinct flagged records** for this extract: 70 reversed medication intervals and 14,640 incompatible-unit observations.
- The latest available automated run completed **35 tests passed**, with **4 server-dependent tests unverified/deselected** and two dependency deprecation warnings. This is not a claim that the complete suite passed.
- The project developer reports manual browser verification of all five pages, the official query result, data-quality reconciliation, small-cohort suppression, pairwise and equal-size membership differencing blocks, identical-repeat acceptance, and arbitrary-SQL rejection. This workspace did not independently capture browser screenshots during that verification.

To run only tests that do not depend on the local server/socket path in this Windows environment:

```powershell
python -m pytest -q -k "not all_five_dashboard_sections_load_without_an_api and not dashboard_shortcut_opens_research_studio and not attack_lab_scenario_selector_and_synthetic_run and not api_metadata_quality_validation_privacy_and_reference_firewall"
```

The four excluded test names are implementation-specific and should be reviewed if test names change. Try the complete `python -m pytest` suite in a normal local Python environment where loopback sockets are available.

Run the aggregate-only local privacy check. It prints no source values:

```powershell
python -m scripts.privacy_check --data data --outputs output
```

To create a fresh isolated official-data store and history before using the API:

```powershell
python -m cohortshield build --data data --output output/phase2-final
$env:COHORTSHIELD_DB_PATH = "output/phase2-final/cohortshield.duckdb"
$env:COHORTSHIELD_PRIVACY_HISTORY_PATH = "output/phase2-final/privacy_history.sqlite3"
$env:COHORTSHIELD_KEY_FILE = ".cohortshield.key"
python -m uvicorn cohortshield.api:app --host 127.0.0.1 --port 8000
```

Then call `POST http://127.0.0.1:8000/research/reference`. The supplied dataset returns 66; the query calculates it from the database.
