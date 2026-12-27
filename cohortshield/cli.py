"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import BuildConfig
from .ingestion import build_pipeline


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cohortshield", description="Build a privacy-protected clinical research store.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="validate, normalize, pseudonymize, and load the four CSV files")
    build.add_argument("--data", type=Path, default=Path("data"), help="folder containing the four source CSV files")
    build.add_argument("--output", type=Path, default=Path("output"), help="ignored folder for the database and aggregate outputs")
    build.add_argument("--key-file", type=Path, default=Path(".cohortshield.key"), help="local HMAC key file; COHORTSHIELD_HMAC_KEY takes precedence")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "build":
        config = BuildConfig(data_dir=args.data, output_dir=args.output, key_file=args.key_file)
        try:
            summary = build_pipeline(config)
        except Exception as exc:
            # Project validation errors contain only file/column names and fixed
            # rule text. Do not print a traceback or source row content.
            print(f"Build failed: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

