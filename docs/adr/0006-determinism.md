# ADR-0006: Determinism and random streams

- Status: accepted
- Date: 2026-12-22

## Context
Data, experiments and Monte Carlo results must be reproducible (master prompt non-negotiable 3). Scenario Monte Carlo must not flicker when sliders move (KB §4.3).

## Decision
- NumPy `Generator(PCG64)` seeded from `SeedSequence`, one named stream per concern (e.g. demand, pricing, defects).
- NumPy version is pinned and recorded in the run manifest.
- Equality is tested on content hashes of canonically ordered data, not on file bytes (Parquet metadata may vary).
- What-If seed derives from a hash of the lever values.
- No global `np.random` state.

## Consequences
- Positive: adding a new random concern does not shift existing streams.
- Negative: a NumPy upgrade can change outputs; it is a deliberate, recorded change.

## Rejected alternatives
- Global `np.random` state: order-dependent, not reproducible across refactors.
