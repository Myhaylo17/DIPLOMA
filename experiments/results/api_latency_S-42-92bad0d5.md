# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-24T17:20:14+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs. Invented older releases next to the database: 0.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | Target |
|---|---|---|---|---|---|---|
| whatif_simulate | 96.6 | 59.3 | 63.1 | 63.5 | 70,627 | < 300 ms: met (p95) |
| health | 24.4 | 18.4 | 19.9 | 21.0 | 400 |  |
| meta_schema | 17.5 | 21.2 | 22.8 | 23.1 | 6,826 |  |
| overview | 33.4 | 31.8 | 33.7 | 33.9 | 57,921 |  |
| decomposition | 27.6 | 27.3 | 29.0 | 29.4 | 159,538 | < 500 ms: met (p95) |
| decomposition_daily_range | 28.7 | 27.4 | 29.4 | 31.7 | 158,286 |  |
| decomposition_compare | 44.5 | 45.6 | 57.5 | 63.3 | 13,286 |  |
| decomposition_bridge | 147.4 | 130.1 | 134.5 | 135.2 | 76,756 | < 500 ms: met (p95) |
| decomposition_concentration | 35.9 | 33.4 | 65.1 | 65.3 | 454,053 | < 500 ms: met (p95) |
| whatif_surface | 47.5 | 38.3 | 43.5 | 49.8 | 112,160 | < 300 ms: met (p95) |
| whatif_backtest | 119.2 | 120.2 | 124.8 | 152.2 | 27,475 | < 500 ms: met (p95) |
| scenarios_list | 25.3 | 17.9 | 19.6 | 21.1 | 16 |  |
| audit_pit | 52.5 | 53.1 | 83.2 | 84.6 | 254,555 |  |
| release_diff | 18.9 | 17.9 | 19.0 | 19.4 | 442 | < 500 ms: met (p95) |
| quality_summary | 30.1 | 28.2 | 35.6 | 35.8 | 12,049 |  |
| quality_quarantine | 21.3 | 20.4 | 22.5 | 24.7 | 32,081 |  |
| lineage | 29.3 | 18.1 | 19.3 | 19.4 | 45,801 |  |
| lineage_blast_radius | 34.5 | 33.9 | 35.1 | 35.6 | 19,810 | < 500 ms: met (p95) |
| lineage_explain | 32.0 | 26.6 | 28.5 | 62.0 | 5,158 |  |
| benchmarks | 3.0 | 2.2 | 2.7 | 3.3 | 46,628 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
