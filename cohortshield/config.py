"""Configuration and local secret-key handling."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BuildConfig:
    data_dir: Path
    output_dir: Path
    database_name: str = "cohortshield.duckdb"
    key_file: Path | None = None

    @property
    def database_path(self) -> Path:
        return self.output_dir / self.database_name

    @property
    def audit_path(self) -> Path:
        return self.output_dir / "audit_events.csv"

    @property
    def summary_path(self) -> Path:
        return self.output_dir / "build_summary.json"


def resolve_secret_key(key_file: Path | None = None, supplied_key: bytes | None = None) -> bytes:
    """Read an explicit test key, environment key, or ignored local key file.

    The function never logs or returns key material to the CLI output.
    """
    if supplied_key is not None:
        if len(supplied_key) < 32:
            raise ValueError("The HMAC key must contain at least 32 bytes.")
        return supplied_key
    env_value = os.environ.get("COHORTSHIELD_HMAC_KEY")
    if env_value:
        key = env_value.encode("utf-8")
        if len(key) < 32:
            raise ValueError("COHORTSHIELD_HMAC_KEY must contain at least 32 UTF-8 bytes.")
        return key
    path = key_file or Path(".cohortshield.key")
    if path.exists():
        key_text = path.read_text(encoding="ascii").strip()
        try:
            key = bytes.fromhex(key_text)
        except ValueError as exc:
            raise ValueError("The local key file is not valid hexadecimal key material.") from exc
        if len(key) < 32:
            raise ValueError("The local HMAC key must contain at least 32 bytes.")
        return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(key.hex() + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Windows permissions are controlled by the user's ACL, not POSIX mode bits.
        pass
    return key

