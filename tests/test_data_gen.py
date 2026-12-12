import pandas as pd

from mfgkpi import config as C
from mfgkpi import data_gen


def test_generation_is_deterministic(small_cfg):
    a = data_gen.generate_all(small_cfg)
    b = data_gen.generate_all(small_cfg)
    for name in data_gen.TABLES:
        pd.testing.assert_frame_equal(a[name], b[name])


def test_different_seed_changes_data(small_cfg):
    other = data_gen.generate_all(C.SimConfig(start=small_cfg.start, weeks=small_cfg.weeks, seed=8))
    prod = data_gen.generate_all(small_cfg)["production"]
    assert not prod["total_count"].equals(other["production"]["total_count"])


def test_row_counts(tables, small_cfg):
    days = small_cfg.weeks * 7
    assert len(tables["production"]) == days * len(C.SHIFTS) * len(C.LINES)
    assert len(tables["sensors"]) == days * 24 * 60 // C.SAMPLE_MINUTES * len(C.LINES)


def test_good_never_exceeds_total_and_run_time_positive(tables):
    p = tables["production"]
    assert (p["good_count"] <= p["total_count"]).all()
    assert (p["run_min"] > 0).all()
    assert (p["run_min"] + p["downtime_min"] == p["planned_min"]).all()


def test_fault_labels_match_fault_table(tables):
    s, f = tables["sensors"], tables["faults"]
    assert set(s.loc[s["is_fault"], "fault_id"].dropna().astype(int)) <= set(f["fault_id"])
    assert s["is_fault"].any()


def test_fault_raises_matching_sensor(tables):
    s, f = tables["sensors"], tables["faults"]
    heat = f[f["fault_type"] == "overheating"]
    if heat.empty:
        return
    row = heat.iloc[0]
    line = s[s["line"] == row["line"]]
    inside = line[(line["timestamp"] >= row["start"]) & (line["timestamp"] < row["end"])]
    outside = line[~line["is_fault"]]
    assert inside["temperature_c"].max() > outside["temperature_c"].quantile(0.999)


def test_save_and_load_roundtrip(tables, tmp_path):
    data_gen.save_dataset(tables, tmp_path)
    assert data_gen.dataset_exists(tmp_path)
    loaded = data_gen.load_dataset(tmp_path)
    assert loaded["production"]["date"].dtype.kind == "M"
    assert len(loaded["sensors"]) == len(tables["sensors"])
