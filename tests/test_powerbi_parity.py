"""Do the DAX measures mean the same thing as the Python KPI code?

Each helper below re-implements one DAX measure's semantics in pandas, working from
the committed star-schema CSVs exactly as the model loads them (fact rows joined to
dimensions, then summed). The results are compared with the independent oee.py and
weekly.py code that powers the Streamlit dashboard. This validates the *logic and
data* behind the report; it does not run the DAX engine itself.
"""

import numpy as np
import pandas as pd
import pytest

import powerbi_model as pm
from mfgkpi import anomaly, data_gen, export_powerbi, oee, weekly

DATE_COLS = {"date", "week_start", "alert_date", "start_time", "end_time"}
NAMES = ["dim_date", "dim_line", "dim_shift", "dim_downtime_reason", "dim_defect_type",
         "fact_production", "fact_downtime", "fact_defects", "fact_alerts"]


@pytest.fixture(scope="module")
def star():
    out = {}
    for n in NAMES:
        header = pd.read_csv(pm.DATA_DIR / f"{n}.csv", nrows=0).columns
        out[n] = pd.read_csv(pm.DATA_DIR / f"{n}.csv", parse_dates=[c for c in header if c in DATE_COLS])
    return out


@pytest.fixture(scope="module")
def prod(star):
    """fact_production joined to the dimensions the report slices by."""
    return (
        star["fact_production"]
        .merge(star["dim_line"], on="line_key")
        .merge(star["dim_shift"], on="shift_key")
        .merge(star["dim_date"][["date", "week_start"]], on="date")
    )


@pytest.fixture(scope="module")
def source_production():
    return oee.add_week_start(data_gen.generate_all()["production"])


# ---- DAX equivalents -------------------------------------------------------


def dax_kpis(df: pd.DataFrame) -> dict:
    """Planned/Run/Ideal/Total/Good sums, then the ratio measures (DIVIDE -> NaN on 0)."""
    planned, run = df["planned_min"].sum(), df["run_min"].sum()
    ideal = (df["total_count"] * df["ideal_cycle_s"] / 60).sum()  # SUMX + RELATED
    total, good = df["total_count"].sum(), df["good_count"].sum()
    a = run / planned if planned else np.nan
    p = ideal / run if run else np.nan
    q = good / total if total else np.nan
    return {"planned": planned, "downtime": df["downtime_min"].sum(), "run": run, "ideal": ideal,
            "total": total, "good": good, "availability": a, "performance": p, "quality": q,
            "oee": a * p * q}


def dax_oee_prior_week(prod: pd.DataFrame, week: pd.Timestamp, **filt) -> float:
    """CALCULATE([OEE], DATEADD(dim_date[Date], -7, DAY)) with the week selected."""
    sel = prod
    for col, val in filt.items():
        sel = sel[sel[col] == val]
    days = sel.loc[sel["week_start"] == week, "date"].unique()
    shifted = pd.DatetimeIndex(days) - pd.Timedelta(days=7)
    prior = sel[sel["date"].isin(shifted)]
    return dax_kpis(prior)["oee"] if len(prior) else np.nan


# ---- tests -----------------------------------------------------------------


def test_committed_csvs_are_exactly_what_the_generator_produces(tmp_path):
    tables = data_gen.generate_all()
    _, events = anomaly.run_detection(tables["sensors"])
    export_powerbi.write_csvs(export_powerbi.build_star_schema(tables, events), tmp_path)
    for n in NAMES:
        fresh = (tmp_path / f"{n}.csv").read_text(encoding="utf-8")
        committed = (pm.DATA_DIR / f"{n}.csv").read_text(encoding="utf-8")
        assert fresh == committed, f"{n}.csv is stale: re-run python -m mfgkpi.export_powerbi"


def test_overall_kpis_match_oee_module(prod, source_production):
    got = dax_kpis(prod)
    want = oee.compute_oee(source_production).iloc[0]
    for k in ("availability", "performance", "quality", "oee"):
        assert got[k] == pytest.approx(want[k]), k
    assert got["oee"] == pytest.approx(0.701, abs=0.001)  # the figure quoted in the README


def test_kpis_by_line_and_week_match_oee_module(prod, source_production):
    want = oee.compute_oee(source_production, ["week_start", "line"]).set_index(["week_start", "line"])
    checked = 0
    for (week, line), grp in prod.groupby(["week_start", "line_name"]):
        got = dax_kpis(grp)
        for k in ("availability", "performance", "quality", "oee"):
            assert got[k] == pytest.approx(want.loc[(week, line), k]), (week, line, k)
        checked += 1
    assert checked == 12 * 3


def test_kpis_by_shift_are_consistent(prod, source_production):
    by_shift = oee.compute_oee(source_production, ["shift"]).set_index("shift")
    for code, grp in prod.groupby("shift_code"):
        assert dax_kpis(grp)["oee"] == pytest.approx(by_shift.loc[code, "oee"])


