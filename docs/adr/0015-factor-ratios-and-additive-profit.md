# ADR-0015: Factors as ratios of measures, additive profit, period routing

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0003, ADR-0007

## Context
KB §1.1 asks for one core that decomposes any "sum over segments of a product of factors", with the domain declared in YAML. KB §4.1 defines revenue as `A · U · S_i · P_i` and profit as revenue minus variable and fixed costs. Profit can be negative or change sign (R09, G6), so it has no logarithm. The API takes `period_from` / `period_to` (KB §5); gold has complete months (`gold_kpi_agg`) and days (`gold_kpi_daily`).

## Decision
- **Factors are ratios of additive measures.** A factor is `numerator / denominator`, each term a measure summed within the segment or over all segments of the period (`registry.yaml`). The profile lists the factor chain of each metric (KB §1.1). At load the chain must telescope to the metric's measure (each `(measure, scope)` term has net power 0 except the target measure at segment scope); at run time the factors must reproduce the measure per segment. `x / 0` is never divided: a segment with fleet but no rentals has `S_i = 0`, and its undefined `P_i`, `c_i` take the segment's value from the other period (0 if undefined in both), so in delta mode an entering segment's revenue goes to `S_i`, not to price (reviewer, Phase 3). The same holds for `S_i` when a whole period has no rentals: the shares are undefined, take the values of the other period, and the change belongs to the total factor (Phase 7 audit, H3).
- **Profit is a signed sum of non-negative product metrics.** `profit = revenue − variable_costs − fixed_costs` with `variable_costs = A · U · S_i · c_i` and `fixed_costs = A · a_i · f_i`. Each component gets its own LMDI; the profit effect of a factor is the signed sum of its component effects, so the residual is zero whatever the sign of profit. Factors with the same id are summed (`capacity`); `demand_mix` (S_i, rented days) and `fleet_mix` (a_i, available days) are different ids and stay apart in the output.
- **Delta mode is made exact.** After replacing zeros by δ = 1e-10, a substituted segment's effects are scaled by `dV_i / dV_i'`. Without the scaling the residual is the substitution itself, of order δ divided by the smallest non-zero factor level, which exceeds the 1e-9 target when a factor is near 1e-3; with it, E3 measured at most 1.5e-15 of the scale over 10,000 scenarios.
- **Period routing.** Periods are half-open business-date ranges. If both periods are whole months they are read from the monthly table, otherwise from the daily table; the monthly table is the sum of the daily one, so a whole-month range gives the same sums from either (tested). Periods of different length are allowed: `A` counts days, so the difference is part of the capacity effect, and the result carries the notice `period_length_mismatch`.
- SQL is generated from the profile: identifiers come from the profile allow-list and are quoted, values are bound (`list_contains($f_dim, column)` for filters), and every query renders with its parameters for the Explain drawer.

## Consequences
- Positive: a second domain (hotel: `N · S_i · P_i`) needs a profile only (tested with a fixture profile); profit is decomposed without logarithms; the waterfall can show demand structure and fleet structure separately.
- Negative: profit has seven factor bars instead of four; `capacity` in profit is the net of three component effects, which the UI must explain.

## Rejected alternatives
- LMDI on profit directly: undefined for negative or sign-changing profit.
- A single "mix" factor for profit: hides whether demand or fleet structure moved.
- Rejecting periods of different length: KB §4.1 allows it when `A` includes days.
