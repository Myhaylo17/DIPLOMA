# E5: tiers side by side (Synthetic, calibrated)

Run at 2026-12-26T13:20:13+00:00, commit `ec73808`: `uv run python experiments/e5_scale.py table`.

API times are p50 / p95 in ms over real HTTP.

| Tier | Raw bookings | ETL, s | ETL peak RAM, MiB | Spill, MiB | Verified | decomposition | decomposition_bridge | whatif_simulate | whatif_backtest | Slowest endpoint | Targets missed | API peak RAM, MiB | Growth, MiB/round |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S | 249,849 | 3.6 | 714 | 0 | yes | 24 / 28 | 127 / 136 | 56 / 60 | 113 / 121 | decomposition_bridge 127 / 136 | none | 339 | +1.04 |
| M | 6,159,103 | 110.4 | 4,192 | 3,245 | yes | 34 / 42 | 303 / 322 | 111 / 115 | 358 / 386 | whatif_backtest 358 / 386 | none | 454 | -1.23 |
| L | 61,554,738 | 1,795.6 | 4,690 | 32,150 | yes | 53 / 87 | 717 / 742 | 245 / 272 | 1053 / 1100 | audit_pit 1463 / 1523 | decomposition_bridge, whatif_backtest, lineage_blast_radius | 849 | -1.64 |
