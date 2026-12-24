# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-22T22:09:34+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | KB target |
|---|---|---|---|---|---|---|
| whatif_simulate | 94.6 | 57.4 | 59.5 | 87.7 | 70,650 | < 300 ms: met (p95) |
| health | 23.4 | 17.5 | 18.9 | 18.9 | 390 |  |
| meta_schema | 16.2 | 19.2 | 21.5 | 26.1 | 6,170 |  |
| overview | 29.3 | 31.0 | 32.3 | 32.5 | 57,915 |  |
| decomposition | 27.3 | 25.7 | 30.3 | 30.9 | 134,867 | < 500 ms: met (p95) |
| decomposition_daily_range | 24.6 | 25.6 | 28.3 | 30.8 | 134,821 |  |
| decomposition_compare | 43.7 | 42.9 | 44.3 | 45.3 | 13,292 |  |
| scenarios_list | 21.9 | 17.6 | 18.7 | 18.7 | 16 |  |
| audit_pit | 50.5 | 52.4 | 80.7 | 81.0 | 227,303 |  |
| quality_summary | 22.5 | 20.3 | 23.8 | 24.7 | 5,890 |  |
| quality_quarantine | 20.7 | 19.8 | 20.7 | 21.0 | 32,047 |  |
| lineage | 17.2 | 17.0 | 17.6 | 18.0 | 12,335 |  |
| lineage_explain | 29.3 | 24.6 | 26.3 | 26.3 | 5,160 |  |
| benchmarks | 2.8 | 2.0 | 2.5 | 2.7 | 44,005 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
