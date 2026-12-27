"""Visual explanation of CohortShield's data flow, controls, and limits."""

from __future__ import annotations

import textwrap

import streamlit as st

from dashboard.theme import footer, hero, section_title


def _card(title: str, label: str, body: str) -> None:
    st.markdown(
        f'<div class="cs-card"><div class="cs-card-title">{label}</div><div class="cs-criterion-title">{title}</div><div class="cs-card-note">{body}</div></div>',
        unsafe_allow_html=True,
    )


def render() -> None:
    hero("Trust & Transparency", "A plain-language view of the platform, its safeguards, and its limits.", "COHORTSHIELD / TRUST CENTER")

    section_title("Architecture")
    st.markdown(
        """<div class="cs-flow">
          <div class="cs-flow-step"><div class="cs-flow-num">LOCAL SOURCE</div><div class="cs-flow-title">CSV files</div><div class="cs-flow-note">Four input tables</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">PYTHON PIPELINE</div><div class="cs-flow-title">Validate + normalize</div><div class="cs-flow-note">Strict dates, references, units</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">RESEARCH STORE</div><div class="cs-flow-title">DuckDB</div><div class="cs-flow-note">Pseudonymous research fields</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">RELEASE CONTROL</div><div class="cs-flow-title">FastAPI + Firewall</div><div class="cs-flow-note">Bound filters, protected counts</div></div><div class="cs-flow-arrow">›</div>
          <div class="cs-flow-step"><div class="cs-flow-num">RESEARCHER UI</div><div class="cs-flow-title">Streamlit</div><div class="cs-flow-note">Aggregate API responses</div></div>
        </div>""",
        unsafe_allow_html=True,
    )
    st.caption("The dashboard communicates with FastAPI. It does not open DuckDB or receive patient-level rows.")

    section_title("Privacy protections")
    columns = st.columns(3, gap="medium")
    cards = [
        ("Stable pseudonyms", "LINKAGE CONTROL", "Patient identifiers are replaced with HMAC-SHA256 tokens before clinical rows are persisted. The key stays local."),
        ("Aggregate-only API", "QUERY BOUNDARY", "Researchers submit structured, allowlisted filters. The API returns counts and never returns records or cohort membership."),
        ("Persistent release checks", "PRIVACY FIREWALL", "Counts below 10 are blocked. Prior released sets are compared in both directions before another result is released."),
    ]
    for column, values in zip(columns, cards):
        with column:
            _card(*values)

    section_title("Data normalization")
    columns = st.columns(3, gap="medium")
    cards = [
        ("Calendar dates", "DATE RULES", "Dates and timestamps are validated. The written calendar date is kept; missing stop dates remain open-ended."),
        ("Conservative units", "MEASUREMENT RULES", "Equivalent labels are normalized, supported conversions are explicit, and incompatible or missing units are not guessed."),
        ("Reviewed medications", "NAME MAPPING", "A generic name is assigned only when one reviewed ingredient is clear. Combination or ambiguous descriptions stay unmapped."),
    ]
    for column, values in zip(columns, cards):
        with column:
            _card(*values)

    section_title("Research methodology")
    st.markdown(
        '<div class="cs-note"><b>Official question:</b> count distinct patients aged 18 or older on their earliest metformin START date, with exact Diabetes code <code>44054006</code> on any date, and an HbA1c observation (<code>4548-4</code>, unit <code>%</code>) strictly above 5.7 on a later written calendar day. A same-day measurement is excluded. This is a cohort rule, not a causal or diagnostic conclusion.</div>',
        unsafe_allow_html=True,
    )

    section_title("Reproducibility")
    columns = st.columns(3, gap="medium")
    reproducibility = [
        ("Metadata-backed filters", "Supported diagnosis codes, medications, and lab units come from the API metadata endpoint."),
        ("Explicit submission", "Research queries run only after the researcher presses a Run button. Results are not cached in the dashboard."),
        ("Auditable pipeline", "Disposition and quality aggregates come from the approved API summary. Original CSVs are not changed."),
    ]
    for column, (title, body) in zip(columns, reproducibility):
        with column:
            _card(title, "REPRODUCIBILITY", body)

    with st.expander("Assumptions and limitations"):
        st.markdown(textwrap.dedent("""\
            - Pseudonymization is not anonymization. The database contains detailed longitudinal clinical values and remains sensitive.
            - The local prototype assumes a trusted operator, protected filesystem permissions, and loopback access. It has no authentication or role management.
            - Pairwise differencing is a heuristic, not formal differential privacy and not a guarantee of anonymity. It can miss inferences across multiple queries, collusion, external data, or prior knowledge.
            - A legitimate query can be blocked if its membership differs from a prior released cohort by fewer than 10 patients. Privacy history can grow over time.
            - Synthetic Attack Lab runs use temporary histories and invented membership. Its reset action cannot alter real research history.
            - The API and dashboard bind to localhost by default. A network deployment would need authentication and additional access controls.
            - Hackathon test fixtures are synthetic. The official clinical CSVs are not copied into test datasets.
        """))
    st.caption("Project-level aggregate analysis and AI contribution records are documented in DATA_ANALYSIS.md and AI_LOG.md.")
    footer()
