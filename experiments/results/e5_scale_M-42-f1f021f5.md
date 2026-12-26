# E5: scale, tier M, M-42-f1f021f5 (Synthetic (calibrated))

Run at 2026-12-26T12:31:40+00:00, commit `ec73808`: `uv run python experiments/e5_scale.py run --tier M --repeats 3`.

Windows-11-10.0.26300-SP0, 16 CPUs, 31,904 MiB RAM; CPU busy before the run 2%. DuckDB: memory_limit 4GB, 4 threads.

| Step | Seconds | Peak RAM, MiB | Peak committed, MiB | Peak spill, MiB |
|---|---|---|---|---|
| generate | 11.0 | 542 | 1,472 | 0 |
| verify_raw | 4.9 | 1,295 | 1,824 | 0 |
| etl (median of 3; memory: largest) | 110.4 | 4,192 | 4,912 | 3,245 |
| verify | 16.0 | 2,248 | 2,757 | 0 |

ETL seconds by step (first run): bronze 7.7, scd2 0.1, dq_silver 11.7, gold 37.4, silver_export 19.3, hash 24.8, publish 0.8. Gold in 11 batches of vehicles.
Raw bookings 6,159,103, rejected 179,391, silver 5,979,712, gold cells 4,500. Same content hash in all runs: True (`73f35bb19ae00a50`).
Size on disk, MiB: raw 119, bronze 365, silver 270, gold 225.
Checks of the raw data (V1-V11): pass. Checks against the ground truth: pass.
- E1 pass: DQ recall and precision against defects.parquet (rule must match): recall 1.0000 (179391/179391), precision 1.0000 (179391/179391); R01: tp=35878 fn=0 fp=0, R02: tp=17939 fn=0 fp=0, R03: tp=44848 fn=0 fp=0, R04: tp=17939 fn=0 fp=0, R05: tp=17939 fn=0 fp=0, R06: tp=17939 fn=0 fp=0, R07: tp=26909 fn=0 fp=0
- E2 pass: silver bookings equal bookings_clean: 5979712 silver vs 5979712 clean rows; 0 extra, 0 missing; content hash 24030421938f vs 24030421938f
- E3 pass: dim_tariffs equals tariff_versions_true: 1182 vs 1182 versions; 0 extra, 0 missing
- E3 pass: dim_cost_rules equals cost_versions_true: 500 vs 500 versions; 0 extra, 0 missing
- E3 pass: dim_fleet equals fleet_versions_true: 30590 vs 30590 versions; 0 extra, 0 missing
- E4 pass: R08 warnings against planted price overrides: recall 1.0000 (29619/29619), precision 1.0000 (29619/29619)
- E5 pass: sum(prorated_revenue) equals completed-booking revenue within 0.01: prorated 35268354233.27 vs completed 35268354233.27, difference 0.00
- E6 pass: gold vs noise-free expected_gold (reported): 4500 matching cells (4500 gold, 4500 expected); revenue 35174315009.40 vs 35514964843.37 (-0.96%); utilisation 0.6434 vs 0.6500; R09 alerts 634, of which 408 on the 541 expected negative-margin cells

Decomposition of profit in process (125 segments): median 11.8 ms, p95 12.8 ms; relative residual 2.3e-17.

## API, 100 warm requests per endpoint

| Endpoint | Cold ms | p50 ms | p95 ms | Max ms | Target |
|---|---|---|---|---|---|
| whatif_simulate | 223.8 | 110.9 | 114.8 | 140.2 | < 300 ms: met (p95) |
| health | 23.8 | 17.3 | 23.4 | 25.4 |  |
| meta_schema | 17.2 | 19.4 | 21.1 | 26.1 |  |
| overview | 38.2 | 37.2 | 43.0 | 69.7 |  |
| decomposition | 34.2 | 33.8 | 42.4 | 71.3 | < 500 ms: met (p95) |
| decomposition_daily_range | 34.8 | 35.3 | 65.6 | 101.6 |  |
| decomposition_compare | 50.9 | 50.9 | 53.2 | 55.2 |  |
| decomposition_bridge | 299.0 | 303.2 | 322.3 | 378.2 | < 500 ms: met (p95) |
| decomposition_concentration | 50.0 | 42.7 | 74.5 | 76.3 | < 500 ms: met (p95) |
| whatif_surface | 61.0 | 64.7 | 68.5 | 82.8 | < 300 ms: met (p95) |
| whatif_backtest | 367.5 | 358.3 | 385.7 | 423.7 | < 500 ms: met (p95) |
| scenarios_list | 22.7 | 18.0 | 22.4 | 24.2 |  |
| audit_pit | 210.5 | 211.6 | 243.6 | 258.4 |  |
| release_diff | 21.9 | 18.0 | 20.6 | 22.7 | < 500 ms: met (p95) |
| quality_summary | 105.1 | 101.2 | 105.1 | 106.9 |  |
| quality_quarantine | 28.3 | 21.7 | 24.9 | 30.3 |  |
| lineage | 29.9 | 17.9 | 22.1 | 25.3 |  |
| lineage_blast_radius | 134.3 | 132.1 | 137.4 | 144.6 | < 500 ms: met (p95) |
| lineage_explain | 43.4 | 34.4 | 41.2 | 67.5 |  |
| benchmarks | 7.6 | 5.1 | 6.7 | 39.6 |  |

Memory of the API process: 239 MiB idle, peak 454 MiB. After each round of 200 requests: 292, 292, 320, 321, 319, 319, 322, 326, 294, 327 MiB. Slope over the second half: -1.23 MiB per round (committed -1.16).
