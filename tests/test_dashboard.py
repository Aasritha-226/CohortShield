from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from streamlit.testing.v1 import AppTest

from dashboard.api_client import APIClient, APIClientError, PRIVACY_BLOCK_MESSAGE
from dashboard.quality_data import QualitySummaryError, optional_count, summarize_dispositions, summarize_flags
from dashboard.views.attack_lab import run_synthetic_scenarios


def test_api_client_parses_approved_json_and_uses_timeout() -> None:
    client = APIClient("http://127.0.0.1:8000", timeout_seconds=2.5)
    response = BytesIO(b'{"status":"ok"}')
    with patch("dashboard.api_client.urlopen", return_value=response) as mocked:
        assert client.get("/health") == {"status": "ok"}
    assert mocked.call_args.kwargs["timeout"] == 2.5


def test_api_client_maps_privacy_block_without_echoing_server_content() -> None:
    secret_server_detail = b'{"detail":"blocked count was 4"}'
    error = HTTPError("http://127.0.0.1:8000/research/query", 403, "blocked", {}, BytesIO(secret_server_detail))
    with patch("dashboard.api_client.urlopen", side_effect=error):
        try:
            APIClient().post("/research/query", {"diagnosis_codes": ["44054006"]})
        except APIClientError as exc:
            assert exc.category == "blocked"
            assert exc.message == PRIVACY_BLOCK_MESSAGE
            assert "4" not in exc.message
            assert "blocked count" not in exc.message
        else:
            raise AssertionError("privacy response was not blocked")


def test_api_client_rejects_invalid_request_without_echoing_payload() -> None:
    user_value = "SYNTH_PRIVATE_INPUT"
    error = HTTPError("http://127.0.0.1:8000/research/query", 422, "invalid", {}, BytesIO(user_value.encode()))
    with patch("dashboard.api_client.urlopen", side_effect=error):
        try:
            APIClient().post("/research/query", {"sql": user_value})
        except APIClientError as exc:
            assert exc.category == "invalid"
            assert user_value not in exc.message
        else:
            raise AssertionError("invalid request was not rejected")


def test_api_client_handles_unavailable_api_safely() -> None:
    with patch("dashboard.api_client.urlopen", side_effect=URLError("internal connection data")):
        try:
            APIClient().get("/health")
        except APIClientError as exc:
            assert exc.category == "unavailable"
            assert "internal connection data" not in exc.message
        else:
            raise AssertionError("unavailable API was not handled")


