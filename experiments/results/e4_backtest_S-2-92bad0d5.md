# E4: What-If backtest, S-2-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-26T13:37:39+00:00, commit `9dff301`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 3.69% | 12.50% | -2.98% | 5 of 12 (expected 10.8) | met |
| profit, KB model | 68.77% | 77.72% | +55.28% | 3 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 3.62% | 12.45% | -2.85% | 5 of 12 (expected 10.8) | met |
| profit, class x month effects | 69.83% | 77.62% | +56.64% | 3 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 56.59% | 73.46% | -31.95% | 5 of 12 | - |
| revenue, last year repeated (reference) | 4.53% | 12.52% | -4.44% | - | - |
| profit, last year repeated (reference) | 100.49% | 76.59% | +103.16% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 4.49% | 99.73% |
| ECON | 5.04% | 86.00% |
| PREM | 5.10% | 117.16% |
| SUV | 5.19% | 38.32% |
| VAN | 8.72% | 71.43% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 484.55M | 499.41M | +14.86M | +14.65M | +0.21M | - |
| profit | 58.99M | 37.99M | -21.00M | +12.10M | +0.19M | -33.29M |

The absolute profit error of the months is 5.37% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
