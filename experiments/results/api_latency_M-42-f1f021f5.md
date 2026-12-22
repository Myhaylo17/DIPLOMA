# API latency: M-42-f1f021f5 (Synthetic (calibrated))

Tier M; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-22T22:09:55+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | KB target |
|---|---|---|---|---|---|---|
| whatif_simulate | 258.1 | 110.5 | 117.1 | 119.3 | 80,406 | < 300 ms: met (p95) |
| health | 23.1 | 17.4 | 18.4 | 18.7 | 391 |  |
| meta_schema | 15.9 | 19.6 | 20.4 | 20.7 | 6,283 |  |
| overview | 36.9 | 37.3 | 38.7 | 39.2 | 111,075 |  |
| decomposition | 33.4 | 32.5 | 36.6 | 63.1 | 319,930 | < 500 ms: met (p95) |
| decomposition_daily_range | 34.4 | 35.1 | 39.2 | 65.4 | 319,864 |  |
| decomposition_compare | 51.8 | 50.7 | 52.2 | 53.0 | 13,285 |  |
| scenarios_list | 24.0 | 17.9 | 19.2 | 20.2 | 16 |  |
| audit_pit | 215.9 | 199.6 | 232.7 | 242.1 | 598,972 |  |
| quality_summary | 25.8 | 20.9 | 21.6 | 22.6 | 5,928 |  |
| quality_quarantine | 21.3 | 22.0 | 23.1 | 25.0 | 31,877 |  |
| lineage | 17.6 | 17.0 | 17.6 | 17.9 | 12,335 |  |
| lineage_explain | 35.8 | 32.3 | 33.4 | 33.9 | 5,163 |  |
| benchmarks | 2.7 | 2.0 | 2.4 | 2.5 | 44,005 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