def test_dashboard_imports_work_in_fresh_python_without_streamlit_server() -> None:
    project_root = Path(__file__).resolve().parents[1]
    smoke_script = textwrap.dedent("""\
        import importlib
        from dashboard import theme

        assert theme.DANGER == "#DC2626"
        modules = (
            "dashboard.views.command_center",
            "dashboard.views.research_studio",
            "dashboard.views.data_quality",
            "dashboard.views.attack_lab",
            "dashboard.views.trust_transparency",
            "dashboard.app",
        )
        for name in modules:
            importlib.import_module(name)
            print(f"IMPORTED {name}")
    """)
    environment = {**os.environ, "COHORTSHIELD_API_URL": "http://127.0.0.1:1"}
    completed = subprocess.run(
        [sys.executable, "-c", smoke_script],
        cwd=project_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "IMPORTED dashboard.app" in completed.stdout
    assert "IMPORTED dashboard.views.attack_lab" in completed.stdout


def test_quality_dispositions_reconcile_and_keep_flags_out_of_rejections() -> None:
    summary = {
        "input_records": {"patients.csv": 5, "observations.csv": 10},
        "accepted_records": {"patients.csv": 5, "observations.csv": 7},
        "removed_records": {"observations.csv": 2},
        "rejected_records": {"observations.csv": 1},
        "duplicate_observations_removed": 2,
        "flag_events_by_source": {"observations.csv": 4},
        "flagged_records": {"observations.csv": 3},
    }
    dispositions = summarize_dispositions(summary)
    flags = summarize_flags(summary)

    assert dispositions.complete is True
    assert dispositions.input_total == 15
    assert dispositions.accepted_total + dispositions.removed_total + dispositions.rejected_total == 15
    assert dispositions.removed_total == 2
    assert dispositions.rejected_total == 1
    assert flags.complete is True
    assert flags.event_total == 4
    assert flags.unique_record_total == 3


def test_missing_quality_disposition_fields_are_unavailable_not_zero() -> None:
    summary = {
        "input_records": {"observations.csv": 10},
        "accepted_records": {"observations.csv": 9},
        "duplicate_observations_removed": 1,
    }
    dispositions = summarize_dispositions(summary)

    assert dispositions.complete is False
    assert dispositions.removed_total is None
    assert dispositions.rejected_total is None
    assert dispositions.known_duplicate_total == 1
    assert dispositions.rows[0].unclassified == 0
    assert "removed_records" in (dispositions.issue or "")
    assert optional_count(summary, "rejected_records") is None


def test_inconsistent_disposition_counts_remain_unclassified() -> None:
    summary = {
        "input_records": {"observations.csv": 10},
        "accepted_records": {"observations.csv": 7},
        "removed_records": {"observations.csv": 1},
        "rejected_records": {"observations.csv": 1},
    }
    dispositions = summarize_dispositions(summary)

    assert dispositions.complete is False
    assert dispositions.removed_total is None
    assert dispositions.rejected_total is None
    assert dispositions.rows[0].unclassified == 3
    assert "do not reconcile" in (dispositions.issue or "")


def test_legacy_flag_summary_shows_known_events_but_not_unique_records() -> None:
    flags = summarize_flags({
        "incompatible_units_by_code": [{"code": "33914-3", "source_unit": "mL/min", "records": 14_640}],
        "reversed_medication_intervals": 70,
        "flagged_records": {"observations.csv": 14_640, "medications.csv": 70},
    })

    assert flags.complete is False
    assert flags.known_legacy_event_total == 14_710
    assert flags.unique_record_total is None


def test_synthetic_attack_scenarios_use_isolated_firewall_history(tmp_path: Path) -> None:
    real_history = Path("output/phase2-final/privacy_history.sqlite3")
    before = real_history.read_bytes() if real_history.is_file() else None
    result = run_synthetic_scenarios()
    after = real_history.read_bytes() if real_history.is_file() else None

    assert result["label"].startswith("SYNTHETIC DEMONSTRATION DATA")
    assert result["small"]["firewall_allowed"] is False
    assert result["differencing"]["traditional_minimum_allows_both"] is True
    assert result["differencing"]["narrow_firewall_allowed"] is False
    assert result["differencing"]["broad_size"] == 18
    assert result["differencing"]["narrow_size"] == 17
    assert result["differencing"]["directional_differences"] == [1, 0]
    assert result["equal_size"]["same_size"] is True
    assert result["equal_size"]["firewall_allows_b"] is False
    assert result["identical"]["repeat_allowed"] is True
    assert result["invalid_rejected"] is True
    assert before == after
    assert not any(Path("output").glob("synthetic-firewall-*.sqlite3"))


def test_all_five_dashboard_sections_load_without_an_api() -> None:
    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    project_root = app_path.parents[1]
    expected = ["Command Center", "Research Studio", "Data Quality Observatory", "Privacy Attack Lab", "Trust & Transparency"]
    unavailable = APIClientError("unavailable", "offline")
    with patch.dict(os.environ, {"COHORTSHIELD_API_URL": "http://127.0.0.1:1"}), patch.object(APIClient, "get", side_effect=unavailable):
        app = AppTest.from_file(str(app_path), default_timeout=10).run()
        assert not app.exception
        assert not (project_root / "dashboard" / "pages").exists()
        assert (project_root / "dashboard" / "views").is_dir()
        assert len(app.radio) == 1
        navigation = app.radio[0]
        for page in expected[1:]:
            navigation.set_value(page)
            app.run()
            assert not app.exception
            assert app.radio[0].value == page


def test_dashboard_shortcut_opens_research_studio() -> None:
    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    unavailable = APIClientError("unavailable", "offline")
    with patch.dict(os.environ, {"COHORTSHIELD_API_URL": "http://127.0.0.1:1"}), patch.object(APIClient, "get", side_effect=unavailable):
        app = AppTest.from_file(str(app_path), default_timeout=10).run()
        app.button[0].click().run()
        assert not app.exception
        assert app.radio[0].value == "Research Studio"


def test_attack_lab_scenario_selector_and_synthetic_run() -> None:
    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    unavailable = APIClientError("unavailable", "offline")
    with patch.dict(os.environ, {"COHORTSHIELD_API_URL": "http://127.0.0.1:1"}), patch.object(APIClient, "get", side_effect=unavailable):
        app = AppTest.from_file(str(app_path), default_timeout=10).run()
        app.radio[0].set_value("Privacy Attack Lab").run()
        assert not app.exception
        assert any(item.label == "Choose a scenario" for item in app.selectbox)
        next(item for item in app.selectbox if item.label == "Choose a scenario").set_value("Pairwise differencing attack")
        next(item for item in app.button if item.label == "Run selected synthetic scenario").click().run()
        assert not app.exception
        assert any("18 invented members" in str(item.value) for item in app.caption)
