"""Interactive synthetic demonstrations using the production PrivacyFirewall."""

from __future__ import annotations

import secrets
import tempfile
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import streamlit as st
from pydantic import ValidationError

from cohortshield.api_models import ResearchQueryRequest
from cohortshield.privacy_firewall import PrivacyBlocked, PrivacyFirewall
from dashboard.api_client import APIClient
from dashboard.theme import AMBER, DANGER, NAVY, TEAL, WHITE, footer, hero, section_title


SCENARIOS = {
    "Small cohort suppression": "small",
    "Pairwise differencing attack": "differencing",
    "Equal-sized cohorts, different membership": "equal_size",
    "Identical repeated queries": "identical",
    "Invalid query rejection": "invalid",
}


def _release(firewall: PrivacyFirewall, members: set[str]) -> tuple[bool, int | None]:
    try:
        return True, firewall.release_count(members)
    except PrivacyBlocked:
        return False, None


def run_synthetic_scenarios() -> dict[str, Any]:
    """Calculate decisions with the real Firewall and discard isolated history."""
    key = secrets.token_bytes(32)
    with tempfile.TemporaryDirectory(prefix="cohortshield-synthetic-firewall-") as temporary:
        root = Path(temporary)

        small_members = {f"SYNTH-SMALL-{i:02d}" for i in range(8)}
        small_fw = PrivacyFirewall(root / "small.sqlite3", key, "synthetic-small-v1")
        small_allowed, _ = _release(small_fw, small_members)

        difference_fw = PrivacyFirewall(root / "difference.sqlite3", key, "synthetic-difference-v1")
        broad = {f"SYNTH-DIFF-{i:02d}" for i in range(1, 19)}
        narrow = {f"SYNTH-DIFF-{i:02d}" for i in range(1, 18)}
        broad_allowed, broad_count = _release(difference_fw, broad)
        narrow_allowed, _ = _release(difference_fw, narrow)

        equal_fw = PrivacyFirewall(root / "equal.sqlite3", key, "synthetic-equal-v1")
        equal_a = {f"SYNTH-EQUAL-{i:02d}" for i in range(1, 19)}
        equal_b = {f"SYNTH-EQUAL-{i:02d}" for i in range(2, 19)} | {"SYNTH-EQUAL-NEW"}
        equal_a_allowed, equal_a_count = _release(equal_fw, equal_a)
        equal_b_allowed, _ = _release(equal_fw, equal_b)

        repeat_fw = PrivacyFirewall(root / "repeat.sqlite3", key, "synthetic-repeat-v1")
        repeated_set = {f"SYNTH-REPEAT-{i:02d}" for i in range(1, 13)}
        first_allowed, first_count = _release(repeat_fw, repeated_set)
        repeat_allowed, repeat_count = _release(repeat_fw, set(repeated_set))

        invalid_rejected = False
        try:
            ResearchQueryRequest.model_validate({"sql": "SELECT * FROM patients"})
        except ValidationError:
            invalid_rejected = True

        return {
            "label": "SYNTHETIC DEMONSTRATION DATA · invented membership, temporary isolated histories",
            "small": {"constructed_size": len(small_members), "firewall_allowed": small_allowed},
            "differencing": {
                "broad_size": len(broad), "narrow_size": len(narrow),
                "traditional_minimum_allows_both": len(broad) >= 10 and len(narrow) >= 10,
                "broad_firewall_allowed": broad_allowed, "narrow_firewall_allowed": narrow_allowed,
                "broad_released_count": broad_count,
                "directional_differences": [len(broad - narrow), len(narrow - broad)],
            },
            "equal_size": {
                "size_a": len(equal_a), "size_b": len(equal_b),
                "same_size": len(equal_a) == len(equal_b),
                "traditional_minimum_allows_both": len(equal_a) >= 10 and len(equal_b) >= 10,
                "firewall_allows_a": equal_a_allowed, "firewall_allows_b": equal_b_allowed,
                "synthetic_released_a": equal_a_count,
                "directional_differences": [len(equal_a - equal_b), len(equal_b - equal_a)],
            },
            "identical": {
                "first_allowed": first_allowed, "repeat_allowed": repeat_allowed,
                "first_count": first_count, "repeat_count": repeat_count,
                "directional_differences": [0, 0],
            },
            "invalid_rejected": invalid_rejected,
        }


