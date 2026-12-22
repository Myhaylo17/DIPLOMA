# API latency: M-42-f1f021f5 (Synthetic (calibrated))

Tier M; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-22T21:56:22+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | KB target |
|---|---|---|---|---|---|---|
| whatif_simulate | 249.6 | 111.3 | 115.6 | 115.9 | 80,404 | < 300 ms: met (p95) |
| health | 22.4 | 16.0 | 17.0 | 17.1 | 391 |  |
| meta_schema | 14.5 | 18.0 | 19.1 | 19.2 | 6,283 |  |
| overview | 35.7 | 35.0 | 37.6 | 38.2 | 111,075 |  |
| decomposition | 31.4 | 31.0 | 34.2 | 59.2 | 319,930 | < 500 ms: met (p95) |
| decomposition_daily_range | 32.4 | 33.3 | 35.5 | 62.7 | 319,864 |  |
| decomposition_compare | 50.1 | 48.9 | 50.2 | 50.4 | 14,064 |  |
| scenarios_list | 20.4 | 16.2 | 17.7 | 18.0 | 16 |  |
| audit_pit | 169.4 | 171.1 | 205.3 | 213.8 | 598,972 |  |
| quality_summary | 21.5 | 19.2 | 20.1 | 20.2 | 5,928 |  |
| quality_quarantine | 20.5 | 19.5 | 20.3 | 20.4 | 31,877 |  |
| lineage | 15.5 | 15.6 | 16.4 | 16.6 | 12,335 |  |
| lineage_explain | 35.5 | 30.7 | 34.3 | 34.6 | 5,163 |  |
| benchmarks | 2.8 | 2.0 | 2.2 | 2.8 | 44,005 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
