# Anomaly detection benchmark

Seeds 10-14 (12 simulated weeks, 3 lines each; defaults tuned on seeds 1-3).
Ground truth is the injected fault table; a fault counts as detected if any alert overlaps it.

| Method | Faults caught | Event recall | False alerts (total) | False alerts / week | Point precision | Point recall | Point F1 | Median delay (min) |
|---|---|---|---|---|---|---|---|---|
| Isolation Forest | 198/206 | 96.1% | 61 | 1.03 | 0.821 | 0.809 | 0.814 | 14.5 |
| Robust z-score rule | 206/206 | 100.0% | 2 | 0.03 | 0.839 | 0.846 | 0.842 | 15.0 |

Settings: `iforest` {'contamination': 0.012, 'min_samples': 3}; `zscore` {'z_threshold': 4.0, 'min_samples': 2}.

## Reading the results

- The injected faults are sustained mean shifts on one or two sensors, which is the case a
  per-sensor robust z-score is built for, so the simple rule is hard to beat here.
- Isolation Forest needs a contamination quota, so it always flags some normal readings;
  its advantage would show on faults that are only visible as an unusual *combination*
  of sensors, which this simulation does not contain.
- The data is synthetic. These numbers show the pipeline works end to end, not how it
  would perform on a real plant.

## Per-seed results

```
 seed  method  point_precision  point_recall  point_f1  faults  faults_detected  event_recall  alert_events  false_alert_events  false_alerts_per_week  median_detection_delay_min
   10 iforest            0.868         0.849     0.858      39               38         0.974            43                   5                   0.42                        12.5
   10  zscore            0.845         0.850     0.848      39               39         1.000            40                   1                   0.08                        15.0
   11 iforest            0.722         0.805     0.761      35               35         1.000            59                  24                   2.02                        15.0
   11  zscore            0.847         0.843     0.845      35               35         1.000            36                   1                   0.08                        15.0
   12 iforest            0.803         0.802     0.803      40               39         0.975            54                  14                   1.18                        15.0
   12  zscore            0.845         0.848     0.846      40               40         1.000            40                   0                   0.00                        15.0
   13 iforest            0.930         0.811     0.867      47               46         0.979            50                   3                   0.25                        15.0
   13  zscore            0.838         0.846     0.842      47               47         1.000            47                   0                   0.00                        15.0
   14 iforest            0.780         0.777     0.779      45               40         0.889            55                  15                   1.27                        15.0
   14  zscore            0.819         0.842     0.831      45               45         1.000            45                   0                   0.00                        15.0
```
