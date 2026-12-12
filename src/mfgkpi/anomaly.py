"""Anomaly detection on process sensor data.

Pipeline
    1. Per line and sensor, remove the daily cycle (median per time-of-day slot)
       and then slow drift (trailing 24 h rolling median) so normal operation is
       not mistaken for a fault.
    2. Scale the residual with a robust (MAD) scale -> z-score, plus a 30-minute
       smoothed z-score so gradual ramps are visible.
    3. Score every reading with either
         - "iforest": Isolation Forest on the multivariate z features, or
         - "zscore":  the largest |smoothed z| across sensors (a simple baseline).
    4. Merge consecutive flagged readings into alert events and drop one-sample
       blips (sensor glitches).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from . import config as C

BASELINE_WINDOW = 24 * 60 // C.SAMPLE_MINUTES  # 24 h of samples
SMOOTH_WINDOW = 6  # 30 min
METHODS = ("iforest", "zscore")

# Settings tuned on simulation seeds 1-3 and reported on held-out seeds 10-14
# (see docs/anomaly_benchmark.md). min_samples = shortest alert kept, in readings.
METHOD_DEFAULTS = {
    "zscore": {"z_threshold": 4.0, "min_samples": 2},
    "iforest": {"contamination": 0.012, "min_samples": 3},
}
DEFAULT_METHOD = "zscore"


def build_features(sensors: pd.DataFrame) -> pd.DataFrame:
    """Robust z-score features per line. Row order matches the input (sorted)."""
    frames = []
    for line, g in sensors.sort_values(["line", "timestamp"]).groupby("line", sort=False):
        feats = pd.DataFrame({"timestamp": g["timestamp"].to_numpy(), "line": line})
        slot = ((g["timestamp"].dt.hour * 60 + g["timestamp"].dt.minute) // 30).reset_index(drop=True)
        for s in C.SENSORS:
            x = g[s].reset_index(drop=True)
            # Time-of-day profile (median per 30-min slot) removes the daily cycle;
            # computed over the whole history, which is fine for batch scoring and
            # robust because faults are a small minority of readings.
            x = x - x.groupby(slot).transform("median")
            baseline = (
                x.rolling(BASELINE_WINDOW, min_periods=BASELINE_WINDOW // 4).median().shift(1)
            )
            baseline = baseline.fillna(x.expanding().median())
            resid = x - baseline
            scale = 1.4826 * (resid - resid.median()).abs().median()
            z = resid / max(scale, 1e-9)
            feats[f"{s}_z"] = z.to_numpy()
            feats[f"{s}_zs"] = z.rolling(SMOOTH_WINDOW, min_periods=1).mean().to_numpy()
        frames.append(feats)
    return pd.concat(frames, ignore_index=True)


def _feature_cols(feats: pd.DataFrame, suffix: str | None = None) -> list[str]:
    cols = [c for c in feats.columns if c.endswith("_z") or c.endswith("_zs")]
    return [c for c in cols if suffix is None or c.endswith(suffix)]


def detect(
    sensors: pd.DataFrame,
    method: str = "iforest",
    contamination: float = METHOD_DEFAULTS["iforest"]["contamination"],
    z_threshold: float = METHOD_DEFAULTS["zscore"]["z_threshold"],
    seed: int = 42,
) -> pd.DataFrame:
    """Return sensors with `anomaly_score` (higher = more abnormal) and `is_anomaly`."""
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}, got {method!r}")

    feats = build_features(sensors)
    scores = np.zeros(len(feats))
    flags = np.zeros(len(feats), dtype=bool)

    for line in feats["line"].unique():
        mask = (feats["line"] == line).to_numpy()
        if method == "iforest":
            X = feats.loc[mask, _feature_cols(feats)].to_numpy()
            model = IsolationForest(n_estimators=200, random_state=seed, n_jobs=-1).fit(X)
            s = -model.score_samples(X)
            scores[mask] = s
            flags[mask] = s >= np.quantile(s, 1 - contamination)
        else:
            zs = feats.loc[mask, _feature_cols(feats, "_zs")].abs().max(axis=1).to_numpy()
            scores[mask] = zs
            flags[mask] = zs >= z_threshold

    out = feats[["timestamp", "line"]].copy()
    out = out.merge(
        sensors[["timestamp", "line"] + C.SENSORS + [c for c in ("is_fault", "fault_id") if c in sensors]],
        on=["timestamp", "line"],
        how="left",
    )
    out["anomaly_score"] = scores
    out["is_anomaly"] = flags
    for c in _feature_cols(feats, "_zs"):
        out[c] = feats[c].to_numpy()
    return out


def to_events(
    flagged: pd.DataFrame, max_gap_samples: int = 3, min_samples: int = 2
) -> pd.DataFrame:
    """Merge flagged readings into alert events.

    Flags closer than `max_gap_samples` are joined; events shorter than
    `min_samples` readings are discarded as glitches.
    """
    cols = ["line", "start", "end", "duration_min", "n_flagged", "peak_score", "top_sensor"]
    rows = []
    step = pd.Timedelta(minutes=C.SAMPLE_MINUTES)
    for line, g in flagged.sort_values(["line", "timestamp"]).groupby("line", sort=False):
        g = g.reset_index(drop=True)
        hits = g.index[g["is_anomaly"]].to_numpy()
        if len(hits) == 0:
            continue
        breaks = np.where(np.diff(hits) > max_gap_samples)[0] + 1
        for grp in np.split(hits, breaks):
            if len(grp) < min_samples:
                continue
            seg = g.iloc[grp[0] : grp[-1] + 1]
            zs = seg[[f"{s}_zs" for s in C.SENSORS]].abs().mean()
            rows.append(
                {
                    "line": line,
                    "start": seg["timestamp"].iloc[0],
                    "end": seg["timestamp"].iloc[-1] + step,
                    "duration_min": len(seg) * C.SAMPLE_MINUTES,
                    "n_flagged": int(len(grp)),
                    "peak_score": float(seg["anomaly_score"].max()),
                    "top_sensor": zs.idxmax().removesuffix("_zs"),
                }
            )
    events = pd.DataFrame(rows, columns=cols)
    return events.sort_values("start").reset_index(drop=True)


def run_detection(
    sensors: pd.DataFrame, method: str = DEFAULT_METHOD, **overrides
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Detect + merge into alert events using the tuned defaults for `method`."""
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}, got {method!r}")
    params = {**METHOD_DEFAULTS[method], **overrides}
    min_samples = params.pop("min_samples")
    flagged = detect(sensors, method=method, **params)
    return flagged, to_events(flagged, min_samples=min_samples)


