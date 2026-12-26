# E4: What-If backtest, S-3-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-26T13:37:39+00:00, commit `9dff301`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 3.66% | 12.38% | -2.79% | 7 of 12 (expected 10.8) | met |
| profit, KB model | 64.98% | 72.62% | +57.90% | 5 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 4.03% | 12.61% | -3.34% | 6 of 12 (expected 10.8) | met |
| profit, class x month effects | 62.17% | 73.12% | +51.24% | 5 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 59.42% | 69.93% | -27.46% | 5 of 12 | - |
| revenue, last year repeated (reference) | 5.13% | 13.08% | -4.91% | - | - |
| profit, last year repeated (reference) | 89.82% | 74.63% | +95.63% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 3.55% | 128.42% |
| ECON | 3.56% | 115.35% |
| PREM | 6.81% | 143.40% |
| SUV | 6.03% | 26.02% |
| VAN | 6.21% | 79.01% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 494.95M | 509.17M | +14.22M | +14.34M | -0.13M | - |
| profit | 62.20M | 39.39M | -22.81M | +11.05M | -0.08M | -33.78M |

The absolute profit error of the months is 5.35% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
