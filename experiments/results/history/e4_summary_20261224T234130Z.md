# E4: summary over 6 data sets (Synthetic (calibrated))

Run at 2026-12-24T23:41:30+00:00, commit `8adf956`: `uv run python experiments/e4_backtest.py --db data/gold/analytic.duckdb data/gold/analytic_M.duckdb data/tmp/whatif/S-1.duckdb data/tmp/whatif/S-2.duckdb data/tmp/whatif/S-3.duckdb data/tmp/whatif/S-4.duckdb`.

WAPE over the 12 held-out months; in brackets the worst class; then months inside the 90 % interval.

| Run | Revenue, KB model | Profit, KB model | Profit, cost rates known | Revenue, class x month | Profit, class x month |
|---|---|---|---|---|---|
| S-42-92bad0d5 | 4.9% (9.9%), 3/12 | 71.9% (127.5%), 4/12 | 71.1%, 7/12 | 4.6% (10.0%), 3/12 | 73.8% (131.6%), 4/12 |
| M-42-f1f021f5 | 2.8% (5.0%), 1/12 | 94.1% (145.8%), 1/12 | 95.0%, 0/12 | 3.6% (7.1%), 1/12 | 93.4% (146.5%), 0/12 |
| S-1-92bad0d5 | 3.2% (7.8%), 9/12 | 80.7% (136.7%), 5/12 | 70.7%, 4/12 | 3.5% (7.4%), 6/12 | 75.9% (146.2%), 5/12 |
| S-2-92bad0d5 | 3.7% (8.7%), 5/12 | 68.8% (117.2%), 3/12 | 56.6%, 5/12 | 3.6% (8.2%), 5/12 | 69.8% (117.2%), 3/12 |
| S-3-92bad0d5 | 3.7% (6.8%), 7/12 | 65.0% (143.4%), 5/12 | 59.4%, 5/12 | 4.0% (7.6%), 6/12 | 62.2% (140.7%), 5/12 |
| S-4-92bad0d5 | 2.8% (7.9%), 7/12 | 78.8% (108.2%), 4/12 | 67.4%, 4/12 | 3.1% (8.1%), 7/12 | 77.0% (115.4%), 4/12 |

Inside the 90 % interval (KB model): revenue 32 and profit 22 of 72 months, 64.8 expected.
