"""Weekly KPI facts: the single, rounded source of truth handed to the summariser.

Everything the LLM may quote lives in the dict returned by `weekly_facts`.
Percentages are expressed in percent with one decimal and changes in percentage
points, already computed, so the model never has to do arithmetic.

Only *detected* alerts are included. The ground-truth fault table is never used
here, so the summary cannot mention anything the dashboard itself would not show.
"""

from __future__ import annotations

import pandas as pd

from . import oee

TOP_N = 3
MAX_ALERTS_LISTED = 5


def _pct(x: float) -> float | None:
    return None if pd.isna(x) else round(float(x) * 100, 1)


def _kpis(row: pd.Series) -> dict:
    return {
        "oee_pct": _pct(row["oee"]),
        "availability_pct": _pct(row["availability"]),
        "performance_pct": _pct(row["performance"]),
        "quality_pct": _pct(row["quality"]),
    }


def _delta(cur: pd.Series, prev: pd.Series | None, key: str) -> float | None:
    if prev is None or pd.isna(cur[key]) or pd.isna(prev[key]):
        return None
    return round(float(cur[key] - prev[key]) * 100, 1) + 0.0  # + 0.0 turns -0.0 into 0.0


def available_weeks(production: pd.DataFrame) -> list[pd.Timestamp]:
    """Week starts (Mondays) that have a full 7 days of data, oldest first."""
    df = oee.add_week_start(production)
    days = df.groupby("week_start")["date"].nunique()
    return [w for w, n in days.items() if n == 7]


def _top(df: pd.DataFrame, cat: str, val: str, week_mask: pd.Series, unit: str) -> list[dict]:
    p = oee.pareto(df[week_mask], cat, val).head(TOP_N)
    return [
        {cat: r[cat], unit: int(r[val]), "share_pct": round(float(r["share"]) * 100, 1)}
        for _, r in p.iterrows()
    ]


def weekly_facts(
    production: pd.DataFrame,
    downtime: pd.DataFrame,
    defects: pd.DataFrame,
    events: pd.DataFrame,
    week_start: pd.Timestamp | str,
) -> dict:
    week_start = pd.Timestamp(week_start).normalize()
    week_end = week_start + pd.Timedelta(days=7)
    prev_start = week_start - pd.Timedelta(days=7)

    prod = oee.add_week_start(production)
    dt = oee.add_week_start(downtime)
    de = oee.add_week_start(defects)

    plant = oee.compute_oee(prod, ["week_start"]).set_index("week_start")
    lines = oee.compute_oee(prod, ["week_start", "line"])
    if week_start not in plant.index:
        raise ValueError(f"No production data for week starting {week_start.date()}")

    cur = plant.loc[week_start]
    prev = plant.loc[prev_start] if prev_start in plant.index else None
    facts: dict = {
        "week_start": str(week_start.date()),
        "week_end": str((week_end - pd.Timedelta(days=1)).date()),
        "has_prior_week": prev is not None,
        "plant": {
            **_kpis(cur),
            "units_produced": int(cur["total_count"]),
            "good_units": int(cur["good_count"]),
            "defective_units": int(cur["total_count"] - cur["good_count"]),
            "downtime_hours": round(float(cur["downtime_min"]) / 60, 1),
        },
    }
    if prev is not None:
        facts["plant_change_vs_prior_week_pts"] = {
            "oee": _delta(cur, prev, "oee"),
            "availability": _delta(cur, prev, "availability"),
            "performance": _delta(cur, prev, "performance"),
            "quality": _delta(cur, prev, "quality"),
        }

    line_rows = []
    this_week = lines[lines["week_start"] == week_start].set_index("line")
    last_week = lines[lines["week_start"] == prev_start].set_index("line")
    for line, row in this_week.iterrows():
        prev_row = last_week.loc[line] if line in last_week.index else None
        entry = {"line": line, **_kpis(row), "units_produced": int(row["total_count"])}
        if prev_row is not None:
            entry["oee_change_vs_prior_week_pts"] = _delta(row, prev_row, "oee")
        line_rows.append(entry)
    facts["lines"] = line_rows
    ranked = sorted(line_rows, key=lambda r: r["oee_pct"])
    facts["lowest_oee_line"] = ranked[0]["line"]
    facts["highest_oee_line"] = ranked[-1]["line"]

    facts["top_downtime_reasons"] = _top(
        dt, "reason", "minutes", dt["week_start"] == week_start, "minutes"
    )
    facts["top_defect_types"] = _top(
        de, "defect_type", "count", de["week_start"] == week_start, "count"
    )

    in_week = events[(events["start"] >= week_start) & (events["start"] < week_end)]
    listed = in_week.sort_values("peak_score", ascending=False).head(MAX_ALERTS_LISTED)
    facts["anomaly_alerts"] = {
        "total": int(len(in_week)),
        "by_line": {k: int(v) for k, v in in_week.groupby("line").size().items()},
        "strongest": [
            {
                "line": r.line,
                "start": r.start.strftime("%Y-%m-%d %H:%M"),
                "duration_min": int(r.duration_min),
                "sensor": r.top_sensor,
            }
            for r in listed.itertuples()
        ],
    }
    return facts
