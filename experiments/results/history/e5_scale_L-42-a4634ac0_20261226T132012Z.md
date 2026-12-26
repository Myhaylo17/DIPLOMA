# E5: scale, tier L, L-42-a4634ac0 (Synthetic (calibrated))

Run at 2026-12-26T13:20:12+00:00, commit `ec73808`: `uv run python experiments/e5_scale.py run --tier L --repeats 1`.

Windows-11-10.0.26300-SP0, 16 CPUs, 31,904 MiB RAM; CPU busy before the run 0%. DuckDB: memory_limit 4GB, 4 threads.

| Step | Seconds | Peak RAM, MiB | Peak committed, MiB | Peak spill, MiB |
|---|---|---|---|---|
| generate | 95.7 | 2,450 | 3,408 | 0 |
| verify_raw | 101.7 | 4,335 | 4,878 | 9,136 |
| etl (median of 1; memory: largest) | 1,795.6 | 4,690 | 5,284 | 32,150 |
| verify | 370.3 | 4,362 | 4,905 | 12,294 |

ETL seconds by step (first run): bronze 96.2, scd2 0.3, dq_silver 374.5, gold 956.5, silver_export 90.1, hash 275.6, publish 2.0. Gold in 105 batches of vehicles.
Raw bookings 61,554,738, rejected 1,792,857, silver 59,761,881, gold cells 10,800. Same content hash in all runs: True (`5028271864b2bcae`).
Size on disk, MiB: raw 945, bronze 3,544, silver 1,401, gold 2,114.
Checks of the raw data (V1-V11): pass. Checks against the ground truth: pass.
- E1 pass: DQ recall and precision against defects.parquet (rule must match): recall 1.0000 (1792857/1792857), precision 1.0000 (1792857/1792857); R01: tp=358571 fn=0 fp=0, R02: tp=179286 fn=0 fp=0, R03: tp=448214 fn=0 fp=0, R04: tp=179286 fn=0 fp=0, R05: tp=179286 fn=0 fp=0, R06: tp=179286 fn=0 fp=0, R07: tp=268928 fn=0 fp=0
- E2 pass: silver bookings equal bookings_clean: 59761881 silver vs 59761881 clean rows; 0 extra, 0 missing; content hash 125fffb36cdf vs 125fffb36cdf
- E3 pass: dim_tariffs equals tariff_versions_true: 2868 vs 2868 versions; 0 extra, 0 missing
- E3 pass: dim_cost_rules equals cost_versions_true: 1200 vs 1200 versions; 0 extra, 0 missing
- E3 pass: dim_fleet equals fleet_versions_true: 305703 vs 305703 versions; 0 extra, 0 missing
- E4 pass: R08 warnings against planted price overrides: recall 1.0000 (298075/298075), precision 1.0000 (298075/298075)
- E5 pass: revenue reconciles: vehicle_days is not stored (tier L); checked before publishing
- E6 pass: gold vs noise-free expected_gold (reported): 10800 matching cells (10800 gold, 10800 expected); revenue 350167617383.50 vs 353418887396.73 (-0.92%); utilisation 0.6438 vs 0.6500; R09 alerts 1321, of which 859 on the 1153 expected negative-margin cells

Decomposition of profit in process (300 segments): median 24.3 ms, p95 26.9 ms; relative residual 3.7e-17.

## API, 100 warm requests per endpoint

| Endpoint | Cold ms | p50 ms | p95 ms | Max ms | Target |
|---|---|---|---|---|---|
| whatif_simulate | 640.7 | 245.4 | 271.6 | 284.0 | < 300 ms: met (p95) |
| health | 24.2 | 17.6 | 25.5 | 26.4 |  |
| meta_schema | 17.4 | 19.7 | 21.6 | 23.3 |  |
| overview | 53.7 | 51.6 | 56.8 | 64.2 |  |
| decomposition | 51.9 | 52.7 | 87.4 | 93.2 | < 500 ms: met (p95) |
| decomposition_daily_range | 53.6 | 57.9 | 92.5 | 99.2 |  |
| decomposition_compare | 76.9 | 69.6 | 73.5 | 75.9 |  |
| decomposition_bridge | 691.2 | 717.2 | 741.9 | 766.6 | < 500 ms: NOT met (p95) |
| decomposition_concentration | 110.6 | 78.1 | 110.2 | 123.7 | < 500 ms: met (p95) |
| whatif_surface | 100.9 | 126.1 | 144.3 | 166.7 | < 300 ms: met (p95) |
| whatif_backtest | 1010.0 | 1052.9 | 1100.2 | 1321.2 | < 500 ms: NOT met (p95) |
| scenarios_list | 24.1 | 18.6 | 24.6 | 29.6 |  |
| audit_pit | 1381.2 | 1463.4 | 1522.9 | 1569.7 |  |
| release_diff | 365.8 | 319.2 | 359.9 | 378.1 | < 500 ms: met (p95) |
| quality_summary | 401.1 | 382.2 | 406.0 | 417.3 |  |
| quality_quarantine | 43.6 | 23.2 | 32.5 | 45.7 |  |
| lineage | 31.4 | 18.3 | 19.7 | 20.1 |  |
| lineage_blast_radius | 502.1 | 505.3 | 530.4 | 538.6 | < 500 ms: NOT met (p95) |
| lineage_explain | 73.9 | 53.9 | 89.0 | 102.7 |  |
| benchmarks | 10.2 | 5.1 | 6.2 | 36.4 |  |

Memory of the API process: 239 MiB idle, peak 849 MiB. After each round of 200 requests: 329, 530, 332, 327, 327, 328, 542, 328, 526, 328 MiB. Slope over the second half: -1.64 MiB per round (committed -0.24).
