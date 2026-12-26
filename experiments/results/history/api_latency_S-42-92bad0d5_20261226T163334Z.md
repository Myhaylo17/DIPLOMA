# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 100 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-26T16:33:34+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs. Invented older releases next to the database: 0.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | Target |
|---|---|---|---|---|---|---|
| whatif_simulate | 92.1 | 60.2 | 66.2 | 70.9 | 71,384 | < 300 ms: met (p95) |
| health | 23.0 | 16.3 | 17.4 | 18.7 | 400 |  |
| meta_schema | 15.9 | 18.2 | 19.6 | 20.2 | 6,929 |  |
| overview | 33.1 | 29.5 | 31.1 | 31.9 | 57,921 |  |
| decomposition | 24.4 | 24.7 | 26.6 | 56.4 | 152,900 | < 500 ms: met (p95) |
| decomposition_daily_range | 24.4 | 25.9 | 31.3 | 55.4 | 151,643 |  |
| decomposition_compare | 41.3 | 41.7 | 43.6 | 44.4 | 13,282 |  |
| decomposition_bridge | 52.9 | 52.7 | 54.8 | 81.6 | 76,756 | < 500 ms: met (p95) |
| decomposition_concentration | 28.3 | 28.1 | 31.1 | 65.4 | 344,930 | < 500 ms: met (p95) |
| whatif_surface | 32.8 | 37.7 | 42.6 | 68.5 | 112,366 | < 300 ms: met (p95) |
| whatif_goal_seek | 31.3 | 30.3 | 32.3 | 32.8 | 2,472 |  |
| whatif_backtest | 78.8 | 65.3 | 68.8 | 100.2 | 27,927 | < 500 ms: met (p95) |
| scenarios_list | 22.6 | 16.1 | 17.3 | 19.0 | 16 |  |
| audit_pit | 51.3 | 51.6 | 81.8 | 85.1 | 254,555 |  |
| release_diff | 17.3 | 16.4 | 17.4 | 18.4 | 442 | < 500 ms: met (p95) |
| quality_summary | 27.6 | 26.2 | 27.6 | 29.7 | 12,049 |  |
| quality_quarantine | 19.6 | 18.3 | 19.2 | 20.0 | 32,081 |  |
| lineage | 28.2 | 16.5 | 18.2 | 19.3 | 45,827 |  |
| lineage_blast_radius | 32.4 | 21.5 | 22.8 | 52.7 | 19,810 | < 500 ms: met (p95) |
| lineage_explain | 29.1 | 24.8 | 26.0 | 27.6 | 5,158 |  |
| benchmarks | 6.4 | 5.1 | 5.7 | 35.4 | 247,915 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
