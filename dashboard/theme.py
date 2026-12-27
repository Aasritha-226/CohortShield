"""CohortShield's shared visual language and compact page helpers."""

from __future__ import annotations

import streamlit as st


NAVY = "#0D192B"
TEAL = "#0D9488"
TEAL_LIGHT = "#5EEAD4"
BACKGROUND = "#F1F5F9"
WHITE = "#FFFFFF"
INK = "#0F172A"
MUTED = "#64748B"
AMBER = "#D97706"
DANGER = "#DC2626"
LINE = "#DCE4ED"

__all__ = [
    "NAVY", "TEAL", "TEAL_LIGHT", "BACKGROUND", "WHITE", "INK", "MUTED",
    "AMBER", "DANGER", "LINE", "inject_theme", "hero", "section_title",
    "metric_card", "footer",
]


def inject_theme() -> None:
    st.markdown(
        """
        <style>
        :root {
          --cs-navy:#0D192B; --cs-teal:#0D9488; --cs-light-teal:#5EEAD4;
          --cs-bg:#F1F5F9; --cs-white:#FFFFFF; --cs-ink:#0F172A;
          --cs-muted:#64748B; --cs-amber:#D97706; --cs-danger:__CS_DANGER__;
          --cs-line:#DCE4ED;
        }
        html, body, [data-testid="stAppViewContainer"] { background:var(--cs-bg); }
        .stApp { color:var(--cs-ink); font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }
        [data-testid="stAppViewContainer"] .main .block-container {
          max-width:1600px; padding-top:1.15rem; padding-bottom:2.5rem;
          padding-left:clamp(1.25rem,3vw,3.25rem); padding-right:clamp(1.25rem,3vw,3.25rem);
        }
        [data-testid="stHeader"] { position:sticky; top:0; height:3rem; z-index:1000; background:#F1F5F9; border-bottom:1px solid rgba(220,228,237,.85); }
        [data-testid="stToolbar"] { right:1rem; }
        [data-testid="stSidebar"] { background:var(--cs-navy); border-right:1px solid #24354B; }
        [data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top:1.1rem; }
        [data-testid="stSidebar"] * { color:#E7EEF6; }
        [data-testid="stSidebar"] p { color:#B8C7D8; }
        [data-testid="stSidebar"] [data-testid="stRadio"] label { padding:.58rem .68rem; border-radius:9px; }
        [data-testid="stSidebar"] [data-testid="stRadio"] label:hover { background:#172A41; }
        [data-testid="stSidebar"] [data-testid="stRadio"] input:checked + div { color:#fff; }
        [data-testid="stSidebar"] [data-testid="stRadio"] input:checked + div p { color:#fff; font-weight:700; }
        h1,h2,h3,h4 { color:var(--cs-navy); letter-spacing:-.025em; }
        h1 { font-weight:760; }
        p,li,.stMarkdown,label { color:#27364A; overflow-wrap:anywhere; word-break:normal; }
        [data-testid="stMetric"] { display:flex; flex-direction:column; justify-content:flex-start; min-height:128px; height:100%; background:var(--cs-white); border:1px solid var(--cs-line); border-radius:14px; padding:17px 18px; box-shadow:0 3px 12px rgba(13,25,43,.04); }
        [data-testid="stMetricLabel"] { min-height:2.5rem; white-space:normal; overflow:visible; color:var(--cs-muted); font-size:.84rem; font-weight:650; line-height:1.3; }
        [data-testid="stMetricValue"] { color:var(--cs-navy); font-weight:760; font-variant-numeric:tabular-nums; }
        [data-testid="stMetricDelta"] { display:none; }
        div.stButton > button, div.stFormSubmitButton > button {
          width:100%; min-height:2.75rem; padding:.55rem .95rem; white-space:normal;
          background:var(--cs-teal); color:var(--cs-navy); border:1px solid #08766F; border-radius:9px;
          font-weight:700; line-height:1.25; box-shadow:0 2px 4px rgba(13,25,43,.08);
        }
        div.stButton > button:hover, div.stFormSubmitButton > button:hover { background:#08766F; color:#fff; border-color:#075E59; }
        div.stButton > button:focus-visible, div.stFormSubmitButton > button:focus-visible { outline:3px solid #5EEAD4; outline-offset:2px; box-shadow:none; }
        div.stButton > button:disabled { background:#64748B; color:#fff; }
        [data-testid="stRadio"] input:checked + div::before { background-color:var(--cs-teal)!important; border-color:var(--cs-teal)!important; }
        [data-testid="stCheckbox"] input:checked + div::before { background-color:var(--cs-teal)!important; border-color:var(--cs-teal)!important; }
        [data-testid="stAlert"] { border-radius:12px; overflow-wrap:anywhere; }
        [data-testid="stExpander"] { background:#fff; border:1px solid var(--cs-line); border-radius:12px; }
        [data-testid="stPlotlyChart"] { min-width:0; overflow:visible; }
        [data-testid="stHorizontalBlock"] { gap:1rem; }
        .cs-brand { display:flex; align-items:center; gap:11px; padding:4px 5px 24px; }
        .cs-logo { width:43px; height:47px; flex:none; }
        .cs-brand-name { color:#fff; font-size:1.36rem; font-weight:780; letter-spacing:-.035em; line-height:1.15; }
        .cs-brand-tagline { color:#AFC0D1; font-size:.74rem; line-height:1.3; margin-top:5px; }
        .cs-sidebar-gap { height:12px; }
        .cs-sidebar-note { color:#AFC0D1; font-size:.76rem; line-height:1.5; padding:10px 8px; border-top:1px solid #293B51; }
        .cs-kicker { text-transform:uppercase; letter-spacing:.13em; font-size:.68rem; font-weight:800; color:#9CEAE1; margin:0 0 .45rem; }
        .cs-hero { display:flex; align-items:center; justify-content:space-between; gap:1.5rem; background:var(--cs-navy); color:#fff; border:1px solid #22344B; border-left:4px solid var(--cs-teal); border-radius:16px; padding:19px 24px; margin:0 0 18px; box-shadow:0 8px 24px rgba(13,25,43,.08); }
        .cs-hero h1 { color:#fff; margin:0; font-size:clamp(1.55rem,2.3vw,2rem); line-height:1.15; }
        .cs-hero p { color:#CBD6E2; margin:.4rem 0 0; font-size:.92rem; line-height:1.45; }
        .cs-hero-mark { color:#9CEAE1; font-size:1.6rem; flex:none; }
        .cs-card { box-sizing:border-box; height:100%; min-height:112px; background:#fff; border:1px solid var(--cs-line); border-radius:13px; padding:16px 18px; box-shadow:0 3px 12px rgba(13,25,43,.035); overflow-wrap:anywhere; }
        .cs-card-title { color:var(--cs-muted); font-size:.74rem; font-weight:750; text-transform:uppercase; letter-spacing:.065em; line-height:1.35; }
        .cs-card-value { color:var(--cs-navy); font-size:1.45rem; font-weight:760; line-height:1.2; margin:.42rem 0 .18rem; font-variant-numeric:tabular-nums; }
        .cs-card-note { color:var(--cs-muted); font-size:.8rem; line-height:1.45; }
        .cs-section { color:var(--cs-navy); border-bottom:1px solid var(--cs-line); padding-bottom:.46rem; margin:1rem 0 .75rem; }
        .cs-note { background:#EAF5F4; border:1px solid #C8E7E3; border-left:4px solid var(--cs-teal); padding:13px 15px; border-radius:0 10px 10px 0; color:#26394B; line-height:1.55; overflow-wrap:anywhere; }
        .cs-note p { margin:.2rem 0; }
        .cs-status { display:inline-flex; align-items:center; gap:7px; padding:6px 10px; border-radius:999px; background:#DDF5F1; color:#075E59; font-size:.78rem; font-weight:750; }
        .cs-status::before { content:""; width:8px; height:8px; border-radius:50%; background:var(--cs-teal); }
        .cs-status-warn { background:#FFF4DF; color:#8A4B00; }
        .cs-status-warn::before { background:var(--cs-amber); }
        .cs-flow { display:flex; align-items:stretch; gap:.45rem; }
        .cs-flow-step { flex:1; min-width:0; padding:12px 11px; border:1px solid var(--cs-line); border-radius:11px; background:#fff; }
        .cs-flow-num { color:#08766F; font-size:.68rem; font-weight:800; letter-spacing:.08em; }
        .cs-flow-title { color:var(--cs-navy); font-size:.83rem; font-weight:760; margin:.25rem 0; }
        .cs-flow-note { color:var(--cs-muted); font-size:.72rem; line-height:1.35; }
        .cs-flow-arrow { align-self:center; color:#91A0B1; font-size:1.2rem; }
        .cs-criterion { min-height:120px; height:100%; }
        .cs-criterion-label { color:#08766F; font-size:.7rem; font-weight:800; text-transform:uppercase; letter-spacing:.08em; }
        .cs-criterion-title { margin:.45rem 0 .3rem; color:var(--cs-navy); font-weight:760; }
        .cs-criterion-copy { color:var(--cs-muted); font-size:.83rem; line-height:1.45; }
        .cs-result { background:linear-gradient(135deg,#0D192B,#172C43); border:1px solid #28445D; border-radius:15px; padding:20px 22px; color:#fff; }
        .cs-result-kicker { color:#9CEAE1; font-size:.72rem; font-weight:800; text-transform:uppercase; letter-spacing:.09em; }
        .cs-result-value { color:#fff; font-size:2.1rem; line-height:1.15; font-weight:800; margin:.4rem 0; font-variant-numeric:tabular-nums; }
        .cs-result-copy { color:#CBD6E2; font-size:.84rem; line-height:1.45; }
        .cs-footer { color:#718198; border-top:1px solid var(--cs-line); padding-top:11px; margin-top:23px; font-size:.75rem; line-height:1.45; }
        @media (max-width:900px) { .cs-hero {padding:17px 19px;} .cs-flow {flex-wrap:wrap;} .cs-flow-step {flex-basis:27%;} }
        @media (max-width:640px) { .cs-hero {align-items:flex-start;} .cs-hero-mark {display:none;} [data-testid="stAppViewContainer"] .main .block-container {padding-left:1rem;padding-right:1rem;} }
        </style>
        """.replace("__CS_DANGER__", DANGER),
        unsafe_allow_html=True,
    )


def hero(title: str, subtitle: str, kicker: str = "COHORTSHIELD / RESEARCH PLATFORM") -> None:
    st.markdown(
        f'<section class="cs-hero"><div><div class="cs-kicker">{kicker}</div><h1>{title}</h1><p>{subtitle}</p></div><div class="cs-hero-mark" aria-hidden="true">◈</div></section>',
        unsafe_allow_html=True,
    )


def section_title(title: str) -> None:
    st.markdown(f'<h3 class="cs-section">{title}</h3>', unsafe_allow_html=True)


def metric_card(title: str, value: str, note: str = "") -> None:
    st.markdown(
        f'<div class="cs-card"><div class="cs-card-title">{title}</div><div class="cs-card-value">{value}</div><div class="cs-card-note">{note}</div></div>',
        unsafe_allow_html=True,
    )


def footer() -> None:
    st.markdown(
        '<div class="cs-footer">CohortShield · Aggregate research only · This interface does not provide patient records.</div>',
        unsafe_allow_html=True,
    )
