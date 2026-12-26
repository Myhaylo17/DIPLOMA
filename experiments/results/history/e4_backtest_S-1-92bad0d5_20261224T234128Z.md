# E4: What-If backtest, S-1-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-24T23:41:28+00:00, commit `8adf956`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 3.18% | 12.35% | -1.80% | 9 of 12 (expected 10.8) | met |
| profit, KB model | 80.69% | 74.79% | +77.29% | 5 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 3.55% | 12.19% | -2.64% | 6 of 12 (expected 10.8) | met |
| profit, class x month effects | 75.92% | 73.31% | +65.48% | 5 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 70.65% | 70.05% | -23.88% | 4 of 12 | - |
| revenue, last year repeated (reference) | 4.20% | 12.42% | -3.99% | - | - |
| profit, last year repeated (reference) | 112.80% | 74.87% | +121.88% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 3.87% | 115.77% |
| ECON | 4.94% | 136.67% |
| PREM | 7.16% | 126.79% |
| SUV | 7.76% | 43.41% |
| VAN | 5.72% | 100.85% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 486.08M | 494.99M | +8.91M | +9.13M | -0.22M | - |
| profit | 58.28M | 32.88M | -25.41M | +8.07M | -0.24M | -33.24M |

The absolute profit error of the months is 5.79% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
