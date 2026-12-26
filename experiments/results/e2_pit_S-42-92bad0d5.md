# E2: PIT against naive, S-42-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-26T13:37:34+00:00, commit `9dff301`: `uv run python experiments/e2_pit_audit.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb`.

Naive: every past record valued at the version that is current today. Difference = naive minus PIT, UAH.

| Audit | Period | Value | PIT | Naive | Difference | Relative |
|---|---|---|---|---|---|---|
| tariffs | 2023-01-01 to 2026-01-01 (excl.) | revenue at tariff | 1,416,281,510.71 | 1,512,587,601.95 | +96,306,091.24 | +6.80% |
| tariffs | 2025-01-01 to 2026-01-01 (excl.) | revenue at tariff | 489,297,585.31 | 501,263,006.78 | +11,965,421.47 | +2.45% |
| costs | 2023-01-01 to 2026-01-01 (excl.) | profit | 180,792,994.00 | 92,690,662.15 | -88,102,331.85 | -48.73% |
| costs | 2025-01-01 to 2026-01-01 (excl.) | profit | 32,250,626.81 | 27,881,232.19 | -4,369,394.62 | -13.55% |
| fleet | 2023-01-01 to 2026-01-01 (excl.) | booking value | 1,404,801,157.92 | 1,404,801,157.92 | +0.00 | +0.00% |
| fleet | 2025-01-01 to 2026-01-01 (excl.) | booking value | 493,272,633.30 | 493,272,633.30 | +0.00 | -0.00% |

Fleet keeps the total by construction; what moves is the split:

- whole_history: 32,465,200.46 UAH (2.31%) of 5,235 bookings of 66 vehicles go to another class or branch.
- last_12_months: 2,824,233.14 UAH (0.57%) of 469 bookings of 18 vehicles go to another class or branch.

## tariffs, whole history

| Class | PIT | Naive | Difference | Relative |
|---|---|---|---|---|
| COMP | 295,336,147.63 | 319,574,130.81 | +24,237,983.18 | +8.21% |
| ECON | 244,534,256.79 | 264,967,649.38 | +20,433,392.59 | +8.36% |
| PREM | 220,010,551.97 | 236,678,317.36 | +16,667,765.39 | +7.58% |
| SUV | 419,344,778.78 | 438,685,470.69 | +19,340,691.91 | +4.61% |
| VAN | 237,055,775.54 | 252,682,033.71 | +15,626,258.17 | +6.59% |

Month with the largest relative distortion: 2023-01, +4,623,436.63 UAH (+13.78%).

## costs, whole history

| Component | PIT | Naive | Difference | Relative |
|---|---|---|---|---|
| variable | 138,261,553.20 | 180,680,502.15 | +42,418,948.95 | +30.68% |
| fixed | 1,081,757,518.61 | 1,127,440,901.51 | +45,683,382.90 | +4.22% |

| Class | PIT | Naive | Difference | Relative |
|---|---|---|---|---|
| COMP | 33,141,450.21 | 14,295,665.14 | -18,845,785.07 | -56.86% |
| ECON | 14,799,455.84 | -1,384,942.73 | -16,184,398.57 | -109.36% |
| PREM | 19,401,751.50 | 5,635,686.17 | -13,766,065.33 | -70.95% |
| SUV | 84,527,882.11 | 59,989,919.74 | -24,537,962.37 | -29.03% |
| VAN | 28,922,454.34 | 14,154,333.83 | -14,768,120.51 | -51.06% |

Month with the largest relative distortion: 2023-01, -3,817,512.82 UAH (-347.16%).

## fleet, whole history

| Class | PIT | Naive | Difference | Relative |
|---|---|---|---|---|
| COMP | 293,194,629.56 | 289,162,395.42 | -4,032,234.14 | -1.38% |
| ECON | 242,511,246.40 | 243,512,016.01 | +1,000,769.61 | +0.41% |
| PREM | 218,363,553.58 | 221,452,189.49 | +3,088,635.91 | +1.41% |
| SUV | 415,697,530.39 | 415,321,188.92 | -376,341.47 | -0.09% |
| VAN | 235,034,197.99 | 235,353,368.08 | +319,170.09 | +0.14% |

Cross-check (separate SQL with the versions of the ground truth): all totals agree to the cent.
