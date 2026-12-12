import numpy as np
import pandas as pd
import pytest

from mfgkpi import anomaly
from mfgkpi import config as C
from mfgkpi import data_gen


@pytest.fixture(scope="module")
def sensors():
    cfg = C.SimConfig(start="2026-09-07", weeks=4, seed=11)
    return data_gen.generate_all(cfg)


def test_features_cover_every_reading(sensors):
    feats = anomaly.build_features(sensors["sensors"])
    assert len(feats) == len(sensors["sensors"])
    assert not feats.filter(like="_z").isna().any().any()


@pytest.mark.parametrize("method", anomaly.METHODS)
def test_detect_adds_scores_and_flags(sensors, method):
    flagged, events = anomaly.run_detection(sensors["sensors"], method)
    assert len(flagged) == len(sensors["sensors"])
    assert flagged["is_anomaly"].dtype == bool
    assert flagged["is_anomaly"].any()
    assert {"line", "start", "end", "duration_min", "top_sensor"} <= set(events.columns)


def test_unknown_method_rejected(sensors):
    with pytest.raises(ValueError):
        anomaly.detect(sensors["sensors"], method="magic")
    with pytest.raises(ValueError):
        anomaly.run_detection(sensors["sensors"], method="magic")


def test_default_detector_finds_most_faults_with_few_false_alarms(sensors):
    flagged, events = anomaly.run_detection(sensors["sensors"])
    result = anomaly.evaluate(flagged, events, sensors["faults"])
    assert result["event_recall"] >= 0.8
    assert result["false_alerts_per_week"] <= 2


def test_event_top_sensor_matches_fault_signature(sensors):
    flagged, events = anomaly.run_detection(sensors["sensors"])
    faults = sensors["faults"]
    expected = {"overheating": "temperature_c", "pressure_leak": "pressure_bar"}
    checked = 0
    for f in faults[faults["fault_type"].isin(expected)].itertuples():
        hit = events[(events["line"] == f.line) & (events["start"] < f.end) & (events["end"] > f.start)]
        if len(hit):
            assert hit.iloc[0]["top_sensor"] == expected[f.fault_type]
            checked += 1
    assert checked > 0


def _flag_frame(flags):
    ts = pd.date_range("2026-09-07", periods=len(flags), freq="5min")
    df = pd.DataFrame({"timestamp": ts, "line": "Line-1", "is_anomaly": flags, "anomaly_score": 1.0})
    for s in C.SENSORS:
        df[f"{s}_zs"] = 0.0
    df["temperature_c_zs"] = 5.0
    return df


def test_to_events_merges_gaps_and_drops_glitches():
    flags = np.zeros(40, dtype=bool)
    flags[[3]] = True  # lone glitch -> dropped
    flags[[10, 11, 13, 14]] = True  # gap of one reading -> single event
    events = anomaly.to_events(_flag_frame(flags), max_gap_samples=3, min_samples=2)
    assert len(events) == 1
    e = events.iloc[0]
    assert e["n_flagged"] == 4
    assert e["top_sensor"] == "temperature_c"
    assert e["duration_min"] == 5 * 5


def test_to_events_empty_when_nothing_flagged():
    events = anomaly.to_events(_flag_frame(np.zeros(20, dtype=bool)))
    assert events.empty and "start" in events.columns


def test_evaluate_counts_detected_and_false_events():
    t0 = pd.Timestamp("2026-09-07 08:00")
    faults = pd.DataFrame(
        {"line": ["Line-1", "Line-1"], "start": [t0, t0 + pd.Timedelta(hours=10)],
         "end": [t0 + pd.Timedelta(hours=1), t0 + pd.Timedelta(hours=11)]}
    )
    events = pd.DataFrame(
        {"line": ["Line-1", "Line-1"],
         "start": [t0 + pd.Timedelta(minutes=10), t0 + pd.Timedelta(hours=5)],
         "end": [t0 + pd.Timedelta(minutes=40), t0 + pd.Timedelta(hours=5, minutes=30)]}
    )
    flagged = pd.DataFrame(
        {"timestamp": pd.date_range(t0, periods=200, freq="5min"),
         "is_fault": False, "is_anomaly": False}
    )
    r = anomaly.evaluate(flagged, events, faults)
    assert r["faults_detected"] == 1
    assert r["event_recall"] == 0.5
    assert r["false_alert_events"] == 1
    assert r["median_detection_delay_min"] == 10.0
