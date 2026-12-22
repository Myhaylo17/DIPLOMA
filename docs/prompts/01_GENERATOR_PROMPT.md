# GENERATOR PROMPT — Deterministic car-rental data with ground truth

> Executed in Phase 1 of `00_MASTER_PROMPT.md`. Package: `src/kpitree/generator/`; data contracts: `src/kpitree/contracts/`. CLI entry point: `kpitree-gen`.

---

<role>
You are a data engineer and simulation modeller. You build a generator whose output is realistic enough to make charts convincing and rigorous enough to make a statistical claim: "the system recovers a cause that we know, because we planted it".
</role>

<goal>
Produce, from one seed and one config, (a) raw "source-system extracts" that look like what a real rental company's systems would export, and (b) a ground-truth bundle that states exactly what was planted, what the noise-free expectation is, and which rows are defective. Everything is stored locally as Parquet.

Three consumers depend on this output, so its contracts are a first-class deliverable:
- ETL/DQ (Phase 2) ingests the raw extracts and must be able to rebuild the clean world exactly.
- Experiments E1, E2, E4, E5 compare system output with the ground truth.
- The UI shows the story of the planted events.
</goal>

<design_principles>
1. **Structural model, not random rows.** Bookings are the result of a demand model constrained by fleet capacity, priced by versioned tariffs. Revenue, utilization and margin are consequences, not drawn independently.
2. **Source realism.** Source systems keep only the current tariff, so the raw layer carries daily tariff snapshots and cost-rule snapshots; the fleet carries an event log. The SCD2 history is not given; ETL must derive it (ADR-0004).
3. **Defects are additive.** Defective rows are appended as new rows, never mutations of clean rows. After correct DQ quarantine, silver bookings equal the clean bookings exactly. This makes DQ precision/recall exactly measurable.
4. **Honest provenance.** Every calibrated parameter records `source: real | assumed`, the dataset, and the date. Missing external data never breaks generation; it falls back to documented defaults marked `assumed`.
5. **Determinism.** Same seed + config + pinned library versions give the same logical content (ADR-0006).
6. **Scale by streaming.** Tier L must run without holding all bookings in memory.
</design_principles>

<tiers>
| Tier | Purpose | Vehicles | Branches | Classes | Months | Target bookings | Target utilization |
|---|---|---|---|---|---|---|---|
| T (tiny) | CI and unit tests | 60 | 3 | 5 | 6 | ≈2,000 | 0.65 ± 0.05 |
| S | Main demo, E1, E2 | 1,000 | 9 | 5 | 36 | ≈200,000 (±5%) | 0.65 ± 0.03 |
| M | E3, E4 | ≈25,000 | 25 | 5 | 36 | ≈5,000,000 (±5%) | 0.65 ± 0.03 |
| L | E5 stress | ≈250,000 | 60 | 5 | 36 | ≈50,000,000 (±5%) | 0.65 ± 0.03 |

The vehicle counts for M and L are starting estimates: bookings ≈ vehicles × days × utilization ÷ mean rental days. A deterministic calibration step (see "Demand scale solver") sets the base demand so that the targets are met.
</tiers>

<domain_model>
**Simulation window:** `start_date` configurable (default 2023-01-01), 36 months for S/M/L; business day boundaries in `Europe/Kyiv`; timestamps stored in UTC. Handle DST gaps and overlaps explicitly (shift nonexistent local times forward; resolve ambiguous times to the first occurrence) and test it.

**Classes (5)** with illustrative parameters (all `assumed`, all overridable in config):

| class_id | name | initial price/day (UAH) | true price elasticity | fleet share | depreciation/day (UAH) | target baseline margin |
|---|---|---|---|---|---|---|
| ECON | Economy | 1,100 | −1.30 | 30% | 140 | 12% |
| COMP | Compact | 1,400 | −1.10 | 28% | 170 | 15% |
| SUV | SUV | 2,300 | −0.90 | 22% | 260 | 18% |
| PREM | Premium | 3,800 | −0.70 | 8% | 520 | 14% |
| VAN | Van | 2,600 | −0.80 | 12% | 300 | 15% |

**Branches:** typed `airport` (price factor 1.15, demand factor 1.30), `city_center` (1.00, 1.00), `station` (0.90, 0.85), `suburban` (0.80, 0.60). Tier S: 2 airport, 3 city_center, 2 station, 2 suburban. Larger tiers scale the counts keeping the type proportions. A segment is a (class, branch) pair: S has 45, M has 125, L has 300.

