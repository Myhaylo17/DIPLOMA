# E4: What-If backtest, M-42-f1f021f5 (Synthetic (calibrated))

Run at 2026-12-24T23:41:28+00:00, commit `8adf956`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

Trained on 2023-01-01 to 2025-01-01 (excl.), forecast 2025-01-01 to 2026-01-01 (excl.) from the same months a year earlier. Target of the KB: WAPE <= 15%. The data are synthetic: this tests the method, not a market. Realised prices and fleet are taken as known.

| Forecast | WAPE months | WAPE cells | Bias | Months in the 90 % interval | Target |
|---|---|---|---|---|---|
| revenue, KB model | 2.81% | 8.35% | -2.79% | 1 of 12 (expected 10.8) | met |
| profit, KB model | 94.14% | 62.26% | +71.85% | 1 of 12 (expected 10.8) | **not met** |
| revenue, class x month effects | 3.57% | 8.65% | -3.57% | 1 of 12 (expected 10.8) | met |
| profit, class x month effects | 93.36% | 61.70% | +60.18% | 0 of 12 (expected 10.8) | **not met** |
| profit, KB model, cost rates of the horizon known (explains, not a score) | 94.97% | 59.11% | -36.12% | 0 of 12 | - |
| revenue, last year repeated (reference) | 3.82% | 8.78% | -3.82% | - | - |
| profit, last year repeated (reference) | 120.89% | 54.90% | +136.13% | - | - |

## By class (KB model, WAPE over months)

| Class | Revenue | Profit |
|---|---|---|
| COMP | 2.44% | 122.22% |
| ECON | 3.57% | 140.29% |
| PREM | 3.28% | 145.78% |
| SUV | 5.03% | 24.61% |
| VAN | 2.49% | 116.14% |

## Where the error comes from (KB model, actual minus forecast, UAH)

| Output | Forecast | Actual | Error | Volume | Price | Cost rates |
|---|---|---|---|---|---|---|
| revenue | 11,947.00M | 12,289.80M | +342.80M | +351.15M | -8.35M | - |
| profit | 1,308.24M | 761.28M | -546.95M | +286.19M | -8.18M | -824.97M |

The absolute profit error of the months is 6.57% of revenue: profit is a small difference of large sums, so the same error weighs more in its WAPE.
