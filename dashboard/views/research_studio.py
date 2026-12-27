"""Explicit, metadata-driven cohort builder; result calls go only through FastAPI."""

from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from dashboard.api_client import APIClient, APIClientError
from dashboard.theme import footer, hero, section_title


OPERATORS = {
    "Greater than": "gt",
    "At least": "gte",
    "Less than": "lt",
    "At most": "lte",
    "Equal to": "eq",
}
RELATIONSHIPS = {
    "Later than first prescription": "after",
    "On or after first prescription": "on_or_after",
    "Earlier than first prescription": "before",
    "On or before first prescription": "on_or_before",
}


def _med_index(names: list[str]) -> int:
    return names.index("metformin") if "metformin" in names else 0


def _show_result(client: APIClient, path: str, payload: dict[str, object] | None = None) -> None:
    """Render a result only in the current explicit-submit rerun."""
    try:
        response = client.post(path, payload)
    except APIClientError as exc:
        if exc.category == "blocked":
            st.warning("The result was not released under the privacy controls. No count is shown.")
        elif exc.category == "invalid":
            st.error("The request was rejected by the supported-filter checks. No cohort result is shown.")
        else:
            st.error("The API could not complete this request. No result is available.")
        return
    count = response.get("count")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 10 and response.get("suppressed") is False:
        st.markdown(
            f'<div class="cs-result"><div class="cs-result-kicker">Privacy Firewall · released</div><div class="cs-result-value">{count:,}</div><div class="cs-result-copy">Distinct patients · returned by the CohortShield API after privacy checks.</div></div>',
            unsafe_allow_html=True,
        )
    else:
        st.error("The API response was not a valid released result. No count is displayed.")


def _criteria_cards() -> None:
    criteria = [
        ("01 / AGE", "18 or older", "Age is checked on the first metformin prescription date."),
        ("02 / DIAGNOSIS", "Diabetes", "Exact SNOMED code 44054006; diagnosis may occur on any date."),
        ("03 / MEDICATION", "Earliest metformin", "The earliest START date among metformin prescriptions."),
        ("04 / LABORATORY", "HbA1c > 5.7%", "LOINC 4548-4, percent units, strictly above 5.7%."),
    ]
    columns = st.columns(4, gap="medium")
    for column, (label, title, copy) in zip(columns, criteria):
        with column:
            st.markdown(
                f'<div class="cs-card cs-criterion"><div class="cs-criterion-label">{label}</div><div class="cs-criterion-title">{title}</div><div class="cs-criterion-copy">{copy}</div></div>',
                unsafe_allow_html=True,
            )


def _metadata(client: APIClient) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]] | None:
    try:
        metadata = client.get("/metadata")
    except APIClientError as exc:
        st.warning(exc.message)
        return None
    diagnoses_raw = metadata.get("diagnoses", [])
    labs_raw = metadata.get("laboratories", [])
    meds_raw = metadata.get("generic_medication_names", [])
    diagnoses = [item for item in diagnoses_raw if isinstance(item, dict)] if isinstance(diagnoses_raw, list) else []
    labs = [item for item in labs_raw if isinstance(item, dict)] if isinstance(labs_raw, list) else []
    medications = [str(item) for item in meds_raw] if isinstance(meds_raw, list) else []
    return diagnoses, labs, medications


