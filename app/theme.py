"""Shared visual styling for the dashboard."""

from pathlib import Path

import streamlit as st

STYLE = Path(__file__).with_name("style.css")


def load_theme() -> None:
    """Load the dashboard stylesheet once per render."""
    st.html(STYLE)
