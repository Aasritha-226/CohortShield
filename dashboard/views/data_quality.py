"""Aggregate-only view of reconciled pipeline dispositions and quality flags."""

from __future__ import annotations

import textwrap

import plotly.graph_objects as go
import streamlit as st

from dashboard.api_client import APIClient, APIClientError
from dashboard.quality_data import optional_count, summarize_dispositions, summarize_flags, QualitySummaryError
from dashboard.theme import AMBER, NAVY, TEAL, WHITE, footer, hero, metric_card, section_title


def _valid_unit_rows(summary: dict[str, object]) -> list[dict[str, object]] | None:
    raw = summary.get("incompatible_units_by_code")
    if not isinstance(raw, list):
        return None
    output: list[dict[str, object]] = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("code"), str):
            return None
        count = item.get("records")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return None
        unit = item.get("source_unit")
        if unit is not None and not isinstance(unit, str):
            return None
        output.append({"code": item["code"], "source_unit": unit, "records": count})
    return output


def render(client: APIClient) -> None:
    hero("Data Quality Observatory", "See reconciled pipeline dispositions and quality flags reported by the API.", "COHORTSHIELD / DATA QUALITY")
    try:
        summary = client.get("/quality/summary")
    except APIClientError as exc:
        st.warning(exc.message)
        footer()
        return

    try:
        dispositions = summarize_dispositions(summary)
    except QualitySummaryError as exc:
        st.error(f"Required API quality totals are unavailable: {exc}")
        footer()
        return

    rows = dispositions.rows
    total_input = dispositions.input_total
    total_accepted = dispositions.accepted_total
    total_removed = dispositions.removed_total
    total_rejected = dispositions.rejected_total
    mapping = summary.get("medication_mapping")
    mapped = optional_count(mapping, "mapped") if isinstance(mapping, dict) else None
    unmapped = optional_count(mapping, "unmapped") if isinstance(mapping, dict) else None
    mapping_available = mapped is not None and unmapped is not None
    mapping_total = mapped + unmapped if mapping_available and mapped is not None and unmapped is not None else None
    coverage = 100 * mapped / mapping_total if mapping_total else None

    if dispositions.complete:
        removed_card = ("Removed", f"{total_removed:,}" if total_removed is not None else "Unavailable", "Removed disposition from API")
        rejected_card = ("Rejected", f"{total_rejected:,}" if total_rejected is not None else "Unavailable", "Rejected disposition from API")
    else:
        known_duplicates = dispositions.known_duplicate_total
        removed_card = (
            "Known duplicate removals",
            f"{known_duplicates:,}" if known_duplicates is not None else "Unavailable",
            "Total removed disposition is unavailable",
        )
        rejected_card = ("Rejected", "Unavailable", "API field missing or inconsistent")

    cards = [
        ("Input records", f"{total_input:,}", "Rows read from source tables"),
        ("Accepted", f"{total_accepted:,}", "Persisted in the research store"),
        removed_card,
        rejected_card,
        ("Medication mapping", f"{coverage:.1f}%" if coverage is not None else "Unavailable", f"{mapped:,} of {mapping_total:,} mapped" if mapping_available else "API mapping fields unavailable"),
    ]
    metric_columns = st.columns(5, gap="small")
    for column, card in zip(metric_columns, cards):
        with column:
            metric_card(*card)

    if not dispositions.complete:
        unclassified_total = sum(row.unclassified for row in rows)
        st.warning(
            f"{dispositions.issue} {unclassified_total:,} nonaccepted rows are not classified as removed or rejected. "
            "Restart the API after updating it. Missing disposition fields are shown as unavailable, not zero."
        )

    left, right = st.columns([1.4, 1], gap="large")
    with left:
        title = "Record disposition by source" if dispositions.complete else "Accepted and unclassified disposition by source"
        section_title(title)
        labels = [row.source.removesuffix(".csv").replace("_", " ").title() for row in rows]
        chart = go.Figure()
        chart.add_bar(name="Accepted", x=labels, y=[row.accepted for row in rows], marker_color=TEAL, hovertemplate="%{x}<br>%{y:,} accepted<extra></extra>")
        if dispositions.complete:
            chart.add_bar(name="Removed", x=labels, y=[row.removed or 0 for row in rows], marker_color=AMBER, hovertemplate="%{x}<br>%{y:,} removed<extra></extra>")
            chart.add_bar(name="Rejected", x=labels, y=[row.rejected or 0 for row in rows], marker_color="#DC2626", hovertemplate="%{x}<br>%{y:,} rejected<extra></extra>")
        elif dispositions.known_duplicate_total is not None:
            chart.add_bar(name="Known duplicate removals", x=labels, y=[row.known_duplicate_removed for row in rows], marker_color=AMBER, hovertemplate="%{x}<br>%{y:,} known duplicate removals<extra></extra>")
            chart.add_bar(name="Other nonaccepted · unclassified", x=labels, y=[row.unclassified for row in rows], marker_color="#64748B", hovertemplate="%{x}<br>%{y:,} not classified by API<extra></extra>")
        else:
            chart.add_bar(name="Nonaccepted · disposition unavailable", x=labels, y=[row.unclassified for row in rows], marker_color="#64748B", hovertemplate="%{x}<br>%{y:,} nonaccepted, not classified by API<extra></extra>")
        chart.update_layout(
            barmode="stack", height=365, margin={"l": 65, "r": 26, "t": 36, "b": 68},
            paper_bgcolor=WHITE, plot_bgcolor=WHITE, font={"color": NAVY, "size": 12},
            xaxis={"title": "Source table", "tickangle": -12, "automargin": True},
            yaxis={"title": "Records", "gridcolor": "#E8EDF3", "zeroline": False, "tickformat": ",d", "automargin": True},
            legend={"orientation": "h", "y": 1.12, "x": 0},
        )
        st.plotly_chart(chart, width="stretch", config={"displayModeBar": False, "responsive": True})
    with right:
        section_title("Medication normalization")
        if mapping_available and mapped is not None and unmapped is not None and mapping_total is not None and coverage is not None:
            fig = go.Figure(go.Pie(
                labels=["Mapped", "Unmapped"], values=[mapped, unmapped], hole=.66,
                marker={"colors": [TEAL, "#D7E0EA"], "line": {"color": WHITE, "width": 3}},
                textinfo="none", hovertemplate="%{label}<br>%{value:,} medication records<extra></extra>",
            ))
            fig.update_layout(
                height=365, margin={"l": 42, "r": 42, "t": 34, "b": 30}, paper_bgcolor=WHITE,
                font={"color": NAVY, "size": 12}, showlegend=False,
                annotations=[{"text": f"{coverage:.1f}%<br><span style='font-size:11px'>mapped</span>", "x": .5, "y": .5, "showarrow": False, "font": {"size": 20, "color": NAVY}}],
            )
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "responsive": True})
            unmapped_pct = 100 * unmapped / mapping_total if mapping_total else 0.0
            st.caption(f"Mapped {mapped:,} ({coverage:.1f}%) · Unmapped {unmapped:,} ({unmapped_pct:.1f}%). Ambiguous descriptions remain unmapped.")
        else:
            st.info("Medication mapping details are unavailable in this API response.")

    section_title("Validation signals")
    quality_metrics = [
        ("Exact duplicates removed", optional_count(summary, "duplicate_observations_removed")),
        ("Reversed medication intervals", optional_count(summary, "reversed_medication_intervals")),
        ("Unknown patient references", optional_count(summary, "unknown_patient_references")),
        ("Invalid date records", optional_count(summary, "invalid_date_records")),
        ("Missing observation units", optional_count(summary, "missing_observation_units")),
    ]
    quality_columns = st.columns(5, gap="small")
    for column, (label, value) in zip(quality_columns, quality_metrics):
        with column:
            metric_card(label, f"{value:,}" if value is not None else "Unavailable", "Quality indicator" if value is not None else "Not supplied by API")
    nonnumeric = optional_count(summary, "nonnumeric_non_hba1c_observations_preserved")
    st.caption(f"Preserved nonnumeric non-HbA1c observations: {nonnumeric:,}." if nonnumeric is not None else "Preserved nonnumeric observation count is unavailable from this API response.")

    section_title("Flagged for review")
    unit_rows = _valid_unit_rows(summary)
    flag_summary = summarize_flags(summary)
    if not flag_summary.complete:
        st.warning(f"{flag_summary.issue} Restart the API to refresh its aggregate schema.")
        flag_columns = st.columns(2, gap="medium")
        with flag_columns[0]:
            event_value = flag_summary.event_total
            if event_value is not None:
                event_title, event_note = "Flag events", "Event total supplied by API"
            else:
                event_value = flag_summary.known_legacy_event_total
                event_title = "Known flag events" if flag_summary.legacy_categories_complete else "Known flag events · partial"
                event_note = "Sum of listed legacy categories" if flag_summary.legacy_categories_complete else "Only categories returned by API"
            metric_card(event_title, f"{event_value:,}" if event_value is not None else "Unavailable", event_note if event_value is not None else "Flag-event fields unavailable")
        with flag_columns[1]:
            unique_value = flag_summary.unique_record_total
            metric_card("Unique flagged records", f"{unique_value:,}" if unique_value is not None else "Unavailable", "Distinct source rows with one or more flags" if unique_value is not None else "Distinct row count not supplied by API")
    else:
        flag_columns = st.columns(2, gap="medium")
        with flag_columns[0]:
            metric_card("Flag events", f"{flag_summary.event_total:,}", "Audit events; one row may have multiple events")
        with flag_columns[1]:
            metric_card("Unique flagged records", f"{flag_summary.unique_record_total:,}", "Distinct source rows with one or more flags")

    unit_rows_available = unit_rows is not None
    flagged_unit_total = sum(int(item["records"]) for item in unit_rows or [])
    if unit_rows:
        unit_labels = [f"{item['code']} · {item['source_unit'] or '(missing)'}" for item in unit_rows]
        unit_counts = [int(item["records"]) for item in unit_rows]
        maximum = max(unit_counts, default=1)
        unit_chart = go.Figure(go.Bar(
            x=unit_counts, y=unit_labels, orientation="h", marker_color=AMBER,
            text=[f"{value:,}" for value in unit_counts], textposition="outside", cliponaxis=False,
            hovertemplate="%{y}<br>%{x:,} flagged events<extra></extra>",
        ))
        unit_chart.update_layout(
            height=max(190, 76 * len(unit_rows)), margin={"l": 185, "r": 62, "t": 8, "b": 38},
            paper_bgcolor=WHITE, plot_bgcolor=WHITE, font={"color": NAVY, "size": 12},
            xaxis={"title": "Incompatible-unit flag events", "gridcolor": "#E8EDF3", "range": [0, maximum * 1.24], "tickformat": ",d"},
            yaxis={"title": "", "automargin": True},
        )
        st.plotly_chart(unit_chart, width="stretch", config={"displayModeBar": False, "responsive": True})
    elif unit_rows_available:
        st.success("The API reports no incompatible-unit flag events.")
    else:
        st.info("The API did not provide an incompatible-unit breakdown.")
    if unit_rows_available:
        st.caption(f"{flagged_unit_total:,} incompatible-unit flag events. These are events, not the distinct flagged-record total.")

    with st.expander("How to read these quality counts"):
        st.markdown(textwrap.dedent("""\
            Accepted rows remain available in the derived research database. Removed rows were deliberately removed, such as exact duplicates. Rejected rows failed required checks and were not accepted. The API reports these as separate dispositions. Flag events may overlap accepted rows and are not added to removed or rejected totals.

            A source row can produce more than one flag event. The event total counts audit events; the unique flagged-record total counts distinct source row references. Do not infer one from the other when the API response omits either field.

            Medication mapping uses a reviewed ingredient allowlist. Missing measurement units stay missing. An unindexed eGFR value cannot be converted to the indexed form without body-surface-area information. Reversed medication intervals remain available for the official first-metformin START-date rule but are not suitable for interval-duration calculations.
        """))
    footer()