def render(client: APIClient) -> None:
    hero("Research Studio", "Build a reproducible cohort question. Every submitted result passes the Privacy Firewall.", "COHORTSHIELD / RESEARCH STUDIO")
    mode = st.radio("Query type", ["Official hackathon question", "Custom cohort"], horizontal=True, key="research_mode")

    if mode == "Official hackathon question":
        section_title("The official research question")
        st.markdown("**How many patients were at least 18 when they started metformin, had the specified Diabetes diagnosis, and had an HbA1c above 5.7% on a later calendar day?**")
        _criteria_cards()
        st.markdown(
            '<div class="cs-note" style="margin-top:14px"><b>Timing rule:</b> the HbA1c measurement must be on a calendar day strictly later than the earliest metformin START date. A same-day measurement does not count; an HbA1c exactly equal to 5.7% does not count. The diagnosis can be on any date.</div>',
            unsafe_allow_html=True,
        )
        st.caption("Only the Firewall-approved final count is shown. Blocked queries never display a count or cohort difference.")
        if st.button("Run Protected Research Query", type="primary", key="run_reference"):
            _show_result(client, "/research/reference")
        footer()
        return

    metadata = _metadata(client)
    if metadata is None:
        footer()
        return
    diagnoses, labs, medication_names = metadata
    diagnosis_descriptions: dict[str, str] = {}
    for item in diagnoses:
        code = str(item.get("code", ""))
        if code:
            diagnosis_descriptions.setdefault(code, str(item.get("description") or "Description unavailable"))
    lab_map: dict[tuple[str, str], str] = {}
    for item in labs:
        code, unit = item.get("code"), item.get("canonical_unit")
        if code and unit:
            lab_map.setdefault((str(code), str(unit)), str(item.get("description") or "Description unavailable"))
    lab_pairs = sorted(lab_map)

    section_title("Custom cohort builder")
    st.caption("Choose the filter groups to include. Filter groups are combined with AND; selected diagnosis codes are alternatives.")
    payload: dict[str, object] = {}

    st.markdown("#### Diagnosis")
    diagnosis_codes = sorted(diagnosis_descriptions)
    diagnosis_selected = st.multiselect(
        "Diagnosis codes",
        diagnosis_codes,
        format_func=lambda code: f"{code} — {diagnosis_descriptions.get(code, '')}",
        key="custom_diagnoses",
    )
    if diagnosis_selected:
        payload["diagnosis_codes"] = diagnosis_selected

    st.markdown("#### Medication")
    medications_selected = st.multiselect("Generic medication names", medication_names, key="custom_medications")
    if medications_selected:
        payload["medication_names"] = medications_selected
    first_age_enabled = st.checkbox("Require a minimum age on the first prescription date", key="first_med_age_enabled")
    first_age_payload: dict[str, object] | None = None
    if first_age_enabled and medication_names:
        med = st.selectbox("First-prescription medication", medication_names, index=_med_index(medication_names), key="first_age_med")
        min_age = st.number_input("Minimum age at first prescription", min_value=0, max_value=120, value=18, step=1, key="first_age_min")
        first_age_payload = {"medication_name": med, "minimum_age": int(min_age)}
        payload["first_medication_age"] = first_age_payload
    elif first_age_enabled:
        st.info("No generic medication names are available in API metadata.")

    st.markdown("#### Laboratory")
    lab_count = int(st.number_input("Number of numeric lab filters", min_value=0, max_value=3, value=0, step=1, key="custom_lab_count"))
    lab_filters: list[dict[str, object]] = []
    for index in range(lab_count):
        columns = st.columns([2.5, 1.2, 1.25], gap="small")
        pair = columns[0].selectbox(
            f"Measurement and unit · filter {index + 1}",
            lab_pairs,
            format_func=lambda item: f"{item[0]} · {lab_map.get(item, '')} · {item[1]}",
            key=f"lab_pair_{index}",
        )
        operator_label = columns[1].selectbox("Comparison", list(OPERATORS), key=f"lab_operator_{index}")
        threshold = columns[2].number_input("Threshold", value=5.7 if pair[0] == "4548-4" else 0.0, step=0.1, format="%.4f", key=f"lab_threshold_{index}")
        lab_filters.append({"code": pair[0], "operator": OPERATORS[operator_label], "value": threshold, "unit": pair[1]})
    if lab_filters:
        payload["labs"] = lab_filters

    st.markdown("#### Age")
    age_enabled = st.checkbox("Apply an age range at a reference date", key="age_enabled")
    age_payload: dict[str, object] | None = None
    if age_enabled:
        age_columns = st.columns(3, gap="small")
        age_date = age_columns[0].date_input("Reference date", value=date.today(), key="age_reference_date")
        age_min_text = age_columns[1].text_input("Minimum age (optional)", key="age_minimum")
        age_max_text = age_columns[2].text_input("Maximum age (optional)", key="age_maximum")
        age_payload = {"reference_date": age_date.isoformat()}
        if age_min_text.strip():
            age_payload["minimum"] = age_min_text.strip()
        if age_max_text.strip():
            age_payload["maximum"] = age_max_text.strip()
        if len(age_payload) > 1:
            payload["age"] = age_payload
        else:
            st.warning("Enter a minimum or maximum age for this filter.")

    st.markdown("#### Temporal relationship")
    temporal_enabled = st.checkbox("Relate a lab measurement to a medication's first prescription", key="temporal_enabled")
    temporal_payload: dict[str, object] | None = None
    if temporal_enabled and medication_names and lab_pairs:
        temporal_cols = st.columns([1.25, 2.4, 1.5], gap="small")
        temporal_med = temporal_cols[0].selectbox("Medication", medication_names, index=_med_index(medication_names), key="temporal_med")
        temporal_pair = temporal_cols[1].selectbox(
            "Laboratory measurement",
            lab_pairs,
            format_func=lambda item: f"{item[0]} · {lab_map.get(item, '')} · {item[1]}",
            key="temporal_lab_pair",
        )
        relation_label = temporal_cols[2].selectbox("Timing", list(RELATIONSHIPS), key="temporal_relation")
        temporal_payload = {"medication_name": temporal_med, "lab_code": temporal_pair[0], "relationship": RELATIONSHIPS[relation_label]}
        payload["temporal"] = temporal_payload
    elif temporal_enabled:
        st.info("A medication and compatible lab measurement are required for a temporal filter.")

    section_title("Readable query preview")
    descriptions: list[str] = []
    if diagnosis_selected:
        descriptions.append("diagnosis " + " or ".join(f"{code} ({diagnosis_descriptions.get(code, '')})" for code in diagnosis_selected))
    if medications_selected:
        descriptions.append("prescription of " + ", ".join(medications_selected))
    if lab_filters:
        descriptions.extend(
            f"{lab_map.get((str(item['code']), str(item['unit'])), str(item['code']))} {item['operator']} {item['value']} {item['unit']}"
            for item in lab_filters
        )
    if age_payload is not None and len(age_payload) > 1:
        age_text = "age as of " + str(age_payload["reference_date"])
        if "minimum" in age_payload:
            age_text += f", at least {age_payload['minimum']}"
        if "maximum" in age_payload:
            age_text += f", at most {age_payload['maximum']}"
        descriptions.append(age_text)
    if first_age_payload:
        descriptions.append(f"age at first {first_age_payload['medication_name']} prescription at least {first_age_payload['minimum_age']}")
    if temporal_payload:
        descriptions.append(f"the selected lab occurs {temporal_payload['relationship'].replace('_', ' ')} the first {temporal_payload['medication_name']} prescription")
    if descriptions:
        st.info("Count distinct patients who satisfy all of these groups: " + "; ".join(descriptions) + ".")
    else:
        st.info("Select one or more supported filters. No query runs until you submit it.")

    if st.button("Run Custom Cohort Query", type="primary", key="run_custom_query"):
        if not payload:
            st.error("Choose at least one complete supported filter before submitting the query.")
        elif age_enabled and age_payload is not None and len(age_payload) == 1:
            st.error("Complete the age filter with a minimum or maximum before submitting.")
        else:
            _show_result(client, "/research/query", payload)
    footer()
