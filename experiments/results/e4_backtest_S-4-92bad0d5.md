# E4: What-If backtest, S-4-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-24T23:41:30+00:00, commit `8adf956`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 2.83% | 12.26% | -2.14% | 7 of 12 (expected 10.8) | met |
| profit, KB model | 78.82% | 76.39% | +87.99% | 4 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 3.09% | 12.37% | -2.46% | 7 of 12 (expected 10.8) | met |
| profit, class x month effects | 77.02% | 75.53% | +82.86% | 4 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 67.41% | 71.19% | -20.74% | 4 of 12 | - |
| revenue, last year repeated (reference) | 4.32% | 12.63% | -3.95% | - | - |
| profit, last year repeated (reference) | 120.27% | 76.41% | +136.19% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 5.61% | 104.52% |
| ECON | 4.41% | 92.88% |
| PREM | 7.94% | 108.15% |
| SUV | 7.38% | 45.67% |
| VAN | 4.13% | 99.71% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 484.29M | 494.85M | +10.57M | +14.22M | -3.65M | - |
| profit | 57.27M | 30.47M | -26.81M | +9.71M | -3.29M | -33.23M |

The absolute profit error of the months is 5.49% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