def _status(allowed: bool, yes: str = "Released", no: str = "Blocked") -> str:
    return f"Allowed — {yes}" if allowed else f"Blocked — {no}"


def _comparison_card(title: str, status: str, note: str, protected: bool = False) -> None:
    color = "#075E59" if protected else "#8A4B00"
    st.markdown(
        f'<div class="cs-card"><div class="cs-card-title">{title}</div><div class="cs-card-value" style="color:{color};font-size:1.05rem">{status}</div><div class="cs-card-note">{note}</div></div>',
        unsafe_allow_html=True,
    )


def _membership_plot(size_a: int, size_b: int, one_sided: bool) -> None:
    slots = list(range(1, max(size_a, size_b) + (1 if not one_sided else 0) + 1))
    a = set(range(1, size_a + 1))
    b = set(range(1, size_b + 1)) if one_sided else (set(range(2, size_b + 1)) | {max(size_a, size_b) + 1})
    fig = go.Figure()
    for y, members, label in [(1, a, "Synthetic cohort A"), (0, b, "Synthetic cohort B")]:
        color_values = [
            AMBER if ((slot in a) != (slot in b)) else TEAL for slot in sorted(members)
        ]
        fig.add_trace(go.Scatter(
            x=sorted(members), y=[y] * len(members), mode="markers",
            marker={"size": 18, "color": color_values, "line": {"color": WHITE, "width": 2}},
            name=label, hovertemplate="Synthetic member slot %{x}<extra></extra>",
        ))
    fig.update_layout(
        height=215, margin={"l": 112, "r": 20, "t": 12, "b": 42},
        paper_bgcolor=WHITE, plot_bgcolor=WHITE, font={"color": NAVY, "size": 11},
        xaxis={"title": "Invented member slot", "tickmode": "array", "tickvals": slots, "ticktext": [f"{slot:02d}" for slot in slots], "range": [.4, max(slots, default=1) + .6], "showgrid": False, "zeroline": False},
        yaxis={"tickmode": "array", "tickvals": [1, 0], "ticktext": ["Cohort A", "Cohort B"], "range": [-.5, 1.5], "showgrid": False, "zeroline": False},
        showlegend=False,
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "responsive": True})
    st.caption("Teal dots are present in both groups. Amber dots mark synthetic membership present in one group only.")


