# E1: planted events, M-42-f1f021f5 (Synthetic, calibrated)

Run at 2026-12-24T23:39:45+00:00, commit `8adf956`: `uv run python experiments/e1_events.py --tier M --seed 42 --db data/gold/analytic_M.duckdb`.

Target of KB §4.4: error of at most 1 to 2 % of |dV|. Met by 1 of 6 events (G1); relative to the planted effect 2 of 6 are within 2 %.

| Event | Metric | Factor | Months | dV planted | effect planted | effect found | error (/|dV|) | error (/|effect|) | sign |
|---|---|---|---|---|---|---|---|---|---|
| G1 | revenue | price | 2024-01 -> 2024-02 | -13,400,811 | 5,004,801 | 5,057,265 | 0.39% | 1.05% | ok |
| G2 | revenue | capacity | 2024-07 -> 2024-08 | 2,972,946 | 92,756,034 | 88,231,492 | 152.19% | 4.88% | ok |
| G3 | revenue | utilization | 2025-01 -> 2025-02 | -12,237,676 | -10,216,234 | -9,301,454 | 7.48% | 8.95% | ok |
| G4 | revenue | demand_mix | 2024-04 -> 2024-05 | 145,177,454 | 13,842,905 | 17,549,594 | 2.55% | 26.78% | ok |
| G6 | profit | price | 2024-10 -> 2024-11 | -867,778 | -2,751,670 | -2,582,621 | 19.48% | 6.14% | ok |
| G7 | profit | variable_rate | 2025-03 -> 2025-04 | 3,131,842 | -38,750,544 | -38,340,871 | 13.08% | 1.06% | ok |

Localisation: rank of the planted value inside the planted factor, no filter (one run, one seed; the ranking is not tuned to the events)

| Event | Factor | Dimension | Value | Rank found | Rank planted | Of | effect found |
|---|---|---|---|---|---|---|---|
| G1 | price | class | SUV | 1 | 1 | 5 | 5,541,720 |
| G1 | price | branch | BR01 | 3 | 4 | 25 | 993,972 |
| G1 | price | branch | BR02 | 6 | 5 | 25 | 591,428 |
| G1 | price | branch | BR03 | 2 | 1 | 25 | 1,011,211 |
| G1 | price | branch | BR04 | 1 | 2 | 25 | 1,055,432 |
| G1 | price | branch | BR05 | 7 | 7 | 25 | 444,229 |
| G1 | price | branch | BR06 | 4 | 3 | 25 | 925,583 |
| G1 | price | branch | BR07 | 5 | 6 | 25 | 619,994 |
| G2 | capacity | branch | BR01 | not located: one value for the whole selection | - | - | - |
| G3 | utilization | branch | BR07 | not located: one value for the whole selection | - | - | - |
| G4 | demand_mix | class | ECON | 2 | 2 | 5 | -11,400,148 |
| G4 | demand_mix | class | SUV | 1 | 1 | 5 | 41,223,644 |
| G6 | price | class | PREM | 1 | 1 | 5 | -2,220,252 |
| G6 | price | branch | BR07 | 1 | 2 | 25 | -1,367,232 |
| G6 | price | branch | BR08 | 2 | 1 | 25 | -1,327,303 |

DQ: recall 1.0000 (179391/179391), precision 1.0000 (179391/179391); R01: tp=35878 fn=0 fp=0, R02: tp=17939 fn=0 fp=0, R03: tp=44848 fn=0 fp=0, R04: tp=17939 fn=0 fp=0, R05: tp=17939 fn=0 fp=0, R06: tp=17939 fn=0 fp=0, R07: tp=26909 fn=0 fp=0
