"""DuckDB schema and batched insert helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import duckdb


def connect_database(path: Path) -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect(str(path))
    connection.execute("PRAGMA threads=4")
    connection.execute("""
        CREATE TABLE patients (
            patient_id VARCHAR PRIMARY KEY,
            birth_date DATE NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE conditions (
            patient_id VARCHAR NOT NULL,
            start_date DATE NOT NULL,
            stop_date DATE,
            code VARCHAR NOT NULL,
            description VARCHAR
        )
    """)
    connection.execute("""
        CREATE TABLE medications (
            patient_id VARCHAR NOT NULL,
            start_date DATE NOT NULL,
            stop_date DATE,
            code VARCHAR NOT NULL,
            generic_name VARCHAR,
            contains_metformin BOOLEAN NOT NULL,
            description VARCHAR,
            interval_valid BOOLEAN NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE observations (
            patient_id VARCHAR NOT NULL,
            observation_date DATE NOT NULL,
            code VARCHAR NOT NULL,
            description VARCHAR,
            value_text VARCHAR,
            numeric_value DECIMAL(38, 12),
            source_unit VARCHAR,
            canonical_unit VARCHAR,
            observation_type VARCHAR,
            valid_hba1c BOOLEAN NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE audit_events (
            source_file VARCHAR NOT NULL,
            safe_row_reference VARCHAR NOT NULL,
            rule_id VARCHAR NOT NULL,
            action VARCHAR NOT NULL,
            reason VARCHAR NOT NULL
        )
    """)
    return connection


def insert_many(connection: duckdb.DuckDBPyConnection, sql: str, values: Iterable[tuple[Any, ...]]) -> int:
    count = 0
    iterator = iter(values)
    while True:
        batch: list[tuple[Any, ...]] = []
        try:
            for _ in range(1_000):
                batch.append(next(iterator))
        except StopIteration:
            pass
        if not batch:
            break
        column_count = len(batch[0])
        row_pattern = "(" + ",".join("?" for _ in range(column_count)) + ")"
        statement = sql + " " + ",".join(row_pattern for _ in batch)
        parameters = [item for row in batch for item in row]
        connection.execute(statement, parameters)
        count += len(batch)
        if len(batch) < 1_000:
            break
    return count


def save_audit(connection: duckdb.DuckDBPyConnection, events: list[tuple[str, str, str, str, str]]) -> None:
    if events:
        insert_many(connection, "INSERT INTO audit_events VALUES", events)
