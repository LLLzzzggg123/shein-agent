"""Shared workbench design tokens and the Streamlit theme entry point."""

from pathlib import Path

import streamlit as st


TABLE_ROW_HEIGHT = 38
TABLE_STRIPE = "rgba(54, 120, 155, 0.085)"
EVIDENCE_RED = "#df2626"

_STYLESHEET = Path(__file__).with_name("theme.css")


def apply_theme():
    st.html(_STYLESHEET)