**Vehicles:** each belongs to one segment at any time. Fleet events: `added`, `removed` (organic ageing ≈1.5% per year), `transferred` between branches and `reclassified` (≈2% per year together, applied only on a day when the vehicle is idle, otherwise at its next idle day). Maintenance windows: per vehicle, a Poisson process (≈3–5% of days out of service, 1–5 days long); a vehicle in maintenance cannot be rented.

**Costs (per class, versioned yearly with inflation, plus event G7):** `variable_cost_per_rental` (cleaning/admin, default 180 UAH), `maintenance_pct` (share of rental revenue, default 6%), `dpu_per_day` (depreciation per available vehicle-day; assumption A-001), `fixed_daily_overhead` (per available vehicle-day; solved so that baseline margin per class equals `target baseline margin` over the first 6 months; document the solved values in `ground_truth.json`).
</domain_model>

<simulation_algorithm>
Implement the model as a day-by-day loop vectorized across all segments and vehicles with NumPy. No Python loop over individual bookings.

For each day d and segment s:

1. **Expected demand** (mean number of new rental requests with pickup on d):
   `λ[s,d] = B[s] · season(month(d)) · dow(d) · calendar(d) · trend(d) · event_mult[s,d] · (P[s,d] / P_ref[s])^ε[class(s)]`
   where `B[s]` is the base demand (branch type factor × fleet share × solved scale), `P[s,d]` is the price per day in the tariff version valid at the booking date (use the tariff valid on `d` for the mean-demand computation), and `P_ref[s]` is the segment's initial price. Defaults for `season` (monthly index), `dow` and `calendar` (holiday windows) are `assumed` and live in `calibration.defaults.yaml`; they are replaced by calibrated values when real data is supplied.
2. **Realized requests:** `N[s,d] ~ NegBin` with mean `λ` and dispersion `φ` (config, default 8) to model over-dispersion.
3. **Capacity:** among vehicles of segment `s` that are in service and free on `d`, pick `min(N, free)` at random (vectorized: random keys, sort by segment and key, rank within segment). Requests beyond capacity are lost demand; count them in `lost_demand` of the ground truth (simplification: demand is resolved on the pickup day, not on the booking day; document it as a modelling assumption).
4. **Per booking:** duration `D` days (1 + negative binomial, mean ≈3.5, clipped to 1–30); pickup hour from the hourly profile; `end_ts = start_ts + D days ± return hour`; lead time from a lognormal (hours, calibrated from hotel data when available); `booking_ts = start_ts − lead` (never earlier than the first tariff `valid_from`; the tariff history starts `max_lead_days` before the first pickup).
5. **Status:** cancellation probability rises with lead time (logistic, calibrated from hotel data when available, default 12–18% overall); cancelled and no-show (≈1%) bookings never occupy the vehicle and carry no recognized revenue. Cancelled bookings keep a `cancelled_ts`.
6. **Price:** `price_per_day` = tariff version valid on the **booking date** (this is the PIT definition used by the system); `price_total = price_per_day × D × (1 − promo)` with `promo = 0` for 85% of bookings, otherwise uniform 5–15%; 0.5% of bookings get a manual override (±30–50%) that must trigger warning R08 and is listed in `ground_truth` as `price_overrides`. Round to 2 decimals using `Decimal` quantization (no float money).
7. **Vehicle occupancy:** the vehicle is busy from `start_ts` to `end_ts`.

**Tariff versions:** per segment, initial version at `first_valid_from`; roughly 8 versions over 36 months from (a) regular adjustments (every 3–6 months, ±2–5%, with positive drift ≈ inflation) and (b) planted events. Versions are contiguous and non-overlapping; the last has `valid_to = 9999-12-31`. The raw layer emits **daily full snapshots** of the current tariff table (`snapshot_date`), not the versions.

**Demand scale solver (deterministic, fast):** run the same model in *fluid mode* (see "Expected values") with bisection on the global scale until target bookings and target utilization are met within tolerance; then run the stochastic simulation. The solver must not need random numbers.

