# E5: scale, tier S, S-42-92bad0d5 (Synthetic (calibrated))

Run at 2026-12-26T12:22:40+00:00, commit `ec73808`: `uv run python experiments/e5_scale.py run --tier S --repeats 5`.

Windows-11-10.0.26300-SP0, 16 CPUs, 31,904 MiB RAM; CPU busy before the run 2%. DuckDB: memory_limit 4GB, 4 threads.

| Step | Seconds | Peak RAM, MiB | Peak committed, MiB | Peak spill, MiB |
|---|---|---|---|---|
| generate | 3.4 | 232 | 1,173 | 0 |
| verify_raw | 0.7 | 225 | 838 | 0 |
| etl (median of 5; memory: largest) | 3.6 | 714 | 1,254 | 0 |
| verify | 0.9 | 249 | 711 | 0 |

ETL seconds by step (first run): bronze 0.7, scd2 0.1, dq_silver 0.6, gold 1.0, silver_export 0.5, hash 0.5, publish 0.1. Gold in 1 batches of vehicles.
Raw bookings 249,849, rejected 7,278, silver 242,571, gold cells 1,620. Same content hash in all runs: True (`cc6e01ce63bbe38a`).
Size on disk, MiB: raw 7, bronze 20, silver 13, gold 14.
Checks of the raw data (V1-V11): pass. Checks against the ground truth: pass.
- E1 pass: DQ recall and precision against defects.parquet (rule must match): recall 1.0000 (7278/7278), precision 1.0000 (7278/7278); R01: tp=1455 fn=0 fp=0, R02: tp=728 fn=0 fp=0, R03: tp=1819 fn=0 fp=0, R04: tp=728 fn=0 fp=0, R05: tp=728 fn=0 fp=0, R06: tp=728 fn=0 fp=0, R07: tp=1092 fn=0 fp=0
- E2 pass: silver bookings equal bookings_clean: 242571 silver vs 242571 clean rows; 0 extra, 0 missing; content hash 16538d6490a9 vs 16538d6490a9
- E3 pass: dim_tariffs equals tariff_versions_true: 431 vs 431 versions; 0 extra, 0 missing
- E3 pass: dim_cost_rules equals cost_versions_true: 180 vs 180 versions; 0 extra, 0 missing
- E3 pass: dim_fleet equals fleet_versions_true: 1229 vs 1229 versions; 0 extra, 0 missing
- E4 pass: R08 warnings against planted price overrides: recall 1.0000 (1255/1255), precision 1.0000 (1255/1255)
- E5 pass: sum(prorated_revenue) equals completed-booking revenue within 0.01: prorated 1404801157.92 vs completed 1404801157.92, difference 0.00
- E6 pass: gold vs noise-free expected_gold (reported): 1620 matching cells (1620 gold, 1620 expected); revenue 1400812065.81 vs 1395285808.93 (+0.40%); utilisation 0.6504 vs 0.6500; R09 alerts 320, of which 178 on the 230 expected negative-margin cells

Decomposition of profit in process (45 segments): median 6.1 ms, p95 6.7 ms; relative residual 1.8e-17.

## API, 100 warm requests per endpoint

| Endpoint | Cold ms | p50 ms | p95 ms | Max ms | Target |
|---|---|---|---|---|---|
| whatif_simulate | 97.2 | 55.7 | 60.4 | 62.0 | < 300 ms: met (p95) |
| health | 21.7 | 16.4 | 20.7 | 22.4 |  |
| meta_schema | 16.7 | 17.7 | 20.3 | 21.5 |  |
| overview | 40.9 | 29.0 | 32.7 | 34.9 |  |
| decomposition | 31.6 | 24.1 | 27.8 | 30.3 | < 500 ms: met (p95) |
| decomposition_daily_range | 28.0 | 24.8 | 27.8 | 29.7 |  |
| decomposition_compare | 44.3 | 41.9 | 45.0 | 48.6 |  |
| decomposition_bridge | 131.6 | 127.1 | 135.7 | 157.8 | < 500 ms: met (p95) |
| decomposition_concentration | 31.8 | 27.7 | 30.9 | 62.1 | < 500 ms: met (p95) |
| whatif_surface | 34.1 | 37.1 | 41.8 | 74.0 | < 300 ms: met (p95) |
| whatif_backtest | 116.6 | 113.5 | 121.0 | 129.8 | < 500 ms: met (p95) |
| scenarios_list | 20.3 | 16.3 | 18.8 | 21.8 |  |
| audit_pit | 54.4 | 52.3 | 62.6 | 94.8 |  |
| release_diff | 18.7 | 16.7 | 19.2 | 22.8 | < 500 ms: met (p95) |
| quality_summary | 30.6 | 26.3 | 31.5 | 33.3 |  |
| quality_quarantine | 22.4 | 18.6 | 21.7 | 22.7 |  |
| lineage | 28.9 | 16.5 | 18.6 | 20.8 |  |
| lineage_blast_radius | 37.1 | 31.5 | 35.5 | 69.4 | < 500 ms: met (p95) |
| lineage_explain | 30.3 | 25.9 | 30.0 | 63.7 |  |
| benchmarks | 12.0 | 5.0 | 5.6 | 38.6 |  |

Memory of the API process: 241 MiB idle, peak 339 MiB. After each round of 200 requests: 278, 279, 280, 283, 283, 282, 284, 276, 283, 288 MiB. Slope over the second half: +1.04 MiB per round (committed +0.36).
