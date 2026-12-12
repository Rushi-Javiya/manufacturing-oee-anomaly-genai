"""Synthetic production data for a 3-line assembly plant.

Faults are generated first and drive both the equipment-failure downtime in the
production log and (see `generate_sensors`) the sensor signatures, so the three
views of the plant tell a consistent story.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C

WEEK_MIN = 7 * 24 * 60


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
