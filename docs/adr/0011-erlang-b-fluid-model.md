# ADR-0011: Erlang-B blocking in the fluid model

- Status: accepted
- Date: 2026-12-22

## Context
The generator prompt solves the demand scale with a hard cap on utilisation (`U_cap = 0.92`): expected starts are `min(demand, cap)`. The simulation loses a request when no vehicle of its segment is free. With a hard cap the fluid model overstated blocking at small scale, and tier T realised a utilisation of 0.57 against the target 0.65 (check V7 failed).

## Decision
- Expected starts per segment and day are `demand x (1 - B(n, a))`. `n` is the number of available vehicles (continuous), `a = demand x mean_days` the offered load in vehicle-days per day, `B` the Erlang-B formula in its incomplete-gamma form.
- The loss system is insensitive to the shape of the duration distribution, and a vehicle cycles in whole days in the simulation (it can start again on its return day), so `mean_days` and not the rented hours is the holding time.
- `u_cap` is removed from the configuration.

## Consequences
- Positive: tier S matches the simulation within 0.3% in completed rentals; tier M within 2.3% of target.
- Negative: tier T (about 4 vehicles per segment) still realises 4-5% more rentals than expected and a utilisation 0.02-0.04 above target (A-008). The T tolerances (10%, 0.05) hold for the seeds tested.
- Deviation from the generator prompt, recorded here and in `docs/assumptions.md`.

## Rejected alternatives
- Keep the hard cap and tune per tier: hides the model error.
- Simulate the fluid model by Monte Carlo: slower and noisy, and the solver needs a deterministic function.
