"""Synthetic production data for a 3-line assembly plant.

Faults are generated first and drive both the equipment-failure downtime in the
production log and (see `generate_sensors`) the sensor signatures, so the three
views of the plant tell a consistent story.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import lfilter

from . import config as C

WEEK_MIN = 7 * 24 * 60
TABLES = ["production", "downtime", "defects", "faults", "sensors"]
DATE_COLUMNS = {
    "production": ["date", "shift_start"],
    "downtime": ["date"],
    "defects": ["date"],
    "faults": ["start", "end"],
    "sensors": ["timestamp"],
}


def generate_faults(cfg: C.SimConfig, rng: np.random.Generator) -> pd.DataFrame:
    """Equipment fault episodes (ground truth for the anomaly detector)."""
    start = pd.Timestamp(cfg.start)
    rows = []
    for line in C.LINES:
        for week in range(cfg.weeks):
            n = C.STORY_FAULT_COUNT.get((line, week))
            if n is None:
                n = int(rng.poisson(C.BASE_FAULTS_PER_WEEK))
            if n == 0:
                continue
            week_start = start + pd.Timedelta(weeks=week)
            slot = WEEK_MIN / n
            for k in range(n):
                duration = int(rng.integers(6, 37)) * C.SAMPLE_MINUTES  # 30-180 min
                offset = rng.uniform(0, slot - duration)
                begin = int((slot * k + offset) // C.SAMPLE_MINUTES) * C.SAMPLE_MINUTES
                rows.append(
                    {
                        "line": line,
                        "fault_type": str(rng.choice(C.FAULT_TYPES)),
                        "start": week_start + pd.Timedelta(minutes=begin),
                        "duration_min": duration,
                        "severity": round(float(rng.uniform(0.6, 1.0)), 2),
                    }
                )
    faults = pd.DataFrame(rows).sort_values(["start", "line"]).reset_index(drop=True)
    faults["end"] = faults["start"] + pd.to_timedelta(faults["duration_min"], unit="m")
    faults.insert(0, "fault_id", range(1, len(faults) + 1))
    return faults


def generate_production(
    cfg: C.SimConfig, faults: pd.DataFrame, rng: np.random.Generator
) -> dict[str, pd.DataFrame]:
    """Shift-level production log plus downtime and defect detail tables."""
    start = pd.Timestamp(cfg.start)
    prod_rows, downtime_rows, defect_rows = [], [], []

    for d in range(cfg.weeks * 7):
        day = start + pd.Timedelta(days=d)
        week = d // 7
        for shift in C.SHIFTS:
            s_start = day + pd.Timedelta(hours=C.SHIFT_START_HOUR[shift])
            s_end = s_start + pd.Timedelta(minutes=C.SHIFT_MINUTES)
            for line in C.LINES:
                events: dict[str, float] = {}

                if rng.random() < 0.5:
                    events["changeover"] = max(10.0, rng.normal(28, 6))
                events["minor_stops"] = float(rng.exponential(22))
                if rng.random() < 0.12:
                    events["material_shortage"] = float(rng.uniform(10, 35))

                in_shift = faults[
                    (faults["line"] == line)
                    & (faults["start"] >= s_start)
                    & (faults["start"] < s_end)
                ]
                if len(in_shift):
                    failure = sum(
                        0.6 * f.duration_min + rng.uniform(10, 30)
                        for f in in_shift.itertuples()
                    )
                    events["equipment_failure"] = float(failure)

                cap = 0.85 * C.PLANNED_TIME_MIN
                total = sum(events.values())
                scale = min(1.0, cap / total) if total else 1.0
                events = {k: round(v * scale) for k, v in events.items()}
                events = {k: v for k, v in events.items() if v > 0}
                downtime = int(sum(events.values()))
                run_min = C.PLANNED_TIME_MIN - downtime

                perf = (
                    C.PERFORMANCE_MEAN[line]
                    + C.STORY_PERFORMANCE_DELTA.get((line, week), 0.0)
                    + rng.normal(0, 0.04)
                )
                perf = float(np.clip(perf, 0.6, 0.98))
                ideal = C.IDEAL_CYCLE_S[line]
                total_count = int(run_min * 60 / ideal * perf)

                reject = C.STORY_REJECT_RATE.get((line, week), C.BASE_REJECT_RATE[line])
                reject = float(np.clip(reject + rng.normal(0, 0.004), 0.005, 0.2))
                n_defects = int(rng.binomial(total_count, reject))
                mix = C.STORY_DEFECT_MIX.get((line, week), C.BASE_DEFECT_MIX)
                by_type = rng.multinomial(n_defects, mix)

                key = {"date": day.normalize(), "shift": shift, "line": line}
                prod_rows.append(
                    {
                        **key,
                        "shift_start": s_start,
                        "planned_min": C.PLANNED_TIME_MIN,
                        "downtime_min": downtime,
                        "run_min": run_min,
                        "ideal_cycle_s": ideal,
                        "total_count": total_count,
                        "good_count": total_count - n_defects,
                    }
                )
                for reason, minutes in events.items():
                    downtime_rows.append({**key, "reason": reason, "minutes": minutes})
                for dtype, count in zip(C.DEFECT_TYPES, by_type):
                    if count > 0:
                        defect_rows.append({**key, "defect_type": dtype, "count": int(count)})

    return {
        "production": pd.DataFrame(prod_rows),
        "downtime": pd.DataFrame(downtime_rows),
        "defects": pd.DataFrame(defect_rows),
    }


def _ar1(rng: np.random.Generator, n: int, phi: float, sigma: float) -> np.ndarray:
    """Autocorrelated noise: x[t] = phi * x[t-1] + e[t]."""
    return lfilter([1.0], [1.0, -phi], rng.normal(0, sigma, n))


def _envelope(n: int) -> np.ndarray:
    """Ramp up over the first 30% of a fault, hold, then ramp down over the last 10%."""
    up = max(1, int(n * 0.3))
    down = max(1, int(n * 0.1))
    env = np.ones(n)
    env[:up] = np.linspace(0.1, 1.0, up)
    env[-down:] = np.linspace(1.0, 0.2, down)
    return env


def generate_sensors(
    cfg: C.SimConfig, faults: pd.DataFrame, rng: np.random.Generator
) -> pd.DataFrame:
    """5-minute process sensor readings per line, with fault signatures injected.

    `is_fault` / `fault_id` are ground truth for evaluating the detector; a real
    plant would not have them. A small number of single-sample glitches are added
    that are *not* labelled as faults, to tempt naive detectors into false alarms.
    """
    idx = pd.date_range(
        cfg.start, periods=cfg.weeks * 7 * 24 * 60 // C.SAMPLE_MINUTES, freq=f"{C.SAMPLE_MINUTES}min"
    )
    n = len(idx)
    hours = idx.hour.to_numpy() + idx.minute.to_numpy() / 60
    frames = []

    for li, line in enumerate(C.LINES):
        temp = 65 + [0.0, 1.5, -1.0][li] + 3 * np.sin(2 * np.pi * (hours - 9) / 24) + _ar1(rng, n, 0.9, 0.25)
        vib = 2.0 + 0.1 * li + _ar1(rng, n, 0.7, 0.08)
        pres = 6.0 + _ar1(rng, n, 0.8, 0.03)
        cur = 12.0 + 0.05 * (temp - 65) + _ar1(rng, n, 0.6, 0.2)

        is_fault = np.zeros(n, dtype=bool)
        fault_id = np.full(n, np.nan)

        for f in faults[faults["line"] == line].itertuples():
            lo = idx.searchsorted(f.start)
            hi = idx.searchsorted(f.end)
            if hi <= lo:
                continue
            env = _envelope(hi - lo) * f.severity
            sl = slice(lo, hi)
            if f.fault_type == "overheating":
                temp[sl] += 12 * env
                cur[sl] += 1.5 * env
            elif f.fault_type == "bearing_wear":
                vib[sl] += 2.5 * env
                cur[sl] += 0.8 * env
                temp[sl] += 2 * env
            elif f.fault_type == "pressure_leak":
                pres[sl] -= 1.2 * env
            elif f.fault_type == "jam":
                cur[sl] += 5 * env
                vib[sl] += 1.5 * env
                pres[sl] += 0.4 * env
            is_fault[sl] = True
            fault_id[sl] = f.fault_id

        glitches = rng.choice(n, size=max(1, n // 1500), replace=False)
        for arr, scale in ((temp, 6.0), (vib, 1.2), (pres, 0.5), (cur, 3.0)):
            hit = rng.choice(glitches, size=len(glitches) // 4, replace=False)
            arr[hit] += rng.choice([-1, 1], size=len(hit)) * scale

        frames.append(
            pd.DataFrame(
                {
                    "timestamp": idx,
                    "line": line,
                    "temperature_c": temp.round(3),
                    "vibration_mm_s": vib.round(3),
                    "pressure_bar": pres.round(3),
                    "motor_current_a": cur.round(3),
                    "is_fault": is_fault,
                    "fault_id": fault_id,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def generate_all(cfg: C.SimConfig | None = None) -> dict[str, pd.DataFrame]:
    """Generate every table. Deterministic for a given `cfg.seed`."""
    cfg = cfg or C.SimConfig()
    rng = np.random.default_rng(cfg.seed)
    faults = generate_faults(cfg, rng)
    tables = generate_production(cfg, faults, rng)
    tables["faults"] = faults
    tables["sensors"] = generate_sensors(cfg, faults, rng)
    return tables


def save_dataset(tables: dict[str, pd.DataFrame], out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(out / f"{name}.csv", index=False)


def load_dataset(data_dir: str | Path) -> dict[str, pd.DataFrame]:
    d = Path(data_dir)
    return {
        name: pd.read_csv(d / f"{name}.csv", parse_dates=DATE_COLUMNS[name])
        for name in TABLES
    }


def dataset_exists(data_dir: str | Path) -> bool:
    return all((Path(data_dir) / f"{t}.csv").exists() for t in TABLES)
