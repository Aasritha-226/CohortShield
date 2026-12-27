"""Streamlit entry point for the CohortShield local dashboard."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from dashboard.api_client import APIClient, APIClientError
from dashboard.views import attack_lab, command_center, data_quality, research_studio, trust_transparency
from dashboard.theme import inject_theme


st.set_page_config(
    page_title="CohortShield | Clinical Research",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_theme()
client = APIClient.from_environment()
if "_requested_page" in st.session_state:
    st.session_state["main_navigation"] = st.session_state.pop("_requested_page")

with st.sidebar:
    st.markdown(
        """<div class="cs-brand">
          <svg class="cs-logo" viewBox="0 0 48 52" role="img" aria-label="CohortShield shield logo">
            <path d="M24 2 44 9v15c0 12-8 20-20 26C12 44 4 36 4 24V9L24 2Z" fill="#0D9488"/>
            <path d="M24 7 39 12v12c0 9-5.8 15.4-15 20.5C14.8 39.4 9 33 9 24V12l15-5Z" fill="#0D192B"/>
            <path d="m15 25 6 6 13-14" fill="none" stroke="#5EEAD4" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <div><div class="cs-brand-name">CohortShield</div>
          <div class="cs-brand-tagline">Clinical research, protected.</div></div>
        </div>""",
        unsafe_allow_html=True,
    )
    page = st.radio(
        "Platform",
        ["Command Center", "Research Studio", "Data Quality Observatory", "Privacy Attack Lab", "Trust & Transparency"],
        label_visibility="collapsed",
        key="main_navigation",
    )
    st.markdown("<div class='cs-sidebar-gap'></div>", unsafe_allow_html=True)
    try:
        client.get("/health")
        st.markdown("<span class='cs-status'>API connected</span>", unsafe_allow_html=True)
    except APIClientError:
        st.caption("API unavailable · start the local backend")
    st.markdown("<div class='cs-sidebar-note'>Research counts are returned by the API after Firewall checks.</div>", unsafe_allow_html=True)

if page == "Command Center":
    command_center.render(client)
elif page == "Research Studio":
    research_studio.render(client)
elif page == "Data Quality Observatory":
    data_quality.render(client)
elif page == "Privacy Attack Lab":
    attack_lab.render(client)
else:
    trust_transparency.render()