def evaluate(
    flagged: pd.DataFrame, events: pd.DataFrame, faults: pd.DataFrame
) -> dict[str, float]:
    """Score the detector against injected faults.

    Point metrics compare flagged readings with `is_fault`. Event metrics are the
    ones an operator cares about: was each real fault caught, and how many alerts
    were false alarms?
    """
    y, p = flagged["is_fault"].to_numpy(bool), flagged["is_anomaly"].to_numpy(bool)
    tp, fp, fn = int((y & p).sum()), int((~y & p).sum()), int((y & ~p).sum())
    precision = tp / (tp + fp) if tp + fp else float("nan")
    recall = tp / (tp + fn) if tp + fn else float("nan")
    f1 = 2 * precision * recall / (precision + recall) if tp else 0.0

    detected, delays = 0, []
    for f in faults.itertuples():
        hit = events[(events["line"] == f.line) & (events["start"] < f.end) & (events["end"] > f.start)]
        if len(hit):
            detected += 1
            delays.append(max(0.0, (hit["start"].min() - f.start).total_seconds() / 60))

    false_events = 0
    for e in events.itertuples():
        overlap = faults[(faults["line"] == e.line) & (faults["start"] < e.end) & (faults["end"] > e.start)]
        false_events += int(overlap.empty)

    span_weeks = (flagged["timestamp"].max() - flagged["timestamp"].min()).days / 7 or 1
    return {
        "point_precision": round(precision, 3),
        "point_recall": round(recall, 3),
        "point_f1": round(f1, 3),
        "faults": int(len(faults)),
        "faults_detected": detected,
        "event_recall": round(detected / len(faults), 3) if len(faults) else float("nan"),
        "alert_events": int(len(events)),
        "false_alert_events": false_events,
        "false_alerts_per_week": round(false_events / span_weeks, 2),
        "median_detection_delay_min": round(float(np.median(delays)), 1) if delays else float("nan"),
    }