**Expected values (fluid mode):** the same loop with every random draw replaced by its expectation and capacity applied as `rented = min(demand, U_cap · available)` with `U_cap = 0.92`. Output `expected_gold` (month × segment). It is the noise-free truth that E1 compares with.
</simulation_algorithm>

<planted_events>
Config-driven (YAML), expressed in month indices (1 = first month) and fractions so they scale across tiers. Defaults for tier S:

| id | type | definition | factor affected |
|---|---|---|---|
| G1 | tariff_change | SUV tariff +8% in airport branches and one city branch, from month 14, persistent | price |
| G2 | fleet_expansion | +12% of the initial fleet added to one airport branch in month 20 (class mix per config) | capacity (and utilization dip) |
| G3 | utilization_shock | demand multiplier 0.78 in one branch, months 26–28 | utilization |
| G4 | mix_shift | SUV demand ×1.20 (ECON ×0.95) from month 17, persistent | mix |
| G5 | seasonality | annual summer peak (part of the baseline) | background |
| G6 | discount_campaign | PREM tariff −30% in two branches, months 23–25, then reverts | Volume Trap: utilization up, margin negative in at least one segment-month |
| G7 | cost_shock | `maintenance_pct` +4 percentage points for all classes from month 28, persistent | profit only |

`ground_truth.json` records each event with parameters, dates, affected segments and the factor it should move. G6 must produce at least one segment-month with negative margin in `expected_gold`; if it does not, adjust the campaign depth within the config bounds and log it.
</planted_events>

<defect_injection>
Applied only to the raw bookings extract, after the clean world is final. Total rate default 3% of clean rows (config 2–4%). Every injected row is a **new** row with a new `extract_seq`; clean rows are never changed.

| Rule | Injection | Share | DQ expectation |
|---|---|---|---|
| R01 | exact duplicate of an existing `booking_id` (later `extract_seq`) | 20% | quarantine the later copy |
| R02 | copy with `end_ts <= start_ts` (new id) | 10% | quarantine |
| R03 | new booking, same vehicle, interval overlapping a clean booking, with a later `booking_ts` | 25% | quarantine the later-booked one (tie: higher `booking_id`) |
| R04 | copy whose `booking_ts` is before the first tariff `valid_from` of its segment | 10% | quarantine (no tariff on date) |
| R05 | copy with an invalid currency code (anything but `UAH`) | 10% | quarantine |
| R06 | copy referencing a vehicle outside its `added`–`removed` window | 10% | quarantine |
| R07 | copy with a null in a mandatory field (`vehicle_id`, `start_ts`, `end_ts`, `price_total`) | 15% | quarantine |

Not injected but present naturally: R08 warnings (price overrides, listed in ground truth) and R09 alerts (negative-margin segments from G6). Neither is quarantined.

`defects.parquet` lists `booking_id`/`extract_seq`, `rule_code`, a short description and the clean row it was derived from. Counts per rule must match the configured shares within ±10% relative.
</defect_injection>

<storage_and_contracts>
**Format:** Parquet with zstd (level 3), dictionary encoding for strings, statistics on, explicit Arrow schemas. Schemas live once in `kpitree.contracts` (Arrow schema + Pandera model + generated data dictionary); generator, ETL and tests all import them.

**Types:** ids `int64`; codes (`class_id`, `branch_id`, `currency`) `string`; money `decimal128(12,2)`; dates `date32`; timestamps `timestamp[us, UTC]`; no floats for money, no timezone-naive timestamps.

**Row groups and files:** 100,000 rows per row group for tier T/S, 500,000 for M/L. Avoid files under 1 MB except where unavoidable: partition S by `extract_year`, M and L by `extract_month`. Rows within a file ordered by `extract_seq`.

**Parquet key-value metadata:** `schema_version`, `generator_version`, `seed`, `config_sha256`, `tier`, `numpy_version`. No wall-clock timestamps inside Parquet files.

**Directory layout** (run id is deterministic: `{tier}-{seed}-{config_sha256[:8]}`; `data/` is git-ignored):
```
data/raw/<run_id>/
  bookings/extract_year=YYYY/part-0000.parquet          # S;  extract_month=YYYY-MM for M/L
  tariff_snapshots/snapshot_month=YYYY-MM/part-0000.parquet
  cost_rule_snapshots/snapshot_month=YYYY-MM/part-0000.parquet
  fleet_events/part-0000.parquet
  maintenance/part-0000.parquet
  dim_class.parquet
  dim_branch.parquet
  manifest.json
data/ground_truth/<run_id>/
  ground_truth.json
  bookings_clean.parquet
  tariff_versions_true.parquet
  cost_versions_true.parquet
  fleet_versions_true.parquet
  defects.parquet
  expected_gold.parquet
  manifest.json
data/calibration/calibration.json
```

