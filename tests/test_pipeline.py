import pandas as pd

from mfgkpi import config as C
from mfgkpi import data_gen, pipeline


def test_pipeline_writes_dataset_alerts_and_grounded_report(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = pipeline.run(
        data_dir=tmp_path / "data",
        report_dir=tmp_path / "reports",
        cfg=C.SimConfig(weeks=3, seed=5),
        provider="template",
    )
    assert data_gen.dataset_exists(tmp_path / "data")
    assert (tmp_path / "data" / "alerts.csv").exists()
    assert out["summary"].grounded

    week = out["facts"]["week_start"]
    report = (tmp_path / "reports" / f"weekly_{week}.md").read_text(encoding="utf-8")
    assert report.startswith("# Weekly KPI summary")
    assert "number check verified" in report


def test_pipeline_reuses_existing_data(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    kwargs = dict(data_dir=tmp_path / "d", report_dir=tmp_path / "r", cfg=C.SimConfig(weeks=2, seed=5), provider="template")
    pipeline.run(**kwargs)
    before = pd.read_csv(tmp_path / "d" / "production.csv")
    pipeline.run(**{**kwargs, "cfg": C.SimConfig(weeks=2, seed=999)})  # ignored: data already on disk
    after = pd.read_csv(tmp_path / "d" / "production.csv")
    pd.testing.assert_frame_equal(before, after)


def test_load_or_generate_creates_default_dataset(tmp_path):
    tables = pipeline.load_or_generate(tmp_path)
    assert data_gen.dataset_exists(tmp_path)
    assert len(tables["production"]) == 12 * 7 * 3 * 3
