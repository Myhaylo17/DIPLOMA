# E1: planted events, S-42-92bad0d5 (Synthetic, calibrated)

Run at 2026-12-26T13:37:14+00:00, commit `9dff301`: `uv run python experiments/e1_events.py --tier S --seed 42`.

Target of KB §4.4: error of at most 1 to 2 % of |dV|. Met by 2 of 6 events (G1, G4); relative to the planted effect 1 of 6 are within 2 %.

| Event | Metric | Factor | Months | dV planted | effect planted | effect found | error (/|dV|) | error (/|effect|) | sign |
|---|---|---|---|---|---|---|---|---|---|
| G1 | revenue | price | 2024-01 -> 2024-02 | -536,113 | 215,428 | 221,865 | 1.20% | 2.99% | ok |
| G2 | revenue | capacity | 2024-07 -> 2024-08 | 1,036,454 | 5,153,638 | 4,754,900 | 38.47% | 7.74% | ok |
| G3 | revenue | utilization | 2025-01 -> 2025-02 | -1,252,176 | -1,017,123 | -1,157,791 | 11.23% | 13.83% | ok |
| G4 | revenue | demand_mix | 2024-04 -> 2024-05 | 4,561,704 | 361,996 | 440,950 | 1.73% | 21.81% | ok |
| G6 | profit | price | 2024-10 -> 2024-11 | -141,097 | -276,022 | -296,922 | 14.81% | 7.57% | ok |
| G7 | profit | variable_rate | 2025-03 -> 2025-04 | -94,477 | -1,526,219 | -1,553,403 | 28.77% | 1.78% | ok |

Localisation: rank of the planted value inside the planted factor, no filter (one run, one seed; the ranking is not tuned to the events)

| Event | Factor | Dimension | Value | Rank found | Rank planted | Of | effect found |
|---|---|---|---|---|---|---|---|
| G1 | price | class | SUV | 1 | 1 | 5 | 273,592 |
| G1 | price | branch | BR01 | 1 | 1 | 9 | 115,068 |
| G1 | price | branch | BR02 | 3 | 3 | 9 | 66,416 |
| G1 | price | branch | BR03 | 2 | 2 | 9 | 91,644 |
| G2 | capacity | branch | BR01 | not located: one value for the whole selection | - | - | - |
| G3 | utilization | branch | BR03 | not located: one value for the whole selection | - | - | - |
| G4 | demand_mix | class | ECON | 5 | 2 | 5 | -158,681 |
| G4 | demand_mix | class | SUV | 1 | 1 | 5 | 1,362,945 |
| G6 | price | class | PREM | 1 | 1 | 5 | -280,698 |
| G6 | price | branch | BR03 | 2 | 2 | 9 | -117,300 |
| G6 | price | branch | BR04 | 1 | 1 | 9 | -186,692 |

DQ: recall 1.0000 (7278/7278), precision 1.0000 (7278/7278); R01: tp=1455 fn=0 fp=0, R02: tp=728 fn=0 fp=0, R03: tp=1819 fn=0 fp=0, R04: tp=728 fn=0 fp=0, R05: tp=728 fn=0 fp=0, R06: tp=728 fn=0 fp=0, R07: tp=1092 fn=0 fp=0
