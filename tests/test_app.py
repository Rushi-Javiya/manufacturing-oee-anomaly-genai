"""Smoke tests: the Streamlit app renders every tab without raising."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")


def _radio(at, label):
    return next(r for r in at.radio if r.label == label)


@pytest.fixture(scope="module")
def app():
    return AppTest.from_file(APP, default_timeout=180).run()


def test_renders_without_exceptions(app):
    assert not app.exception
    assert [t.label for t in app.tabs] == ["Overview", "Downtime & quality", "Anomalies", "Weekly AI summary"]
    labels = [m.label for m in app.metric]
    assert labels[:4] == ["OEE", "Availability", "Performance", "Quality"]


def test_default_detector_is_the_tuned_one(app):
    assert _radio(app, "Anomaly method").value == "zscore"


def test_summary_button_produces_verified_text(app, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _radio(app, "Writer").set_value("Template (no LLM)")
    app.button[0].click().run()
    assert not app.exception
    assert "OEE" in app.info[0].value
    assert any("verified" in c.value for c in app.caption)


def test_switching_method_and_week_edge_case(app):
    _radio(app, "Anomaly method").set_value("Isolation Forest").run()
    assert not app.exception
    week = next(s for s in app.selectbox if s.label.startswith("Week"))
    week.set_value(week.options[0]).run()  # first week has no prior-week comparison
    assert not app.exception
