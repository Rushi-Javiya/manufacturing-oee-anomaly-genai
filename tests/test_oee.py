import numpy as np
import pandas as pd
import pytest

from mfgkpi import oee


def _prod(rows):
    base = {"date": pd.Timestamp("2026-09-07"), "shift": "A", "line": "Line-1", "ideal_cycle_s": 30.0}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_oee_hand_calculation():
    # 450 planned, 50 down -> run 400. Ideal: 600 units x 30 s = 300 min -> P = 0.75.
    # 570 good of 600 -> Q = 0.95. A = 400/450.
    df = _prod([dict(planned_min=450, downtime_min=50, run_min=400, total_count=600, good_count=570)])
    r = oee.compute_oee(df).iloc[0]
    assert r["availability"] == pytest.approx(400 / 450)
    assert r["performance"] == pytest.approx(0.75)
    assert r["quality"] == pytest.approx(0.95)
    assert r["oee"] == pytest.approx((400 / 450) * 0.75 * 0.95)


def test_aggregation_is_weighted_not_mean_of_ratios():
    df = _prod(
        [
            dict(planned_min=450, downtime_min=0, run_min=450, total_count=900, good_count=900),
            dict(planned_min=450, downtime_min=0, run_min=450, total_count=100, good_count=0),
        ]
    )
    q = oee.compute_oee(df).iloc[0]["quality"]
    assert q == pytest.approx(900 / 1000)  # a mean of ratios would give 0.5


def test_loss_breakdown_sums_to_planned_time():
    df = _prod([dict(planned_min=450, downtime_min=50, run_min=400, total_count=600, good_count=570)])
    lb = oee.loss_breakdown(df).iloc[0]
    parts = lb[["availability_loss_min", "performance_loss_min", "quality_loss_min", "fully_productive_min"]]
    assert parts.sum() == pytest.approx(lb["planned_min"])
    assert lb["fully_productive_min"] == pytest.approx(450 * (400 / 450) * 0.75 * 0.95)


def test_zero_denominators_give_nan_not_error():
    df = _prod([dict(planned_min=450, downtime_min=450, run_min=0, total_count=0, good_count=0)])
    r = oee.compute_oee(df).iloc[0]
    assert np.isnan(r["performance"]) and np.isnan(r["quality"]) and np.isnan(r["oee"])


def test_week_start_is_monday():
    df = pd.DataFrame({"date": pd.to_datetime(["2026-09-07", "2026-09-13", "2026-09-14"])})
    out = oee.add_week_start(df)
    assert list(out["week_start"].dt.strftime("%Y-%m-%d")) == ["2026-09-07", "2026-09-07", "2026-09-14"]


def test_pareto_sorted_and_cumulative_reaches_one():
    df = pd.DataFrame({"reason": ["a", "b", "a", "c"], "minutes": [5, 30, 15, 10]})
    p = oee.pareto(df, "reason", "minutes")
    assert list(p["reason"]) == ["b", "a", "c"]
    assert p["cumulative_share"].iloc[-1] == pytest.approx(1.0)


def test_generated_data_has_sane_kpis(tables):
    p = oee.add_week_start(tables["production"])
    k = oee.compute_oee(p, ["week_start", "line"])
    for col in oee.KPI_COLUMNS:
        assert k[col].between(0, 1).all()
    # Downtime detail must reconcile with the production log.
    dt = tables["downtime"].groupby(["date", "shift", "line"])["minutes"].sum().sum()
    assert dt == tables["production"]["downtime_min"].sum()
    # Defect detail must reconcile too.
    prod = tables["production"]
    assert tables["defects"]["count"].sum() == (prod["total_count"] - prod["good_count"]).sum()
