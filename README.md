# Manufacturing OEE & Anomaly Intelligence Dashboard

[![CI](https://github.com/Rushi-Javiya/manufacturing-oee-anomaly-genai/actions/workflows/ci.yml/badge.svg)](https://github.com/Rushi-Javiya/manufacturing-oee-anomaly-genai/actions/workflows/ci.yml)

A manufacturing KPI dashboard that calculates **OEE (availability, performance, quality)** for a
three-line assembly plant, runs **anomaly detection on process-sensor data**, and uses an **LLM to
write the weekly KPI summary, with every number in the text checked against the data**. The same data is
also modelled as a **star schema with DAX measures in a Power BI report**.

![Overview tab](docs/img/overview.png)

## What it does

| Part | What you get |
|---|---|
| **OEE engine** | Availability x Performance x Quality, by line / week, plus a loss waterfall (where the planned hours went). |
| **Loss analysis** | Downtime and defect Pareto charts, weekly defect mix, reject-rate trend. |
| **Anomaly detection** | Robust z-score rule and Isolation Forest on 4 sensors (temperature, vibration, pressure, motor current), merged into alert events with the most-deviating sensor. |
| **GenAI weekly summary** | Claude writes 4-6 sentences from a fixed JSON of KPIs. A number check rejects any figure not in the data; one retry, then a deterministic template fallback. |
| **Dashboard** | Streamlit + Plotly: week and line filters, 4 tabs, downloadable Markdown report. |
| **Power BI report** | Star-schema model (dates, lines, shifts, downtime reasons, defect types), 37 DAX measures for availability, performance, quality, OEE and loss analysis, 3 report pages. See [`docs/powerbi.md`](docs/powerbi.md). |
| **CLI** | `python -m mfgkpi.pipeline` produces the dataset, alerts and a weekly report without the UI. |

| Anomalies (injected faults shaded grey) | Weekly AI summary |
|---|---|
| ![Anomalies](docs/img/anomalies.png) | ![Summary](docs/img/weekly_summary.png) |

## Quick start

```bash
git clone https://github.com/Rushi-Javiya/manufacturing-oee-anomaly-genai.git
cd manufacturing-oee-anomaly-genai
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt

streamlit run app/streamlit_app.py                   # generates the data on first run
python -m mfgkpi.pipeline --provider template        # CLI report, no API key needed
python -m pytest -q                                  # 209 tests
python -m mfgkpi.export_powerbi --configure          # then open powerbi/OEE_Dashboard.pbip in Power BI Desktop
```

To use the LLM writer, set a key; without one the app falls back to the template summary and says so.

```bash
export ANTHROPIC_API_KEY=...            # Windows PowerShell: $env:ANTHROPIC_API_KEY="..."
export MFGKPI_LLM_MODEL=claude-sonnet-4-5   # optional, this is the default
python -m mfgkpi.pipeline --provider anthropic
```

## The data (synthetic, on purpose)

The dataset is **generated**, not taken from a real plant: 3 lines, 3 shifts a day, 12 weeks
(756 shift records, 72,576 five-minute sensor readings, 37 equipment faults). Generating it means the
true faults are known, so the detector can be scored honestly. The generator is deterministic
(`seed=42`) and injects a few storylines so the weekly report has something to say:

- **Line-2, week of 2 Nov:** a cluster of equipment faults -> OEE drops to 63.7%.
- **Line-3, weeks of 19 and 26 Oct:** a scratch-defect spike -> quality drops, scratches become the top defect.

Faults drive three things consistently: sensor signatures (overheating, bearing wear, pressure
leak, jam), equipment-failure downtime in the production log, and the alerts the detector should raise.

## How OEE is calculated

```
Availability = run time / planned production time
Performance  = (ideal cycle time x total count) / run time
Quality      = good count / total count
OEE          = Availability x Performance x Quality
```

Ratios are computed from **summed** minutes and counts, never by averaging per-shift ratios (which
over-weights small shifts). The plant's 12-week OEE is **70.1%** (A 90.7% x P 79.8% x Q 96.9%).
The loss waterfall splits planned time exactly into availability loss, performance loss, quality
loss and fully productive time (tested to sum to the planned time).

## Anomaly detection

1. Remove each sensor's daily cycle (median per 30-minute slot) and slow drift (trailing 24 h median).
2. Scale the residual with a robust MAD-based z-score, plus a 30-minute smoothed version for slow ramps.
3. Score with a **robust z-score rule** (default) or **Isolation Forest** on the same features.
4. Merge consecutive flags into alert events; drop one-reading blips (sensor glitches).

Held-out benchmark (5 unseen seeds, 206 injected faults; full table in
[`docs/anomaly_benchmark.md`](docs/anomaly_benchmark.md)):

| Method | Faults caught | False alerts / week | Point F1 | Median delay |
|---|---|---|---|---|
| Robust z-score rule | 206 / 206 (100%) | 0.03 | 0.84 | 15 min |
| Isolation Forest | 198 / 206 (96%) | 1.03 | 0.81 | 14.5 min |

The simple rule wins here, and that is expected: the injected faults are sustained mean shifts,
which is what a per-sensor z-score is built for. Isolation Forest would be expected to pull ahead on
faults that only show up as an unusual *combination* of sensors, which this simulation does not
contain. A bug found while testing is worth noting: an earlier baseline (a trailing median alone)
did not remove the daily temperature cycle, which muted the temperature sensor; a test that checks
the right sensor is blamed for an overheating fault caught it.

## GenAI summary: how it stays grounded

```
KPIs + alerts  ->  weekly_facts()  ->  JSON (rounded, deltas pre-computed)
                                          |
                          LLM (strict prompt: only these facts, quote exactly, no arithmetic)
                                          |
                     number check: every number must appear in the JSON
                       |-- pass -> return it
                       |-- fail -> retry once with the offending numbers listed
                       '-- fail again / API error / no key -> deterministic template summary
```

- The model never sees the ground-truth fault table, only what the detector flagged.
- Percentages are pre-rounded and week-on-week changes are pre-computed in percentage points.
- Example output (template writer): [`docs/example_weekly_report.md`](docs/example_weekly_report.md).

What the check does **not** do: it verifies numbers, not meaning. A summary could still call a real
decrease an "increase". Treat it as a guard rail. The LLM path is covered by tests with a fake client
(success, hallucination + retry, persistent failure, API error); the screenshots and example report
here use the template writer.

## Power BI report

The same plant data is also modelled for Power BI as a **star schema** and reported on in three
pages (Overview, Loss analysis, Anomaly alerts). The project is stored as a Power BI Project
(`powerbi/OEE_Dashboard.pbip`): TMDL text for the model and PBIR JSON for the report, so it diffs
cleanly in git.

- **Model:** 5 dimensions (`dim_date`, `dim_line`, `dim_shift`, `dim_downtime_reason`, `dim_defect_type`),
  4 fact tables at their natural grain, 14 many-to-one relationships, no stored ratios.
- **DAX:** OEE is `[Availability] * [Performance] * [Quality]`, each a `DIVIDE` of summed quantities, so
  totals are right at any level. Also prior-week change, 4-week rolling OEE, a loss waterfall
  (availability + performance + quality loss + OEE = 100% of planned time) and Pareto cumulative shares.
- **Checked without Desktop:** the model is loaded with Microsoft's TMDL parser, every DAX reference is
  resolved against the model, the DAX logic is re-implemented in pandas and matched to `oee.py`, and all
  project files are validated against Microsoft's JSON schemas.
  Open it in Power BI Desktop and compare with the reference numbers in [`docs/powerbi.md`](docs/powerbi.md).

## Project layout

```
src/mfgkpi/
  config.py      plant constants and injected storylines
  data_gen.py    synthetic faults, production, downtime, defects, sensors
  oee.py         OEE, loss waterfall, Pareto
  anomaly.py     feature building, two detectors, alert events, evaluation
  weekly.py      weekly KPI facts (single source of truth for the summary)
  summary.py     LLM prompt, number check, retry, template fallback
  pipeline.py    CLI: data -> alerts -> weekly report
  export_powerbi.py   star-schema CSV export for Power BI
app/streamlit_app.py   dashboard
powerbi/         Power BI project: semantic model (TMDL), report (PBIR), exported CSVs
scripts/benchmark_anomaly.py   reproduces docs/anomaly_benchmark.md
scripts/validate_pbip.py       validates the Power BI project files against Microsoft's schemas
tests/           209 tests (OEE maths, data reconciliation, detector, grounding, app, Power BI model and parity)
```

## Limitations

- Synthetic data. Results demonstrate the pipeline, not performance on a real plant.
- Faults are simple and well separated; real equipment is messier.
- The time-of-day profile is computed over the full history (fine for batch reporting, not for streaming).
- The detectors were tuned on seeds 1-3; the table above uses other seeds, but all seeds come from the same generator.
- The Power BI report is stored as text and verified by static checks and Python parity tests, not by a DAX
  engine in CI. It has no committed screenshots yet; open it in Power BI Desktop (Windows) to see it.

## Ideas to extend

- Run the same pipeline on the public [SECOM semiconductor dataset](https://archive.ics.uci.edu/dataset/179/secom) (real sensor data, pass/fail labels).
- Publish the Power BI report to the Power BI service with scheduled refresh from a database instead of CSVs.
- Add a streaming mode with a causal time-of-day baseline.

## License

MIT
