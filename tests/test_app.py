"""Verify every Streamlit page renders against PostgreSQL."""
import os

import pytest
from streamlit.testing.v1 import AppTest

from src.extract import ROOT


def test_dashboard_pages_and_filters():
    if not os.getenv("RUN_POSTGRES_TESTS"):
        pytest.skip("Set RUN_POSTGRES_TESTS=1 after loading the warehouse.")
    app = AppTest.from_file(ROOT / "app" / "main.py", default_timeout=35).run()
    assert not app.exception and app.title[0].value == "Time Machine"
    app.slider[0].set_value(1).run()
    assert not app.exception
    assert app.metric[1].value == "9"
    pages = ["Team Profile", "Match Predictor", "Title Race",
             "Home Advantage", "Model Report Card", "Data Health"]
    for page in pages:
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception, page
        assert app.title[0].value == page
    app.sidebar.selectbox[0].set_value("bl2").run()
    app.sidebar.selectbox[1].set_value(2010).run()
    assert not app.exception
    assert any(len(frame.value) == 18 for frame in app.dataframe)

