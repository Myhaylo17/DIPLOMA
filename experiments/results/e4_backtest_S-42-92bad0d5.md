# E4: What-If backtest, S-42-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-26T13:37:37+00:00, commit `9dff301`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 4.86% | 12.91% | -4.72% | 3 of 12 (expected 10.8) | met |
| profit, KB model | 71.94% | 72.59% | +42.74% | 4 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 4.63% | 13.08% | -4.44% | 3 of 12 (expected 10.8) | met |
| profit, class x month effects | 73.79% | 73.75% | +46.56% | 4 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 71.08% | 71.37% | -58.04% | 7 of 12 | - |
| revenue, last year repeated (reference) | 5.33% | 13.09% | -5.29% | - | - |
| profit, last year repeated (reference) | 104.60% | 75.88% | +110.33% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 3.18% | 121.13% |
| ECON | 2.60% | 114.13% |
| PREM | 9.90% | 127.48% |
| SUV | 7.40% | 21.54% |
| VAN | 7.44% | 113.83% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 469.56M | 492.84M | +23.29M | +26.33M | -3.04M | - |
| profit | 46.03M | 32.25M | -13.78M | +21.69M | -2.67M | -32.80M |

The absolute profit error of the months is 5.00% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
