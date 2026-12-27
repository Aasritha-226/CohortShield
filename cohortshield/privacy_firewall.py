"""Persistent minimum-cohort and pairwise differencing release controls."""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
import uuid
from pathlib import Path
from typing import Iterable


MINIMUM_COHORT_SIZE = 10
SAFE_BLOCK_MESSAGE = "The request cannot be released under current privacy controls."


class PrivacyBlocked(Exception):
    """A result was withheld; callers must use the fixed public message."""


class PrivacyFirewall:
    def __init__(self, history_path: Path, secret_key: bytes, dataset_version: str):
        if len(secret_key) < 32:
            raise ValueError("Privacy history key must contain at least 32 bytes.")
        self.history_path = history_path
        self.secret_key = secret_key
        self.dataset_version = dataset_version
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("""CREATE TABLE IF NOT EXISTS cohort_releases (
                dataset_version TEXT NOT NULL,
                cohort_digest TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (dataset_version, cohort_digest)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS cohort_members (
                dataset_version TEXT NOT NULL,
                cohort_digest TEXT NOT NULL,
                member_token TEXT NOT NULL,
                PRIMARY KEY (dataset_version, cohort_digest, member_token),
                FOREIGN KEY (dataset_version, cohort_digest)
                  REFERENCES cohort_releases(dataset_version, cohort_digest) ON DELETE CASCADE
            )""")
        try:
            history_path.chmod(0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.history_path, timeout=30, isolation_level=None)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _token(self, patient_id: str) -> str:
        return hmac.new(
            self.secret_key, b"privacy-history-member-v1\0" + patient_id.encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def _cohort_digest(self, members: set[str]) -> str:
        payload = "\n".join(sorted(members)).encode("ascii")
        return hmac.new(self.secret_key, b"privacy-history-cohort-v1\0" + payload, hashlib.sha256).hexdigest()

    def release_count(self, patient_ids: Iterable[str]) -> int:
        """Atomically check and record a cohort; return a count only when releasable."""
        members = {self._token(patient_id) for patient_id in patient_ids}
        if len(members) < MINIMUM_COHORT_SIZE:
            raise PrivacyBlocked(SAFE_BLOCK_MESSAGE)
        digest = self._cohort_digest(members)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            prior: dict[str, set[str]] = {}
            rows = connection.execute(
                "SELECT cohort_digest, member_token FROM cohort_members WHERE dataset_version=?",
                (self.dataset_version,),
            ).fetchall()
            for previous_digest, token in rows:
                prior.setdefault(previous_digest, set()).add(token)
            for previous_digest, previous_members in prior.items():
                if previous_digest == digest:
                    continue
                previous_only = len(previous_members - members)
                new_only = len(members - previous_members)
                if 0 < previous_only < MINIMUM_COHORT_SIZE or 0 < new_only < MINIMUM_COHORT_SIZE:
                    raise PrivacyBlocked(SAFE_BLOCK_MESSAGE)
            if digest not in prior:
                connection.execute(
                    "INSERT INTO cohort_releases(dataset_version, cohort_digest) VALUES (?, ?)",
                    (self.dataset_version, digest),
                )
                connection.executemany(
                    "INSERT INTO cohort_members(dataset_version, cohort_digest, member_token) VALUES (?, ?, ?)",
                    [(self.dataset_version, digest, member) for member in members],
                )
            connection.execute("COMMIT")
            return len(members)
        except PrivacyBlocked:
            connection.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise PrivacyBlocked(SAFE_BLOCK_MESSAGE) from exc
        finally:
            connection.close()


def database_version(database_path: Path) -> str:
    """Use a content hash to isolate history across different research stores."""
    digest = hashlib.sha256()
    with database_path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