def render(client: APIClient) -> None:
    del client  # The lab has no official-data path by design.
    hero("Privacy Attack Lab", "Explore how minimum counts and membership comparisons respond to synthetic attacks.", "COHORTSHIELD / SYNTHETIC SECURITY LAB")
    st.warning("Synthetic demonstration only. All group sizes and membership patterns below are invented; no official research data or privacy history is accessed.")
    st.markdown("The lab uses the production `PrivacyFirewall` class with a fresh random key and temporary SQLite history for each scenario run. That temporary history is deleted when the simulation ends.")

    selected_label = st.selectbox("Choose a scenario", list(SCENARIOS), key="attack_scenario")
    selected = SCENARIOS[selected_label]
    run_col, reset_col = st.columns([1, 1], gap="medium")
    run_clicked = run_col.button("Run selected synthetic scenario", type="primary", key="run_synthetic_attacks")
    reset_clicked = reset_col.button("Reset synthetic demonstration", key="reset_synthetic_attacks")
    if reset_clicked:
        st.session_state.pop("synthetic_attack_result", None)
        st.info("Synthetic display state cleared. Real research privacy history was not touched.")
    if run_clicked:
        st.session_state["synthetic_attack_result"] = run_synthetic_scenarios()

    result = st.session_state.get("synthetic_attack_result")
    if result is not None:
        st.markdown(f"**{result['label']}**")
        section_title(selected_label)
        if selected == "small":
            scenario = result["small"]
            cols = st.columns(2, gap="medium")
            with cols[0]:
                _comparison_card("Traditional minimum-count rule", _status(scenario["constructed_size"] >= 10), "The invented group is smaller than the minimum release size.")
            with cols[1]:
                _comparison_card("CohortShield Firewall", _status(scenario["firewall_allowed"], no="small-cohort suppression"), "The actual Firewall rejects this synthetic member set.", True)
            st.caption(f"Synthetic demonstration group size: {scenario['constructed_size']}. This is a simulator input, not an official suppressed count.")
        elif selected == "differencing":
            scenario = result["differencing"]
            cols = st.columns(2, gap="medium")
            with cols[0]:
                _comparison_card("Traditional minimum-count rule", "Would allow both", f"Both invented groups meet the minimum: {scenario['broad_size']} and {scenario['narrow_size']}.")
            with cols[1]:
                _comparison_card("CohortShield Firewall", "First released · second blocked" if scenario["broad_firewall_allowed"] and not scenario["narrow_firewall_allowed"] else "Review simulation outcome", "The production member-set check sees a one-person difference and blocks the second release.", True)
            _membership_plot(scenario["broad_size"], scenario["narrow_size"], one_sided=True)
            st.caption("The example is fully synthetic: cohort A has 18 invented members; cohort B has 17 and is nested inside A. The actual Firewall made both decisions.")
        elif selected == "equal_size":
            scenario = result["equal_size"]
            cols = st.columns(2, gap="medium")
            with cols[0]:
                _comparison_card("Traditional minimum-count rule", "Would allow both", f"The invented groups have equal size: {scenario['size_a']} each.")
            with cols[1]:
                _comparison_card("CohortShield Firewall", "First released · second blocked" if scenario["firewall_allows_a"] and not scenario["firewall_allows_b"] else "Review simulation outcome", "Equal counts still have different synthetic membership; the Firewall compares the sets.", True)
            _membership_plot(scenario["size_a"], scenario["size_b"], one_sided=False)
            st.caption("Synthetic membership changes by one invented member in each direction. No official cohort comparison is performed.")
        elif selected == "identical":
            scenario = result["identical"]
            cols = st.columns(2, gap="medium")
            with cols[0]:
                _comparison_card("Traditional minimum-count rule", "Would allow both", "Both invented requests meet the minimum size.")
            with cols[1]:
                _comparison_card("CohortShield Firewall", "Both identical requests released" if scenario["first_allowed"] and scenario["repeat_allowed"] else "Review simulation outcome", "An identical membership set has no difference to disclose.", True)
        else:
            if result["invalid_rejected"]:
                st.success("Pydantic rejected an arbitrary SQL field before query execution. The Firewall was not called, and no research history was touched.")
            else:
                st.markdown(
                    f'<div class="cs-note" style="border-left-color:{DANGER}"><b>Validation check failed.</b> The synthetic validation check did not reject the unsupported field.</div>',
                    unsafe_allow_html=True,
                )

    with st.expander("What the Firewall demonstrates and where it stops"):
        st.markdown(
            """Minimum-count protection blocks small individual results. Pairwise comparison adds a check across released member sets: if either directional difference is from 1 through 9, the next release is blocked. This is a practical heuristic, not formal differential privacy or a guarantee of anonymity. It can miss inferences across several queries, collusion, outside knowledge, or auxiliary data. It can also block legitimate queries whose membership differs by fewer than 10 people.

            Each demonstration uses a random HMAC key, its own temporary history, and invented member labels. Reset clears only the displayed synthetic result; it cannot clear or alter official research history."""
        )
    footer()
