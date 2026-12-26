# API latency: M-42-f1f021f5 (Synthetic (calibrated))

Tier M; 100 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-26T16:35:25+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs. Invented older releases next to the database: 0.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | Target |
|---|---|---|---|---|---|---|
| whatif_simulate | 228.4 | 114.4 | 123.5 | 128.2 | 81,691 | < 300 ms: met (p95) |
| health | 22.8 | 16.0 | 17.4 | 18.4 | 400 |  |
| meta_schema | 15.4 | 17.9 | 19.2 | 20.2 | 7,041 |  |
| overview | 39.6 | 35.3 | 37.1 | 65.7 | 111,075 |  |
| decomposition | 33.4 | 32.8 | 37.5 | 68.3 | 338,498 | < 500 ms: met (p95) |
| decomposition_daily_range | 32.5 | 34.6 | 37.6 | 67.0 | 338,604 |  |
| decomposition_compare | 49.4 | 49.3 | 51.2 | 52.0 | 13,276 |  |
| decomposition_bridge | 86.3 | 85.8 | 89.5 | 117.2 | 76,858 | < 500 ms: met (p95) |
| decomposition_concentration | 45.5 | 42.3 | 73.6 | 91.8 | 873,637 | < 500 ms: met (p95) |
| whatif_surface | 54.6 | 67.5 | 75.7 | 98.7 | 113,067 | < 300 ms: met (p95) |
| whatif_goal_seek | 47.9 | 43.7 | 46.7 | 71.8 | 2,483 |  |
| whatif_backtest | 219.9 | 130.5 | 136.5 | 140.4 | 31,867 | < 500 ms: met (p95) |
| scenarios_list | 22.9 | 15.9 | 17.5 | 18.6 | 16 |  |
| audit_pit | 220.0 | 174.5 | 208.3 | 229.2 | 673,536 |  |
| release_diff | 22.0 | 16.3 | 17.4 | 18.0 | 442 | < 500 ms: met (p95) |
| quality_summary | 85.1 | 85.3 | 95.3 | 99.4 | 12,115 |  |
| quality_quarantine | 23.9 | 19.6 | 20.7 | 22.3 | 31,911 |  |
| lineage | 26.5 | 16.2 | 17.3 | 17.9 | 45,827 |  |
| lineage_blast_radius | 108.2 | 22.7 | 24.2 | 25.2 | 19,861 | < 500 ms: met (p95) |
| lineage_explain | 36.4 | 32.6 | 34.9 | 65.3 | 5,160 |  |
| benchmarks | 6.2 | 5.1 | 5.6 | 35.5 | 247,915 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
