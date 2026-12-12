"""Benchmark the anomaly detectors on held-out simulation seeds.

    python scripts/benchmark_anomaly.py

Defaults were tuned on seeds 1-3; this script reports seeds 10-14 so the numbers
are not tuned to the data they are measured on. Writes docs/anomaly_benchmark.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mfgkpi import anomaly, config as C, data_gen  # noqa: E402

SEEDS = [10, 11, 12, 13, 14]
OUT = ROOT / "docs" / "anomaly_benchmark.md"
LABELS = {
    "zscore": "Robust z-score rule",
    "iforest": "Isolation Forest",
}


def main() -> None:
    rows = []
    for seed in SEEDS:
        tables = data_gen.generate_all(C.SimConfig(seed=seed))
        for method in anomaly.METHODS:
            flagged, events = anomaly.run_detection(tables["sensors"], method)
            rows.append({"seed": seed, "method": method, **anomaly.evaluate(flagged, events, tables["faults"])})
    df = pd.DataFrame(rows)

    totals = df.groupby("method").agg(
        faults=("faults", "sum"),
        detected=("faults_detected", "sum"),
        false_alerts=("false_alert_events", "sum"),
        false_per_week=("false_alerts_per_week", "mean"),
        point_precision=("point_precision", "mean"),
        point_recall=("point_recall", "mean"),
        point_f1=("point_f1", "mean"),
        delay=("median_detection_delay_min", "mean"),
    )

    lines = [
        "# Anomaly detection benchmark",
        "",
        f"Seeds {SEEDS[0]}-{SEEDS[-1]} (12 simulated weeks, 3 lines each; defaults tuned on seeds 1-3).",
        "Ground truth is the injected fault table; a fault counts as detected if any alert overlaps it.",
        "",
        "| Method | Faults caught | Event recall | False alerts (total) | False alerts / week | Point precision | Point recall | Point F1 | Median delay (min) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for method, r in totals.iterrows():
        lines.append(
            f"| {LABELS[method]} | {int(r.detected)}/{int(r.faults)} | {r.detected / r.faults:.1%} | "
            f"{int(r.false_alerts)} | {r.false_per_week:.2f} | {r.point_precision:.3f} | "
            f"{r.point_recall:.3f} | {r.point_f1:.3f} | {r.delay:.1f} |"
        )
    lines += [
        "",
        "Settings: " + "; ".join(f"`{m}` {anomaly.METHOD_DEFAULTS[m]}" for m in anomaly.METHODS) + ".",
        "",
        "## Reading the results",
        "",
        "- The injected faults are sustained mean shifts on one or two sensors, which is the case a",
        "  per-sensor robust z-score is built for, so the simple rule is hard to beat here.",
        "- Isolation Forest needs a contamination quota, so it always flags some normal readings;",
        "  its advantage would show on faults that are only visible as an unusual *combination*",
        "  of sensors, which this simulation does not contain.",
        "- The data is synthetic. These numbers show the pipeline works end to end, not how it",
        "  would perform on a real plant.",
        "",
        "## Per-seed results",
        "",
        "```",
        df.to_string(index=False),
        "```",
        "",
    ]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"\nwritten to {OUT}")


if __name__ == "__main__":
    main()
