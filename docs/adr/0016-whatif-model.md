# ADR-0016: What-If model, capacity cap and Monte Carlo structure

- Status: accepted
- Date: 2026-12-22
- Relates to: ADR-0003, ADR-0006, ADR-0007, ADR-0011

## Context
KB §4.3 specifies the What-If: elasticity from a log-log regression with segment and month fixed effects and segment-clustered standard errors; levers for price per class, fleet, operating costs and optionally demand; a utilisation cap `U_cap · A` (default 0.92); 1,000 Monte Carlo draws with the elasticity from `N(eps_hat, SE^2)` plus residual noise; intervals 50 % = [P25, P75], 95 % = [P2.5, P97.5] and a 90 % [P5, P95] dumbbell; `P(Δ > 0)`; a ±10 % tornado; an extrapolation flag; a seed derived from the lever values. Several details are left open: the baseline the levers act on, how the cap treats months that already ran above `U_cap`, which costs move with which lever, the structure of the noise, and what "the historical range of changes" means.

## Decision
- **Elasticity model (as in KB §4.3).** `ln R_sm = alpha_s + gamma_m + eps_c ln P_sm + u_sm`, with `R` the rented days, `P` the revenue per rented day (the decomposition's price factor `P_i`, A-020), `s` the segment (class × branch), `m` the month and `c` the class. OLS with dummy columns, run by statsmodels on NumPy arrays in `engine/elasticity.py`, with cluster-robust covariance by segment. The fit uses every complete month (the profile can set `window_months`) and is cached for each data version and profile (`ModelCache`).
- **Known bias, kept on purpose.** On `S-42-92bad0d5` the 95 % interval covers the truth for ECON, COMP, PREM and VAN, but not for SUV: the estimate is −0.06 against a true −0.90, 4.8 SE away.
  - Cause: the generator's G4 (SUV demand ×1.20, ECON ×0.95 from month 17) comes three months after G1 (SUV price +8 % from month 14). The month effects `gamma_m` are shared by all classes, so a demand shift specific to a class is read as a price response. This is omitted-variable bias of the specified model, not an estimation error.
  - ECON is biased the other way, for the same reason: from −1.17 to −1.59 against −1.30 on the runs below.
  - Consequence for the demo: a SUV price rise looks almost free of volume loss.
- **Alternative measured, not adopted: class × month effects** (`time_effects="group_period"`, a sensitivity check in `experiments/whatif_check.py`). They absorb G4, but each slope is then identified only by price differences between the branches of a class in the same month, so on tier S the estimates shrink towards 0. Truth covered by the 95 % interval, out of 5 classes (`experiments/results/whatif_<run>.json`):

  | run | KB model (month effects) | class × month effects |
  |---|---|---|
  | S-42 (demo) | 4 (SUV out) | 4 (ECON out) |
  | S-1 | 4 (SUV out) | 2 |
  | S-2 | 4 (SUV out) | 3 |
  | S-3 | 3 (SUV, PREM out) | 5 |
  | S-4 | 4 (SUV out) | 3 |
  | M-42 (125 segments) | 3 (SUV, ECON out) | 5 |

  Neither specification is better on every run. The KB model meets the gate on 4 of 5 tier-S seeds and fails it on M-42. Class × month effects meet it on M-42, S-42 and S-3 only. The service keeps the KB model, which the human approved with the SUV explanation; the choice for E4 and larger tiers is a question for the human (A-025).
- **Few clusters.** Each class slope is identified by its 9 segments. On synthetic panels with 10 clusters per group the cluster-robust standard errors are about a fifth too small: the sd of (estimate − truth) / SE is 1.23 and the 95 % coverage is 0.89, over 200 panels (`tests/engine/test_elasticity.py`). The intervals inherit this.
- **Baseline and horizon.** The last 12 complete months, repeated as the same calendar months one year later (seasonal naive, no trend; A-021). With no levers, the baseline reproduces gold exactly: revenue, and profit through the cost split below.
- **Demand, cap and rented days.** For each segment and month, demand is `R0 · n · (1+p)^eps · (1+d)`. Rented days are `min(demand, cap · A0 · (1+f))`, with `cap = max(U_cap, R0/A0)`. The same `cap` applies to the baseline (no levers) and to the scenario, so a month that ran above `U_cap` in the history is not cut back by the model itself; only more demand or less fleet can make the cap bind. Rented days in a cell without rentals stay 0 (the model is multiplicative). The cap is the KB's hard cap, not the generator's Erlang-B loss (ADR-0011): the What-If models a planning rule, the generator models the data.
- **Costs** (all optional in the profile, so a revenue-only profile needs no cost fields).
  - Variable costs are split per cell into `m · revenue` and the rest. `m` is the maintenance share: the rate of the cost-rule version valid on each day, averaged over the month. The rest is charged per rented day (`c = (VC − m · Rev) / R`), so `c` holds no maintenance and nothing is counted twice.
  - Fixed costs are charged per available day.
  - Scenario costs are `(c · R1 + m · Rev1 + o)(1+k) + r · A1 · (1+k)`, where `o` is cost in cells without rentals or fleet, `r` the fixed cost per available day, and `k` the cost lever, which scales every cost (A-023).
  - With no levers the split adds back to the gold costs exactly: tier T to 1e-9 relative, tier S profit 32,250,626.81 against 32,250,626.81 in gold.
- **Monte Carlo.**
  - Elasticities come from a multivariate normal `N(eps_hat, Sigma)` with the full cluster-robust class covariance.
  - Noise is `n = exp(u − sigma²/2)`, `u ~ N(0, sigma²)`, independent per draw, segment and month. `sigma` is the regression's residual standard deviation. Its level is the segment-month, which is the level of the residual; `E[n] = 1`.
  - Independence is an approximation, measured on S-42: lag-1 autocorrelation of the residuals within a segment 0.09, mean correlation between segments in the same month −0.02.
  - Baseline and scenario of a draw share `n` (common random numbers), so `Δ` is exactly 0 without levers, and the noise scales the effect rather than adding a level error to it.
  - Two named streams (elasticity, noise) are spawned from `SeedSequence(seed)`. The seed is the SHA-256 of the profile id, the data version, the number of draws, the elasticity toggle and the per-segment lever values rounded to 1e-9 (ADR-0006). The same scenario therefore gives the same bytes, whichever way its levers are spelled.
- **Outputs.**
  - Medians, the 50 / 90 / 95 % intervals, and `P(Δ > 0)` for both revenue and profit.
  - A monthly fan: the scenario level and Δ per horizon month, with quantiles.
  - Tornado: each lever value (each class, branch, or the global value) at −10 % and +10 %, the others at baseline, at the point estimate without noise. Both the revenue and the profit effect are reported, ranked by the profit spread (by revenue when the profile has no costs).
- **Extrapolation.** For each class, the range of `ln P` net of the segment and month effects is `[low, high]`: the price deviations the slope was estimated from. A price lever value `p` extrapolates when `ln(1+p)` is outside the range of the classes it applies to (A-022). Raw `ln P` is not used because it includes the inflation drift: its within-segment span on S-42 is 0.24–0.43, about ±30 %, against −9.5 % to +10.7 % net for SUV. Demand, fleet and cost levers have no estimated parameter and carry no flag.

## Consequences
- Positive:
  - The gate is met on S-42: 4 of 5 classes covered, byte-identical repeat runs, 36 ms median per simulation with the fit cached (KB target < 300 ms). On M-42 the simulation takes 87 ms (median).
  - Every number is reproducible from the lever values.
  - A revenue-only profile works without schema changes.
- Negative:
  - SUV elasticity is biased towards 0 (and ECON away from 0) by the planted G4 shift; on M-42 and S-3 only 3 of 5 classes are covered.
  - Intervals are conditional on the model (KB §4.3) and somewhat narrow with 9 clusters per class.
  - Seasonal naive has no trend.
  - Per-rental cost is charged per rented day, which assumes a constant mean rental length.

## Rejected alternatives
- Class × month fixed effects as the default: unbiased for G4 and 5/5 on M-42, but attenuated on tier S (2–5 of 5 across seeds); kept as a sensitivity option. (A first probe reported rank deficiency; the cause was duplicated dummy columns in the probe, not the number of clusters.)
- Controlling for the planted events: it uses ground-truth knowledge the system must not have.
- Erlang-B loss in the What-If: KB §4.3 defines a hard cap. The generator's loss model is its own internal matter.
- The cap as `U_cap` only: the model would cut historical months that ran above it, so Δ ≠ 0 without levers.
- Noise persistent per segment (perfectly correlated across months): the measured lag-1 autocorrelation is 0.09.
- Independent noise for baseline and scenario: Δ would carry pure level noise, and a zero scenario would have `P(Δ > 0) ≈ 0.5`.
- Raw `ln P` span as the extrapolation range: it includes the inflation drift and flags too little.
