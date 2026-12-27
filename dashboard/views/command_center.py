"""Aggregate-only operational overview sourced from approved API summaries."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from dashboard.api_client import APIClient, APIClientError
from dashboard.theme import AMBER, NAVY, TEAL, WHITE, footer, hero, metric_card, section_title


def _quality(client: APIClient) -> dict[str, object] | None:
    try:
        result = client.get("/quality/summary")
    except APIClientError as exc:
        st.warning(exc.message)
        return None
    return result


def _open_page(label: str, destination: str, key: str) -> None:
    if st.button(label, key=key):
        st.session_state["_requested_page"] = destination
        st.rerun()


def render(client: APIClient) -> None:
    hero("Clinical research, protected by design.", "A clear operational view of the CohortShield research platform.", "COHORTSHIELD / COMMAND CENTER")
    try:
        health = client.get("/health")
    except APIClientError:
        health = None
    quality = _quality(client)
    if quality is None:
        st.info("Start the local API to load approved processing summaries. Research requests remain unavailable while the service is offline.")
        footer()
        return

    inputs = quality.get("input_records", {})
    accepted = quality.get("accepted_records", {})
    if not isinstance(inputs, dict) or not isinstance(accepted, dict):
        st.error("The API returned an unsupported quality summary.")
        footer()
        return
    total = sum(int(value) for value in inputs.values())
    retained = sum(int(value) for value in accepted.values())
    nonaccepted = max(0, total - retained)
    patients = int(inputs.get("patients.csv", 0))
    mapping = quality.get("medication_mapping", {})
    mapped = int(mapping.get("mapped", 0)) if isinstance(mapping, dict) else 0
    unmapped = int(mapping.get("unmapped", 0)) if isinstance(mapping, dict) else 0
    mapping_total = mapped + unmapped
    coverage = (100.0 * mapped / mapping_total) if mapping_total else 0.0

    metric_cols = st.columns(4, gap="medium")
    with metric_cols[0]:
        metric_card("Source records", f"{total:,}", "Across the four supplied tables")
    with metric_cols[1]:
        metric_card("Patient records", f"{patients:,}", "One source row per patient")
    with metric_cols[2]:
        metric_card("Accepted records", f"{retained:,}", "Persisted after pipeline validation")
    with metric_cols[3]:
        metric_card("Medication mapping", f"{coverage:.1f}%", f"{mapped:,} mapped of {mapping_total:,}")

    left, right = st.columns([1.45, 1], gap="large")
    with left:
        section_title("Clinical data distribution")
        names = [str(name).removesuffix(".csv").replace("_", " ").title() for name in inputs]
        values = [int(value) for value in inputs.values()]
        max_value = max(values, default=1)
        chart = go.Figure(go.Bar(
            x=values,
            y=names,
            orientation="h",
            marker={"color": TEAL, "line": {"color": "#08766F", "width": 1}},
            text=[f"{value:,}" for value in values],
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y}<br>%{x:,} source records<extra></extra>",
        ))
        chart.update_layout(
            height=330,
            margin={"l": 118, "r": 58, "t": 10, "b": 38},
            paper_bgcolor=WHITE,
            plot_bgcolor=WHITE,
            font={"color": NAVY, "size": 12},
            xaxis={"showgrid": True, "gridcolor": "#E8EDF3", "zeroline": False, "title": "Source records", "range": [0, max_value * 1.24], "tickformat": ",d"},
            yaxis={"autorange": "reversed", "title": "", "automargin": True},
            showlegend=False,
        )
        st.plotly_chart(chart, width="stretch", config={"displayModeBar": False, "responsive": True})
    with right:
        section_title("Service health")
        if health and health.get("status") == "ok":
            st.success("Research API online")
            st.markdown('<span class="cs-status">Privacy Firewall enforced on research releases</span>', unsafe_allow_html=True)
        else:
            st.error("Research API status could not be confirmed. Research actions are unavailable.")
        st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)
        metric_card("Accepted by pipeline", f"{retained:,}", f"{nonaccepted:,} records removed or rejected before persistence")
        unit_flags = quality.get("incompatible_units_by_code", [])
        flagged_units = sum(int(item.get("records", 0)) for item in unit_flags if isinstance(item, dict)) if isinstance(unit_flags, list) else 0
        invalid_dates = int(quality.get("invalid_date_records", 0))
        unknown_refs = int(quality.get("unknown_patient_references", 0))
        if flagged_units or invalid_dates or unknown_refs:
            st.warning(f"Review flags: {flagged_units:,} incompatible units, {invalid_dates:,} invalid dates, and {unknown_refs:,} unknown patient references. Flags may overlap accepted records.")
        else:
            st.info("The API reports no invalid dates, unknown patient references, or incompatible-unit flags.")

    section_title("Data path")
    st.markdown(
        """<div class="cs-flow">
          <div class="cs-flow-step"><div class="cs-flow-num">01 / INPUT</div><div class="cs-flow-title">Clinical CSVs</div><div class="cs-flow-note">Four source tables</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">02 / CLEAN</div><div class="cs-flow-title">Validation</div><div class="cs-flow-note">Dates, links, duplicates</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">03 / STORE</div><div class="cs-flow-title">Pseudonymous DB</div><div class="cs-flow-note">Research fields only</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">04 / CHECK</div><div class="cs-flow-title">Privacy Firewall</div><div class="cs-flow-note">Minimum + history checks</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">05 / RELEASE</div><div class="cs-flow-title">Aggregate count</div><div class="cs-flow-note">Through FastAPI</div></div>
        </div>""",
        unsafe_allow_html=True,
    )
    action_left, action_right = st.columns(2, gap="medium")
    with action_left:
        _open_page("Open Research Studio", "Research Studio", "go_to_research")
    with action_right:
        _open_page("Explore Privacy Attack Lab", "Privacy Attack Lab", "go_to_attack_lab")
    footer()