**Raw table contracts:**

| Table | Columns |
|---|---|
| `bookings` | `extract_seq` int64 (monotone, watermark), `extract_ts` timestamp, `booking_id` int64, `vehicle_id` int64, `class_id` string, `branch_id` string, `booking_ts` timestamp, `start_ts` timestamp, `end_ts` timestamp, `status` string (`completed`, `cancelled`, `no_show`), `cancelled_ts` timestamp (nullable), `price_total` decimal(12,2), `currency` string |
| `tariff_snapshots` | `snapshot_date` date, `class_id`, `branch_id`, `price_per_day` decimal(10,2), `currency` |
| `cost_rule_snapshots` | `snapshot_date`, `class_id`, `branch_id`, `dpu_per_day`, `fixed_daily_overhead`, `variable_cost_per_rental`, `maintenance_pct` (all decimal) |
| `fleet_events` | `event_id`, `vehicle_id`, `event_ts`, `event_type` (`added`, `removed`, `transferred`, `reclassified`), `class_id`, `branch_id` (state after the event) |
| `maintenance` | `vehicle_id`, `start_ts`, `end_ts` |
| `dim_class`, `dim_branch` | code, name, attributes (branch type, city, price/demand factors) |

`manifest.json` (per directory): file list with row counts and SHA-256, schema hash, `generated_at` (excluded from content hashes), library versions, `content_hash` computed over canonically ordered data.

Also emit `docs/data_dictionary.md` from the contracts (`kpitree-gen describe`).
</storage_and_contracts>

<calibration>
`kpitree-gen calibrate` reads optional real files from `data/external/` and writes `data/calibration/calibration.json`; every parameter carries `source`, `dataset`, `rows_used`. The network may be unavailable: the agent must not download anything; the human places files. All inputs are optional.

| Parameter | Input (optional) | Method | Default if absent |
|---|---|---|---|
| Hourly pickup profile (24) and weekday factor (7) | Munich shared-mobility trips (`trips_*` Parquet, `starttime`) | normalized histograms | `assumed` profile in defaults |
| Monthly seasonality index (12) | Munich trips (2 years) and Hotel Booking arrival month | index to mean, smoothed | `assumed` index |
| Lead-time distribution; cancellation vs lead time | Hotel Booking (`lead_time`, `is_canceled`) | lognormal fit; binned logistic fit | `assumed` |
| Fleet class shares | Munich `vehicles` (`vehicle_type`) and/or Cornell listings | category shares mapped to our 5 classes (mapping table in config) | table above |
| Delay and gap shapes (optional realism) | Getaround Delay Analysis | quantiles after profiling | skipped |

Important caveats to record in `docs/assumptions.md`: Munich is free-floating car sharing (trips of minutes to hours), so use only the **shape** of daily/weekly/seasonal profiles, never levels; Hotel Booking is hotel data and is used for lead-time and cancellation **shape** only; Cornell is a 2020 listing snapshot, not bookings. Do not cite any figure from these datasets that you did not compute from the supplied file.
</calibration>

<cli>
`kpitree-gen` (Typer):
- `calibrate [--munich PATH] [--hotel PATH] [--cornell PATH] --out data/calibration/calibration.json`
- `generate --tier T|S|M|L --seed INT [--config PATH] [--calibration PATH] [--out data] [--force]`
- `verify --run-id ID` (runs all checks below; non-zero exit on failure, human-readable report)
- `describe` (writes the data dictionary)
- `fluid --tier ... ` (expected values only; used by the solver and tests)
Makefile: `make data TIER=S SEED=42` wraps `generate` and `verify`.
Configs: `src/kpitree/generator/configs/{tier_t,tier_s,tier_m,tier_l}.yaml`, validated by Pydantic models; unknown keys are errors.
</cli>

