# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-24T11:32:28+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs. Invented older releases next to the database: 12.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | Target |
|---|---|---|---|---|---|---|
| whatif_simulate | 123.2 | 56.0 | 58.2 | 58.5 | 70,627 | < 300 ms: met (p95) |
| health | 22.3 | 18.1 | 19.6 | 20.3 | 400 |  |
| meta_schema | 16.9 | 20.3 | 22.6 | 23.3 | 6,826 |  |
| overview | 29.5 | 31.9 | 33.2 | 38.2 | 57,921 |  |
| decomposition | 26.4 | 26.6 | 28.2 | 28.6 | 159,538 | < 500 ms: met (p95) |
| decomposition_daily_range | 27.4 | 27.7 | 30.0 | 34.5 | 158,286 |  |
| decomposition_compare | 44.6 | 43.9 | 45.5 | 45.8 | 13,284 |  |
| decomposition_bridge | 126.8 | 127.4 | 133.1 | 133.5 | 76,756 | < 500 ms: met (p95) |
| scenarios_list | 22.1 | 18.2 | 18.9 | 19.4 | 16 |  |
| audit_pit | 52.6 | 53.2 | 83.6 | 84.0 | 254,555 |  |
| release_diff | 279.1 | 285.1 | 295.3 | 298.7 | 28,458 | < 500 ms: met (p95) |
| quality_summary | 34.1 | 28.4 | 30.5 | 30.6 | 12,049 |  |
| quality_quarantine | 19.7 | 20.2 | 21.1 | 21.3 | 32,081 |  |
| lineage | 28.5 | 18.6 | 19.5 | 19.7 | 45,568 |  |
| lineage_explain | 30.5 | 26.5 | 31.5 | 32.8 | 5,158 |  |
| benchmarks | 33.1 | 2.1 | 2.3 | 2.3 | 46,628 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
