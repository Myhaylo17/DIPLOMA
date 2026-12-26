# E4: summary over 6 data sets (Synthetic (calibrated))

Run at 2026-12-26T13:37:40+00:00, commit `9dff301`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

WAPE over the 12 held-out months; in brackets the worst class; then months inside the 90 % interval. Last year repeated: every month of 2025 taken as the same month of 2024, without any model.

| Run | Revenue, KB model | Revenue, last year repeated | Profit, KB model | Profit, last year repeated | Profit, cost rates known | Revenue, class x month | Profit, class x month |
|---|---|---|---|---|---|---|---|
| S-42-92bad0d5 | 4.9% (9.9%), 3/12 | 5.3% | 71.9% (127.5%), 4/12 | 104.6% | 71.1%, 7/12 | 4.6% (10.0%), 3/12 | 73.8% (131.6%), 4/12 |
| M-42-f1f021f5 | 2.8% (5.0%), 1/12 | 3.8% | 94.1% (145.8%), 1/12 | 120.9% | 95.0%, 0/12 | 3.6% (7.1%), 1/12 | 93.4% (146.5%), 0/12 |
| S-1-92bad0d5 | 3.2% (7.8%), 9/12 | 4.2% | 80.7% (136.7%), 5/12 | 112.8% | 70.7%, 4/12 | 3.5% (7.4%), 6/12 | 75.9% (146.2%), 5/12 |
| S-2-92bad0d5 | 3.7% (8.7%), 5/12 | 4.5% | 68.8% (117.2%), 3/12 | 100.5% | 56.6%, 5/12 | 3.6% (8.2%), 5/12 | 69.8% (117.2%), 3/12 |
| S-3-92bad0d5 | 3.7% (6.8%), 7/12 | 5.1% | 65.0% (143.4%), 5/12 | 89.8% | 59.4%, 5/12 | 4.0% (7.6%), 6/12 | 62.2% (140.7%), 5/12 |
| S-4-92bad0d5 | 2.8% (7.9%), 7/12 | 4.3% | 78.8% (108.2%), 4/12 | 120.3% | 67.4%, 4/12 | 3.1% (8.1%), 7/12 | 77.0% (115.4%), 4/12 |

Inside the 90 % interval (KB model): revenue 32 and profit 22 of 72 months, 64.8 expected.