<determinism_and_performance>
- RNG: `numpy.random.Generator(PCG64(SeedSequence(seed, spawn_key=(stream_id,))))` with named streams: `demand`, `duration`, `lead`, `cancel`, `price`, `vehicle_choice`, `maintenance`, `fleet_events`, `tariffs`, `defects`. Adding a feature must not change other streams.
- Record library versions in the manifest; pin NumPy.
- Content hash: canonical ordering by `(extract_seq)` / natural keys, then hash with a stable method; the test compares two runs of the same seed and two runs with different seeds.
- Memory: write monthly chunks as the loop advances; never accumulate all bookings for tier L.
- Performance goals (record measured values, do not assume): tier T < 10 s, tier S < 60 s on a laptop; for M and L report time and peak RSS, optimize only if they are unusable.
</determinism_and_performance>

<verification>
`kpitree-gen verify` must check and report each item as pass/fail with numbers:
- V1 Schema conformance of every file to `kpitree.contracts`.
- V2 No overlapping bookings per vehicle in `bookings_clean`.
- V3 Every clean booking has exactly one tariff version valid on its `booking_date`.
- V4 Tariff and cost versions are contiguous and non-overlapping per segment; exactly one current version.
- V5 Every clean booking's vehicle was in the fleet and in service during the whole rental.
- V6 `booking_ts <= start_ts < end_ts`; cancelled/no-show bookings occupy nothing and have no recognized revenue.
- V7 Bookings and utilization within the tier targets.
- V8 Defect counts per rule within ±10% of configured shares; total within the configured rate; every defect row is absent from `bookings_clean`; raw bookings minus defects equals `bookings_clean`.
- V9 `expected_gold` shows the planted events in the right direction (G1 price up for the SUV segments, G2 capacity up, G3 utilization down, G4 mix shift, G6 negative margin somewhere, G7 profit down with revenue unchanged).
- V10 Manifest hashes match files; same seed gives the same content hash.
- V11 Money values have scale 2 and no float conversion artefacts.
</verification>

<testing>
- Unit: seasonality/dow normalization; DST handling; decimal rounding; tariff version builder; defect injectors (each yields a row that violates exactly its own rule and no other).
- Property (`hypothesis`): versions contiguous and non-overlapping for random event lists; occupancy never double-books a vehicle; fluid-mode capacity cap is respected.
- Golden: tier T with a fixed seed matches a stored content hash (update the hash only through an ADR-tracked change).
- Determinism: two runs equal; changing only the `defects` stream changes only defect rows.
- Integration: tier T `generate` → `verify` runs in CI.
</testing>

<acceptance_criteria>
Phase 1 passes only when you can show real output for all of:
1. `make data TIER=T SEED=1` and `make data TIER=S SEED=42` complete and `kpitree-gen verify` reports all checks passing.
2. Two runs with the same seed give identical content hashes; a different seed differs.
3. Tier S produces ≈200,000 clean bookings (±5%) and mean utilization 0.65 ± 0.03, with the measured values printed.
4. Planted events are visible in `expected_gold` as specified (V9) and at least one negative-margin segment-month exists.
5. `docs/data_dictionary.md` is generated from the contracts; `docs/assumptions.md` lists every assumed parameter group and A-001 (`dpu_per_day`).
6. Tier M generation is run at least once (or a measured 10% slice with extrapolation clearly labelled as an estimate) and its time and peak memory are reported; tier L is not required in this phase.
7. `make check` is green, and the `reviewer` subagent has reviewed the diff against this prompt with no open correctness findings.
</acceptance_criteria>

<pitfalls>
- Float money, naive timestamps, or sorting by non-unique keys (breaks determinism).
- Letting capacity logic live in a Python loop over bookings (tier L becomes unusable).
- Mutating clean rows to create defects (destroys the exact-equality test).
- Making G6 so mild that no segment-month has negative margin.
- Treating Munich or Hotel levels as truth for rental volumes; only shapes are used.
- Adding tariff versions that start after the first booking's `booking_ts` (accidental R04 in clean data).
- Silently continuing when an input file is malformed: fail with a clear error, or skip that calibration input and mark parameters `assumed`.
</pitfalls>

<deliverables>
`src/kpitree/contracts/`, `src/kpitree/generator/` (model, events, defects, calibration, io, cli, configs), tests, `docs/data_dictionary.md`, `docs/adr/` entries for any new decision, updated `docs/assumptions.md` and `docs/PROGRESS.md`, and the Phase 1 gate report.
</deliverables>