def test_prior_week_change_matches_weekly_facts(prod, star, source_production):
    t = data_gen.generate_all()
    empty = pd.DataFrame({"line": [], "start": pd.to_datetime([]), "peak_score": [], "duration_min": [], "top_sensor": []})
    weeks = weekly.available_weeks(t["production"])
    for w in weeks[1:]:
        facts = weekly.weekly_facts(t["production"], t["downtime"], t["defects"], empty, w)
        cur = dax_kpis(prod[prod["week_start"] == w])["oee"]
        pts = round((cur - dax_oee_prior_week(prod, w)) * 100, 1) + 0.0
        assert pts == facts["plant_change_vs_prior_week_pts"]["oee"], w
        for row in facts["lines"]:
            sub = prod[prod["line_name"] == row["line"]]
            cur_l = dax_kpis(sub[sub["week_start"] == w])["oee"]
            pts_l = round((cur_l - dax_oee_prior_week(sub, w)) * 100, 1) + 0.0
            assert pts_l == row["oee_change_vs_prior_week_pts"], (w, row["line"])


def test_first_week_has_no_prior_week(prod):
    first = prod["week_start"].min()
    assert np.isnan(dax_oee_prior_week(prod, first))


def test_loss_waterfall_adds_up_and_matches_oee_module(prod, source_production):
    k = dax_kpis(prod)
    avail_loss = k["downtime"]
    perf_loss = k["run"] - k["ideal"]
    productive = k["ideal"] * k["good"] / k["total"]
    quality_loss = k["ideal"] - productive
    assert avail_loss + perf_loss + quality_loss + productive == pytest.approx(k["planned"])
    # loss shares of planned time plus OEE make 100%
    shares = (avail_loss + perf_loss + quality_loss) / k["planned"]
    assert shares + k["oee"] == pytest.approx(1.0)
    assert productive / k["planned"] == pytest.approx(k["oee"])
    want = oee.loss_breakdown(source_production).iloc[0]
    assert perf_loss == pytest.approx(want["performance_loss_min"])
    assert quality_loss == pytest.approx(want["quality_loss_min"])


def test_rolling_28_day_oee_matches_trailing_weeks(prod, source_production):
    """DATESINPERIOD(Date, MAX(Date), -28, DAY) evaluated at the end of each week."""
    weeks = sorted(prod["week_start"].unique())
    for i, w in enumerate(weeks):
        last_day = w + pd.Timedelta(days=6)
        window = prod[(prod["date"] > last_day - pd.Timedelta(days=28)) & (prod["date"] <= last_day)]
        trailing = source_production[source_production["week_start"].isin(weeks[max(0, i - 3): i + 1])]
        assert dax_kpis(window)["oee"] == pytest.approx(oee.compute_oee(trailing).iloc[0]["oee"])


def _dax_cumulative(values: pd.Series) -> pd.Series:
    """Downtime/Defect Cumulative %: running total of members >= current, over the selected total."""
    return values.map(lambda v: values[values >= v].sum() / values.sum())


def test_pareto_cumulative_matches_sorted_cumsum(star):
    dt = star["fact_downtime"].merge(star["dim_downtime_reason"], on="reason_key")
    de = star["fact_defects"].merge(star["dim_defect_type"], on="defect_type_key")
    for df, cat, val in ((dt, "reason_label", "downtime_min"), (de, "defect_type_label", "defect_count")):
        for week_start in (None, pd.Timestamp("2026-11-02")):
            sel = df
            if week_start is not None:
                sel = df.merge(star["dim_date"][["date", "week_start"]], on="date")
                sel = sel[sel["week_start"] == week_start]
            totals = sel.groupby(cat)[val].sum()
            got = _dax_cumulative(totals).sort_values()
            want = oee.pareto(sel, cat, val).set_index(cat)["cumulative_share"].sort_values()
            assert got.index.tolist() == want.index.tolist()
            assert got.to_numpy() == pytest.approx(want.to_numpy())
            assert got.iloc[-1] == pytest.approx(1.0)


def test_downtime_detail_reconciles_with_production_for_any_slice(star, prod):
    dt = star["fact_downtime"].merge(star["dim_line"], on="line_key").merge(star["dim_shift"], on="shift_key")
    for line in ("Line-1", "Line-2", "Line-3"):
        for code in ("A", "B", "C"):
            a = prod[(prod["line_name"] == line) & (prod["shift_code"] == code)]["downtime_min"].sum()
            b = dt[(dt["line_name"] == line) & (dt["shift_code"] == code)]["downtime_min"].sum()
            assert a == b, (line, code)


def test_alert_measures(star):
    a = star["fact_alerts"]
    assert len(a) == a["alert_id"].nunique()
    count, minutes = len(a), a["duration_min"].sum()
    assert minutes / count == pytest.approx(a["duration_min"].mean())
