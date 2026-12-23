# ADR-0006: Determinism and random streams

- Status: accepted
- Date: 2026-12-22

## Context
Data, experiments and Monte Carlo results must be reproducible (master prompt non-negotiable 3). Scenario Monte Carlo must not flicker when sliders move (KB §4.3).

## Decision
- NumPy `Generator(PCG64)` seeded from `SeedSequence`, one named stream per concern (e.g. demand, pricing, defects).
- NumPy version is pinned and recorded in the run manifest.
- Equality is tested on content hashes of canonically ordered data, not on file bytes (Parquet metadata may vary).
- Stored expectations of the fluid model (the float columns of `expected_gold`, the expected totals in `ground_truth.json`) are rounded to 6 decimals (amended 2026-12-23, generator 1.0.1). Their last bits depend on the BLAS kernel chosen for the CPU and on the math library of the operating system.
- What-If seed derives from a hash of the lever values.
- No global `np.random` state.

## Consequences
- Positive: adding a new random concern does not shift existing streams.
- Negative: a NumPy upgrade can change outputs; it is a deliberate, recorded change.

## Amendment 2026-12-23: the same hash on every machine
- Observed: `test_golden_content_hashes` failed in all three CI runs on Linux (`f83205e`, `e23101d`, `0ada634`), only for `expected_gold`, and with two different hashes. Reproduced on Windows by selecting another OpenBLAS kernel (`OPENBLAS_CORETYPE=Zen`): `rented_days`, `bookings_count` and `lost_demand` moved by at most 3e-14; money and all other tables were identical.
- The golden hash of `expected_gold` (tier T, seed 1) was recorded again for this reason only. Run ids do not change, because the configuration does not; a run generated earlier stays valid and keeps its own manifest.
- `test_expected_gold_does_not_depend_on_the_last_bits_of_a_float` adds noise of a few units in the last place and expects the same hash.

## Rejected alternatives
- A golden hash per platform, or skipping the test on Linux: hides the noise and still differs between CPUs of one platform.
- Rounding inside `ContentHasher`: two files with different bytes would claim the same content.
- Global `np.random` state: order-dependent, not reproducible across refactors.
