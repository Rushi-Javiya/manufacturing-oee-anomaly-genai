import pandas as pd
import pytest

from mfgkpi import anomaly, export_powerbi, oee

DIMS = {
    "dim_date": "date",
    "dim_line": "line_key",
    "dim_shift": "shift_key",
    "dim_downtime_reason": "reason_key",
    "dim_defect_type": "defect_type_key",
}
FOREIGN_KEYS = [
    ("fact_production", "date", "dim_date", "date"),
    ("fact_production", "line_key", "dim_line", "line_key"),
    ("fact_production", "shift_key", "dim_shift", "shift_key"),
    ("fact_downtime", "date", "dim_date", "date"),
    ("fact_downtime", "line_key", "dim_line", "line_key"),
    ("fact_downtime", "shift_key", "dim_shift", "shift_key"),
    ("fact_downtime", "reason_key", "dim_downtime_reason", "reason_key"),
    ("fact_defects", "date", "dim_date", "date"),
    ("fact_defects", "line_key", "dim_line", "line_key"),
    ("fact_defects", "shift_key", "dim_shift", "shift_key"),
    ("fact_defects", "defect_type_key", "dim_defect_type", "defect_type_key"),
    ("fact_alerts", "alert_date", "dim_date", "date"),
    ("fact_alerts", "line_key", "dim_line", "line_key"),
    ("fact_alerts", "shift_key", "dim_shift", "shift_key"),
]
GRAIN = {
    "fact_production": ["date", "shift_key", "line_key"],
    "fact_downtime": ["date", "shift_key", "line_key", "reason_key"],
    "fact_defects": ["date", "shift_key", "line_key", "defect_type_key"],
    "fact_alerts": ["alert_id"],
}


@pytest.fixture(scope="module")
def star(tables):
    _, events = anomaly.run_detection(tables["sensors"])
    return export_powerbi.build_star_schema(tables, events)


def test_dimension_keys_are_unique_and_not_null(star):
    for name, key in DIMS.items():
        assert star[name][key].notna().all(), name
        assert star[name][key].is_unique, name


def test_every_foreign_key_resolves(star):
    for fact, fk, dim, pk in FOREIGN_KEYS:
        assert star[fact][fk].notna().all(), (fact, fk)
        missing = set(star[fact][fk]) - set(star[dim][pk])
        assert not missing, f"{fact}.{fk} has keys not in {dim}.{pk}: {sorted(missing)[:3]}"


def test_fact_grain_is_unique(star):
    for fact, cols in GRAIN.items():
        assert not star[fact].duplicated(cols).any(), f"{fact} violates grain {cols}"


def test_date_dimension_is_contiguous_and_week_starts_on_monday(star):
    d = star["dim_date"]["date"]
    assert (d.diff().dropna() == pd.Timedelta(days=1)).all()
    ws = star["dim_date"]["week_start"]
    assert (ws.dt.weekday == 0).all()
    assert (star["dim_date"].groupby("week_label")["week_start"].nunique() == 1).all()


def test_facts_reconcile_with_source_tables(star, tables):
    prod = tables["production"]
    fp = star["fact_production"]
    assert fp["total_count"].sum() == prod["total_count"].sum()
    assert fp["good_count"].sum() == prod["good_count"].sum()
    assert fp["downtime_min"].sum() == star["fact_downtime"]["downtime_min"].sum()
    assert star["fact_defects"]["defect_count"].sum() == (fp["total_count"] - fp["good_count"]).sum()


def test_no_ratio_columns_are_stored(star):
    banned = {"oee", "availability", "performance", "quality"}
    for name, df in star.items():
        assert not banned & set(df.columns), name


def test_alert_shift_matches_start_hour(star):
    a = star["fact_alerts"].merge(star["dim_shift"], on="shift_key")
    hours = a["start_time"].dt.hour
    in_shift = ((hours - a["start_hour"]) % 24) < 8
    assert in_shift.all()


def test_writes_csvs_that_round_trip(star, tmp_path):
    paths = export_powerbi.write_csvs(star, tmp_path)
    assert {p.stem for p in paths} == set(star)
    back = pd.read_csv(tmp_path / "fact_production.csv", parse_dates=["date"])
    pd.testing.assert_frame_equal(back, star["fact_production"], check_dtype=False)
    alerts = pd.read_csv(tmp_path / "fact_alerts.csv", parse_dates=["alert_date", "start_time", "end_time"])
    assert alerts["start_time"].dt.second.eq(0).all()


def test_ideal_cycle_lives_only_in_the_line_dimension(star, tables):
    fp = star["fact_production"].merge(star["dim_line"], on="line_key")
    ideal = (fp["total_count"] * fp["ideal_cycle_s"] / 60).sum()
    expected = oee.compute_oee(tables["production"]).iloc[0]["ideal_min"]
    assert ideal == pytest.approx(expected)


def test_configure_model_rewrites_only_the_data_folder(tmp_path):
    original = export_powerbi.EXPRESSIONS_FILE.read_text(encoding="utf-8")
    copy = tmp_path / "expressions.tmdl"
    copy.write_text(original, encoding="utf-8", newline="\n")

    data_dir = tmp_path / "my data"
    written = export_powerbi.configure_model(data_dir, copy)

    updated = copy.read_text(encoding="utf-8")
    assert written.endswith(("\\", "/"))
    assert f'expression DataFolder = "{written}" meta [IsParameterQuery=true' in updated
    assert updated.split("meta", 1)[1] == original.split("meta", 1)[1]  # nothing else changed
    assert export_powerbi.configure_model(data_dir, copy) == written  # idempotent


def test_configure_model_rejects_a_file_without_the_parameter(tmp_path):
    bad = tmp_path / "expressions.tmdl"
    bad.write_text("expression Other = 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        export_powerbi.configure_model(tmp_path, bad)
