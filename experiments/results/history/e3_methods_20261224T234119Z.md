# E3: methods on random scenarios

Run at 2026-12-24T23:41:19+00:00, commit `8adf956`: `uv run python experiments/e3_methods.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb`.

| Method | max rel. residual | median rel. residual | share <= 1e-9 | share <= 1e-12 | max 24-order spread | median us/call | entry/exit share (zeros, median) |
|---|---|---|---|---|---|---|---|
| lmdi | 1.51e-15 | 8.28e-17 | 1.0000 | 1.0000 | 2.49e-15 | 53 | 77.90% |
| lmdi_delta | 1.51e-15 | 8.66e-17 | 1.0000 | 1.0000 | 2.49e-15 | 73 | 0.00% |
| laspeyres | 1.19e+03 | 3.04e-02 | 0.0006 | 0.0006 | 2.38e-13 | 24 | 0.00% |
| paasche | 7.88e+03 | 3.12e-02 | 0.0006 | 0.0006 | 1.18e-12 | 24 | 0.00% |
| shapley | 2.96e-13 | 5.44e-17 | 1.0000 | 1.0000 | 5.91e-13 | 105 | 0.00% |
| sequential | 6.48e-14 | 5.10e-17 | 1.0000 | 1.0000 | 7.88e+03 | 23 | 0.00% |

Agreement with exact Shapley on scenarios without zeros: largest difference of a factor total, relative to the scale.

| Method | median | p99 | max |
|---|---|---|---|
| lmdi | 1.39e-03 | 1.35e-02 | 3.92e-02 |
| lmdi_delta | 1.39e-03 | 1.35e-02 | 3.92e-02 |
| laspeyres | 1.84e-02 | 8.99e-02 | 2.33e-01 |
| paasche | 1.86e-02 | 9.54e-02 | 1.82e-01 |
| sequential | 1.70e-02 | 9.18e-02 | 2.42e-01 |

Telescoping: 1000 chains of 12 steps, largest relative error lmdi 2.19e-16, lmdi_delta 2.19e-16.

Published data S-42-92bad0d5 (Synthetic, calibrated): 472 decompositions of revenue, variable_costs, fixed_costs, profit, largest relative residual 1.95e-16, largest absolute residual 1.63e-08 UAH; chain over 36 months, relative error revenue 2.01e-16, variable_costs 0.00e+00, fixed_costs 3.04e-17, profit 1.91e-15.

Published data M-42-f1f021f5 (Synthetic, calibrated): 472 decompositions of revenue, variable_costs, fixed_costs, profit, largest relative residual 3.67e-16, largest absolute residual 5.36e-07 UAH; chain over 36 months, relative error revenue 0.00e+00, variable_costs 7.35e-17, fixed_costs 1.16e-16, profit 1.46e-15.
