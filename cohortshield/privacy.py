"""Stable pseudonymous identifiers and safe audit row references."""

from __future__ import annotations

import hashlib
import hmac


def _digest(key: bytes, domain: str, value: str) -> str:
    message = domain.encode("utf-8") + b"\0" + value.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def pseudonymize_patient(patient_id: str, key: bytes) -> str:
    """Return a stable, full-length HMAC-SHA256 patient pseudonym."""
    return "pt_" + _digest(key, "patient-v1", patient_id)


def safe_row_reference(source_file: str, row_number: int, key: bytes) -> str:
    """Create a keyed row token that cannot directly reveal a source row number."""
    return "row_" + _digest(key, "audit-row-v1", f"{source_file}:{row_number}")

