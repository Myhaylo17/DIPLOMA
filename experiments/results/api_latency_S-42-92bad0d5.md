# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-22T21:53:42+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | KB target |
|---|---|---|---|---|---|---|
| whatif_simulate | 91.6 | 58.0 | 63.6 | 83.7 | 70,648 | < 300 ms: met (p95) |
| health | 23.7 | 18.4 | 20.5 | 21.3 | 390 |  |
| meta_schema | 19.6 | 20.4 | 24.2 | 25.8 | 6,170 |  |
| overview | 34.3 | 31.8 | 33.0 | 33.0 | 57,915 |  |
| decomposition | 26.6 | 26.8 | 28.4 | 29.0 | 134,867 | < 500 ms: met (p95) |
| decomposition_daily_range | 26.6 | 27.7 | 28.9 | 29.2 | 134,821 |  |
| decomposition_compare | 45.7 | 44.5 | 48.9 | 52.9 | 14,069 |  |
| scenarios_list | 23.5 | 18.2 | 19.3 | 19.6 | 16 |  |
| audit_pit | 53.4 | 53.0 | 82.8 | 83.6 | 227,303 |  |
| quality_summary | 27.7 | 21.2 | 21.8 | 21.9 | 5,890 |  |
| quality_quarantine | 22.9 | 20.8 | 21.8 | 22.1 | 32,047 |  |
| lineage | 16.6 | 17.8 | 18.4 | 18.6 | 12,335 |  |
| lineage_explain | 27.6 | 25.8 | 27.2 | 27.5 | 5,160 |  |
| benchmarks | 2.7 | 2.0 | 2.2 | 2.4 | 44,005 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
