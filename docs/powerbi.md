# Power BI report

A three-page Power BI report on the same simulated plant data as the Streamlit dashboard, built on a
**star-schema semantic model** with **DAX measures** for availability, performance, quality, OEE and
loss analysis. It is stored as a Power BI Project (`.pbip`): the model is TMDL text and the report is
PBIR JSON, so every change is a readable diff in git.

```
powerbi/
  OEE_Dashboard.pbip                  open this in Power BI Desktop
  OEE_Dashboard.SemanticModel/        data model: tables, relationships, DAX measures (TMDL)
  OEE_Dashboard.Report/               report: 3 pages, 38 visuals (PBIR)
  data/*.csv                          star-schema tables exported by mfgkpi.export_powerbi
```

## Open it

Requires [Power BI Desktop](https://powerbi.microsoft.com/desktop/) (free, Windows).

```bash
python -m mfgkpi.export_powerbi --configure     # writes this checkout's path into the model
```

Then open `powerbi/OEE_Dashboard.pbip` and click **Refresh** on the Home ribbon.

Why the extra step: Power Query needs an absolute folder path for local CSVs, so the committed model
holds a placeholder in its `DataFolder` parameter. `--configure` replaces it with the path to
`powerbi/data` in your checkout. (You can also set it in Desktop: *Transform data -> Edit parameters*.)
Do not commit the rewritten path.

If Desktop says the project format is unsupported, update Desktop, or enable the project/TMDL/PBIR
options under *File -> Options -> Preview features*.

To regenerate the CSVs (for example after changing the simulation): `python -m mfgkpi.export_powerbi`.

## Data model

```mermaid
erDiagram
    dim_date ||--o{ fact_production : "date"
    dim_date ||--o{ fact_downtime : "date"
    dim_date ||--o{ fact_defects : "date"
    dim_date ||--o{ fact_alerts : "alert_date"
    dim_line ||--o{ fact_production : line_key
    dim_line ||--o{ fact_downtime : line_key
    dim_line ||--o{ fact_defects : line_key
    dim_line ||--o{ fact_alerts : line_key
    dim_shift ||--o{ fact_production : shift_key
    dim_shift ||--o{ fact_downtime : shift_key
    dim_shift ||--o{ fact_defects : shift_key
    dim_shift ||--o{ fact_alerts : shift_key
    dim_downtime_reason ||--o{ fact_downtime : reason_key
    dim_defect_type ||--o{ fact_defects : defect_type_key
```

All 14 relationships are many-to-one, single direction, from dimension to fact.

| Table | Grain | Notes |
|---|---|---|
| `dim_date` | one row per day (84) | Marked as the date table. Week (Mon-Sun), month, day name; text columns sort by a hidden numeric column. |
| `dim_line` | one row per line (3) | Holds `Ideal Cycle (s)`; the only place it is stored. |
| `dim_shift` | one row per shift (3) | A morning, B afternoon, C night. |
| `dim_downtime_reason` | 4 | Changeover, minor stops, material shortage, equipment failure, with an illustrative loss group. |
| `dim_defect_type` | 5 | With an illustrative defect group. |
| `fact_production` | date x shift x line (756) | Planned, downtime and run minutes; total and good units. |
| `fact_downtime` | date x shift x line x reason (1,247) | Minutes. Reconciles exactly with `fact_production` downtime. |
| `fact_defects` | date x shift x line x defect type (3,657) | Defective units. |
| `fact_alerts` | one detected anomaly alert (39) | Start/end, duration, most-deviating sensor, peak score. |
| `_Measures` | n/a | Calculated table that only holds the measures. |
| `loss_stage` | 4 rows | Disconnected table that drives the loss waterfall. |

Foreign-key columns are hidden; report authors work with the dimension attributes and the measures.
No ratio is stored in any table: OEE and its factors are computed in DAX from summed quantities.

## DAX measures (37)

| Folder | Measures |
|---|---|
| 1 Base quantities | Planned Time (min), Downtime (min), Run Time (min), Ideal Run Time (min), Total Units, Good Units, Defective Units |
| 2 OEE | **Availability**, **Performance**, **Quality**, **OEE**, OEE Target, OEE Gap to Target (pts), Reject Rate |
| 3 Time intelligence | OEE Prior Week, OEE / Availability / Performance / Quality vs Prior Week (pts), OEE 4-Week Rolling |
| 4 Loss analysis | Availability / Performance / Quality Loss (min and % of planned time), Fully Productive Time (min), Downtime (h), Loss Waterfall (h), Downtime by Reason, Downtime Cumulative %, Equipment Failure Downtime, Defects by Type, Defect Cumulative % |
| 5 Alerts | Alert Count, Alert Minutes, Avg Alert Duration (min) |

```dax
Availability = DIVIDE([Run Time (min)], [Planned Time (min)])
Performance  = DIVIDE([Ideal Run Time (min)], [Run Time (min)])
Quality      = DIVIDE([Good Units], [Total Units])
OEE          = [Availability] * [Performance] * [Quality]

Ideal Run Time (min) =
SUMX(fact_production, fact_production[total_count] * RELATED(dim_line[Ideal Cycle (s)]) / 60)

OEE Prior Week = CALCULATE([OEE], DATEADD(dim_date[Date], -7, DAY))
OEE 4-Week Rolling =
CALCULATE([OEE], DATESINPERIOD(dim_date[Date], MAX(dim_date[Date]), -28, DAY))
```

Design points worth knowing:

- **Ratios from sums.** Each factor divides summed minutes or units, so a total, a line, a shift and a
  week are all correct. Averaging per-shift percentages would not be.
- **Losses add up.** Availability loss % + performance loss % + quality loss % + OEE = 100% of planned time.
  The waterfall shows this in hours; its closing "Total" bar is the fully productive time.
- **Prior-week measures** return blank unless exactly one week is in context, so the cards show a change
  when a week is selected and stay blank otherwise.
- **OEE Target = 85%** is an assumption (the commonly cited world-class benchmark), not a plant fact. Edit it.
- **Pareto cumulative %** uses `ALLSELECTED` so it respects the slicers.

## Report pages

| Page | Contents |
|---|---|
| **Overview** | OEE, availability, performance, quality and change vs prior week; OEE by week and line; factors by line; OEE by line x shift matrix; weekly OEE vs 4-week rolling and target. |
| **Loss analysis** | Loss shares of planned time; planned-to-productive waterfall; downtime Pareto; defect Pareto; downtime by reason x line. |
| **Anomaly alerts** | Alert count, minutes and average duration; alerts per week by line; alerts vs equipment-failure downtime; alerts by sensor; alert log. |

Week, Line and Shift slicers are synced across all pages.

## Numbers to check after opening it

With no slicer selected, Desktop should show these (they come from the independent Python code):

| Where | Expected |
|---|---|
| Overview cards | OEE 70.1%, availability 90.7%, performance 79.8%, quality 96.9% |
| OEE by line | Line-1 72.6%, Line-2 70.1%, Line-3 67.4% |
| OEE by shift | A 69.9%, B 70.4%, C 70.0% |
| Loss analysis cards | availability loss 9.3%, performance loss 18.4%, quality loss 2.2% of planned time; downtime 528.3 h |
| Downtime Pareto | minor stops 50.5%, changeover 33.4%, equipment failure 9.9%, material shortage 6.2% |
| Defect Pareto (units) | scratch 3,830, misalignment 3,622, solder bridge 3,239, contamination 2,676, dimension out of spec 2,257 |
| Anomaly alerts cards | 39 alerts, 4,060 alert minutes, 104.1 min average |
| Week `2026-W45 (02 Nov)` selected | OEE 68.3% (-1.1 pts), Line-2 63.7%, 9 alerts, equipment-failure downtime 584 min |

If any of these differ, the first suspect is the `DataFolder` parameter pointing at stale CSVs.

## How it was checked

| Check | Command | What it proves |
|---|---|---|
| Star-schema data | `pytest tests/test_export_powerbi.py` | unique keys, every foreign key resolves, fact grain is unique, totals reconcile with the source tables |
| TMDL parses | loaded with Microsoft's `TmdlSerializer` (Tabular Object Model) during development | tables, relationships, partitions and measures form a valid model |
| Static model checks | `pytest tests/test_powerbi_model.py` | every `table[column]` and `[measure]` in the DAX exists, functions are known, brackets balance, each column maps to a real CSV header |
| DAX parity | `pytest tests/test_powerbi_parity.py` | the DAX logic, re-implemented in pandas from the exported CSVs, gives the same numbers as `oee.py` and the weekly summary (overall, by line, week, shift; prior-week change; 28-day rolling; Pareto; loss waterfall) |
| Report fields | `pytest tests/test_powerbi_report.py` | every field in every visual exists in the model, layouts fit the canvas without overlap, slicers sync |
| Schemas | `python scripts/validate_pbip.py` | all 49 project JSON files validate against Microsoft's published schemas |

What this does **not** cover: the DAX has not been evaluated by a DAX engine in an automated test, and
the report has not been rendered in the test suite. Open it in Power BI Desktop and compare against the
table above; that is the final check. If Desktop reports an error, the message names the file to fix.

## Screenshots

None are committed yet. After opening the report, export or screenshot each page into `docs/img/`
(for example `powerbi_overview.png`) and link them from the README.
