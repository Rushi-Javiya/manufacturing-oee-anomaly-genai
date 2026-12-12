"""OEE = Availability x Performance x Quality.

    Availability = run time / planned production time
    Performance  = (ideal cycle time x total count) / run time
    Quality      = good count / total count

Ratios are always computed from *summed* quantities, never by averaging per-shift
ratios, which would over-weight short or low-volume shifts.
"""

from __future__ import annotations

import pandas as pd

KPI_COLUMNS = ["availability", "performance", "quality", "oee"]


def add_week_start(df: pd.DataFrame, col: str = "date") -> pd.DataFrame:
    """Add `week_start` (the Monday of the ISO week) derived from a date column."""
    out = df.copy()
    out["week_start"] = (out[col] - pd.to_timedelta(out[col].dt.weekday, unit="D")).dt.normalize()
    return out


def _safe_div(num: pd.Series, den: pd.Series) -> pd.Series:
    return (num / den.where(den != 0)).astype(float)


def _aggregate(production: pd.DataFrame, by: list[str] | None) -> pd.DataFrame:
    df = production.copy()
    df["ideal_min"] = df["total_count"] * df["ideal_cycle_s"] / 60.0
    sums = ["planned_min", "downtime_min", "run_min", "ideal_min", "total_count", "good_count"]
    if by:
        return df.groupby(by, as_index=False)[sums].sum()
    return df[sums].sum().to_frame().T


def compute_oee(production: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """OEE and its three factors, grouped by `by` (or one plant-wide row if None)."""
    agg = _aggregate(production, by)
    agg["availability"] = _safe_div(agg["run_min"], agg["planned_min"])
    agg["performance"] = _safe_div(agg["ideal_min"], agg["run_min"])
    agg["quality"] = _safe_div(agg["good_count"], agg["total_count"])
    agg["oee"] = agg["availability"] * agg["performance"] * agg["quality"]
    return agg


def loss_breakdown(production: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """Where planned time went, in minutes (the classic OEE loss waterfall).

    planned = availability loss + performance loss + quality loss + fully productive
    """
    agg = _aggregate(production, by)
    ideal_good = agg["ideal_min"] * _safe_div(agg["good_count"], agg["total_count"])
    agg["availability_loss_min"] = agg["downtime_min"]
    agg["performance_loss_min"] = agg["run_min"] - agg["ideal_min"]
    agg["quality_loss_min"] = agg["ideal_min"] - ideal_good
    agg["fully_productive_min"] = ideal_good
    return agg


def pareto(df: pd.DataFrame, category: str, value: str) -> pd.DataFrame:
    """Sorted totals per category with cumulative share, for Pareto charts."""
    out = df.groupby(category, as_index=False)[value].sum().sort_values(value, ascending=False)
    out["share"] = out[value] / out[value].sum()
    out["cumulative_share"] = out["share"].cumsum()
    return out.reset_index(drop=True)
