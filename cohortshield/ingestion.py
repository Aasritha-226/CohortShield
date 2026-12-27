"""Public ingestion entry point for the native DuckDB build pipeline."""

from .bulk_ingestion import build_pipeline

__all__ = ["build_pipeline"]
