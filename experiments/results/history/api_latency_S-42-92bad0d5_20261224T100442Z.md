# API latency: S-42-92bad0d5 (Synthetic (calibrated))

Tier S; 30 warm requests per endpoint after one cold request, sequential, one keep-alive connection, real HTTP to uvicorn on localhost. Run at 2026-12-24T10:04:42+00:00 on Windows-11-10.0.26300-SP0, Python 3.12.10, 16 CPUs.

| Endpoint | Cold ms | Median ms | p95 ms | Max ms | Bytes | KB target |
|---|---|---|---|---|---|---|
| whatif_simulate | 119.6 | 60.1 | 62.8 | 64.1 | 70,609 | < 300 ms: met (p95) |
| health | 24.3 | 17.6 | 18.9 | 19.9 | 400 |  |
| meta_schema | 16.5 | 19.9 | 21.7 | 21.8 | 6,900 |  |
| overview | 31.2 | 31.8 | 34.1 | 37.5 | 57,921 |  |
| decomposition | 28.3 | 27.1 | 28.7 | 29.5 | 159,538 | < 500 ms: met (p95) |
| decomposition_daily_range | 28.9 | 27.8 | 29.5 | 30.1 | 158,286 |  |
| decomposition_compare | 44.2 | 44.3 | 46.3 | 46.5 | 13,284 |  |
| decomposition_bridge | 129.7 | 126.7 | 130.8 | 132.2 | 76,756 | < 500 ms: met (p95) |
| scenarios_list | 23.3 | 18.0 | 18.9 | 18.9 | 16 |  |
| audit_pit | 53.6 | 53.5 | 85.9 | 91.2 | 254,555 |  |
| quality_summary | 21.8 | 20.4 | 21.8 | 21.9 | 9,012 |  |
| quality_quarantine | 20.4 | 20.3 | 24.5 | 25.7 | 32,081 |  |
| lineage | 27.2 | 18.1 | 18.8 | 18.9 | 45,401 |  |
| lineage_explain | 28.8 | 25.7 | 27.1 | 27.2 | 5,158 |  |
| benchmarks | 2.9 | 2.1 | 2.2 | 2.3 | 46,628 |  |

Cold: first call after the process start (the What-If call also fits the elasticity model).
