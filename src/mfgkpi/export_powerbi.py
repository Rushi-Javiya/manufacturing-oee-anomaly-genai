"""Export the plant data as a star schema for the Power BI report.

    python -m mfgkpi.export_powerbi            # writes powerbi/data/*.csv
    python -m mfgkpi.export_powerbi --configure  # points the .pbip at those CSVs

Dimensions (one row per member, integer surrogate keys except the date table):
    dim_date, dim_line, dim_shift, dim_downtime_reason, dim_defect_type
Facts (additive measures only; keys point at the dimensions):
    fact_production   grain: date x shift x line
    fact_downtime     grain: date x shift x line x downtime reason
    fact_defects      grain: date x shift x line x defect type
    fact_alerts       grain: one detected anomaly alert

Ratios such as OEE are deliberately *not* stored: the report computes them with DAX
from summed minutes and counts, so they are correct at any level of aggregation.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd

from . import anomaly, config as C, pipeline

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "powerbi" / "data"

SHIFT_NAMES = {"A": "Morning", "B": "Afternoon", "C": "Night"}
SENSOR_LABELS = {
    "temperature_c": "Temperature",
    "vibration_mm_s": "Vibration",
    "pressure_bar": "Pressure",
    "motor_current_a": "Motor current",
}
# Illustrative grouping used for slicing the loss analysis.
DOWNTIME_GROUPS = {
    "changeover": ("Changeover", "Planning"),
    "minor_stops": ("Minor stops", "Equipment"),
    "material_shortage": ("Material shortage", "Supply"),
    "equipment_failure": ("Equipment failure", "Equipment"),
}
DEFECT_GROUPS = {
    "solder_bridge": ("Solder bridge", "Assembly"),
    "scratch": ("Scratch", "Surface"),
    "misalignment": ("Misalignment", "Assembly"),
    "contamination": ("Contamination", "Surface"),
    "dimension_out_of_spec": ("Dimension out of spec", "Dimensional"),
}


def _titled(s: str) -> str:
    return s.replace("_", " ").capitalize()


def build_dim_date(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    d = pd.DataFrame({"date": pd.date_range(start, end, freq="D")})
    iso = d["date"].dt.isocalendar()
    week_start = (d["date"] - pd.to_timedelta(d["date"].dt.weekday, unit="D")).dt.normalize()
    d["year"] = d["date"].dt.year
    d["quarter"] = "Q" + d["date"].dt.quarter.astype(str)
    d["month_number"] = d["date"].dt.month
    d["month_name"] = d["date"].dt.strftime("%B")
    d["year_month"] = d["date"].dt.strftime("%Y-%m")
    d["week_start"] = week_start
    d["week_number"] = iso["week"].astype(int)
    d["week_label"] = (
        iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
        + " (" + week_start.dt.strftime("%d %b") + ")"
    )
    d["day_of_week"] = d["date"].dt.weekday + 1
    d["day_name"] = d["date"].dt.strftime("%A")
    d["day_type"] = d["day_of_week"].map(lambda n: "Weekend" if n >= 6 else "Weekday")
    return d


def build_dim_line() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "line_key": range(1, len(C.LINES) + 1),
            "line_name": C.LINES,
            "ideal_cycle_s": [C.IDEAL_CYCLE_S[line] for line in C.LINES],
        }
    )


def build_dim_shift() -> pd.DataFrame:
    rows = []
    for key, code in enumerate(C.SHIFTS, start=1):
        start = C.SHIFT_START_HOUR[code]
        end = (start + C.SHIFT_MINUTES // 60) % 24
        rows.append(
            {
                "shift_key": key,
                "shift_code": code,
                "shift_name": f"{code} - {SHIFT_NAMES[code]} ({start:02d}:00-{end:02d}:00)",
                "start_hour": start,
            }
        )
    return pd.DataFrame(rows)


def _dim_from(codes: list[str], labels: dict[str, tuple[str, str]], key: str, code: str, group: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            key: range(1, len(codes) + 1),
            code: codes,
            f"{code}_label": [labels[c][0] for c in codes],
            group: [labels[c][1] for c in codes],
        }
    )


def build_star_schema(tables: dict[str, pd.DataFrame], events: pd.DataFrame) -> dict[str, pd.DataFrame]:
    prod, dt, de = tables["production"], tables["downtime"], tables["defects"]

    dim_line = build_dim_line()
    dim_shift = build_dim_shift()
    dim_reason = _dim_from(C.DOWNTIME_REASONS, DOWNTIME_GROUPS, "reason_key", "reason", "loss_group")
    dim_defect = _dim_from(C.DEFECT_TYPES, DEFECT_GROUPS, "defect_type_key", "defect_type", "defect_group")
    dim_date = build_dim_date(prod["date"].min(), prod["date"].max())

    line_key = dict(zip(dim_line["line_name"], dim_line["line_key"]))
    shift_key = dict(zip(dim_shift["shift_code"], dim_shift["shift_key"]))
    reason_key = dict(zip(dim_reason["reason"], dim_reason["reason_key"]))
    defect_key = dict(zip(dim_defect["defect_type"], dim_defect["defect_type_key"]))

    def keys(df: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame({"date": df["date"]})
        out["shift_key"] = df["shift"].map(shift_key)
        out["line_key"] = df["line"].map(line_key)
        return out

    fact_production = keys(prod).assign(
        planned_min=prod["planned_min"],
        downtime_min=prod["downtime_min"],
        run_min=prod["run_min"],
        total_count=prod["total_count"],
        good_count=prod["good_count"],
    )
    fact_downtime = keys(dt).assign(
        reason_key=dt["reason"].map(reason_key), downtime_min=dt["minutes"]
    )
    fact_defects = keys(de).assign(
        defect_type_key=de["defect_type"].map(defect_key), defect_count=de["count"]
    )

    ev = events.sort_values("start").reset_index(drop=True)
    shift_of_hour = {
        h: next(
            shift_key[s]
            for s in C.SHIFTS
            if (h - C.SHIFT_START_HOUR[s]) % 24 < C.SHIFT_MINUTES // 60
        )
        for h in range(24)
    }
    fact_alerts = pd.DataFrame(
        {
            "alert_id": range(1, len(ev) + 1),
            "alert_date": ev["start"].dt.normalize(),
            "line_key": ev["line"].map(line_key),
            "shift_key": ev["start"].dt.hour.map(shift_of_hour),
            "start_time": ev["start"],
            "end_time": ev["end"],
            "duration_min": ev["duration_min"],
            "flagged_readings": ev["n_flagged"],
            "peak_score": ev["peak_score"].round(3),
            "top_sensor": ev["top_sensor"].map(SENSOR_LABELS),
        }
    )

    return {
        "dim_date": dim_date,
        "dim_line": dim_line,
        "dim_shift": dim_shift,
        "dim_downtime_reason": dim_reason,
        "dim_defect_type": dim_defect,
        "fact_production": fact_production,
        "fact_downtime": fact_downtime,
        "fact_defects": fact_defects,
        "fact_alerts": fact_alerts,
    }


def write_csvs(star: dict[str, pd.DataFrame], out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, df in star.items():
        df = df.copy()
        for col in df.columns:
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                midnight = (df[col] == df[col].dt.normalize()).all()
                df[col] = df[col].dt.strftime("%Y-%m-%d" if midnight else "%Y-%m-%d %H:%M:%S")
        path = out / f"{name}.csv"
        df.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")
        paths.append(path)
    return paths


EXPRESSIONS_FILE = ROOT / "powerbi" / "OEE_Dashboard.SemanticModel" / "definition" / "expressions.tmdl"
_DATA_FOLDER = re.compile(r'^(expression DataFolder = )"[^"]*"', re.M)


def configure_model(
    data_dir: str | Path = DEFAULT_OUT_DIR, expressions_file: str | Path = EXPRESSIONS_FILE
) -> str:
    """Point the model's DataFolder parameter at the CSVs in this checkout.

    Power Query needs an absolute path, so the committed model carries a placeholder.
    Returns the path that was written (always with a trailing separator).
    """
    folder = str(Path(data_dir).resolve())
    folder += "\\" if "\\" in folder else "/"
    path = Path(expressions_file)
    text = path.read_text(encoding="utf-8")
    if not _DATA_FOLDER.search(text):
        raise ValueError(f"no DataFolder expression found in {path}")
    path.write_text(_DATA_FOLDER.sub(lambda m: f'{m.group(1)}"{folder}"', text, count=1), encoding="utf-8", newline="\n")
    return folder


def export(
    data_dir: str | Path = pipeline.DEFAULT_DATA_DIR,
    out_dir: str | Path = DEFAULT_OUT_DIR,
    method: str = anomaly.DEFAULT_METHOD,
) -> dict[str, pd.DataFrame]:
    tables = pipeline.load_or_generate(data_dir)
    _, events = anomaly.run_detection(tables["sensors"], method)
    star = build_star_schema(tables, events)
    write_csvs(star, out_dir)
    return star


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=str(pipeline.DEFAULT_DATA_DIR))
    ap.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--method", choices=anomaly.METHODS, default=anomaly.DEFAULT_METHOD)
    ap.add_argument(
        "--configure",
        action="store_true",
        help="only point the Power BI model's DataFolder parameter at --out, then exit",
    )
    a = ap.parse_args()
    if a.configure:
        print(f"DataFolder set to {configure_model(a.out)}")
        return
    star = export(a.data_dir, a.out, a.method)
    for name, df in star.items():
        print(f"{name:22s} {len(df):6d} rows  {len(df.columns)} cols")
    print(f"written to {a.out}")


if __name__ == "__main__":
    main()
