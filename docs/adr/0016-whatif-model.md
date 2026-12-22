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
  - The SUV estimate is near 0 or positive on every run: −0.061 (S-42), +0.168 (S-1), +0.095 (S-2), −0.004 (S-3), +0.018 (S-4), +0.073 (M-42). Consequence for the demo: a SUV price rise looks free of volume loss, and on most runs it even raises volume.
  - ECON is estimated too elastic on five of the six runs (−1.48 to −1.59 against −1.30; S-1 gives −1.17). This fits the same mechanism: the shared month effects absorb the average of the SUV rise and the ECON fall, which leaves ECON's post-event demand below what its price explains.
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
- **Few clusters.** Each class slope is identified by its 9 segments. With so few clusters per slope, cluster-robust standard errors are known to be too small. On synthetic panels with 10 clusters per group and correct specification, the 95 % intervals cover the truth noticeably less often than 95 %; `tests/engine/test_elasticity.py` bounds the coverage from below at 0.82. The What-If intervals inherit this.
- **Baseline and horizon.** The last 12 complete months, repeated as the same calendar months one year later (seasonal naive, no trend; A-021). With no levers, the baseline reproduces gold exactly: revenue, and profit through the cost split below.
- **Demand, cap and rented days.** For each segment and month, the expected rented days of a scenario are `min(R0 · (1+p)^eps · (1+d), cap · A0 · (1+f))`, with `cap = max(U_cap, R0/A0)`, and a draw multiplies them by the noise `n` (below). The same `cap` applies to the baseline (no levers) and to the scenario. A month that ran above `U_cap` in the history therefore keeps its level, more demand cannot grow it, and less fleet can cut it. Rented days in a cell without rentals stay 0 (the model is multiplicative). The cap is the KB's hard cap, not the generator's Erlang-B loss (ADR-0011): the What-If models a planning rule, the generator models the data.
- **Costs** (all optional in the profile, so a revenue-only profile needs no cost fields).
  - Variable costs are split per cell into `m · revenue` and the rest. `m` is the maintenance share: the rate of the cost-rule version valid on each day, averaged over the month. The rest is charged per rented day (`c = (VC − m · Rev) / R`), so `c` holds no maintenance and nothing is counted twice.
  - Fixed costs are charged per available day.
  - Scenario costs are `(c · R1 + m · Rev1 + o)(1+k) + r · A1 · (1+k)`, where `o` is cost in cells without rentals or fleet, `r` the fixed cost per available day, and `k` the cost lever, which scales every cost (A-023).
  - With no levers the split adds back to the gold costs exactly: tier T to 1e-9 relative (test), and on every run in the results files (S-42: profit 32,250,626.81 against 32,250,626.81 in gold).
- **Monte Carlo.**
  - Elasticities come from a multivariate normal `N(eps_hat, Sigma)` with the full cluster-robust class covariance.
  - Noise is `n = exp(u − sigma²/2)`, `u ~ N(0, sigma²)`, independent per draw, segment and month. `sigma` is the regression's residual standard deviation. Its level is the segment-month, which is the level of the residual; `E[n] = 1`.
  - The noise multiplies the capped expectation, because the residual is measured on realised rented days. The first version applied it to demand before the cap. Draws above the cap were then cut in the baseline, extra fleet "released" them, and a fleet-only scenario gained revenue in the Monte Carlo although its point estimate was 0 (reviewer, Phase 4). Now a fleet-only scenario has revenue `Δ = 0` in every draw, and the baseline's mean is the history (tests in `tests/engine/test_whatif.py`).
  - Independence is an approximation. The fit reports the residual correlations (`experiments/results/whatif_<run>.json`): within a segment at lag 1, from −0.009 to +0.134 over the six runs (+0.090 on S-42); between segments, from −0.021 to −0.008.
  - Baseline and scenario of a draw share `n` (common random numbers), so `Δ` is exactly 0 without levers, and the noise scales the effect rather than adding a level error to it.
  - Two named streams (elasticity, noise) are spawned from `SeedSequence(seed)`. The seed is the SHA-256 of the profile id, the data version, the selected segments, the number of draws, the elasticity toggle and the per-segment lever values rounded to 1e-9 (ADR-0006). The same scenario therefore gives the same bytes, whichever way its levers are spelled, and two filter selections never share draws.
- **Outputs.**
  - Medians, the 50 / 90 / 95 % intervals, and `P(Δ > 0)` for both revenue and profit.
  - A monthly fan: the scenario level and Δ per horizon month, with quantiles.
  - Tornado: each lever value (each class, branch, or the global value) at −10 % and +10 %, the others at baseline, at the point estimate without noise. Both the revenue and the profit effect are reported, ranked by the profit spread (by revenue when the profile has no costs).
- **Extrapolation.** For each class, the range of `ln P` net of the segment and month effects is `[low, high]`: the price deviations the slope was estimated from. A price lever value `p` extrapolates when `ln(1+p)` is outside the range of the classes it applies to (A-022). Raw `ln P` is not used because it includes the segment level and the common inflation drift, which the fixed effects absorb and which do not identify the slope (test: a common drift does not change the range). On S-42 the SUV range is −9.5 % to +10.7 %, so SUV +18 % is flagged. Demand, fleet and cost levers have no estimated parameter and carry no flag.

## Consequences
- Positive:
  - The gate is met on S-42: 4 of 5 classes covered, byte-identical repeat runs, 37 ms median per simulation with the fit cached (KB target < 300 ms). On M-42 the simulation takes 88 ms (median).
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
- The cap as `U_cap` only: the expected rented days of a month that ran above it would fall below the history, and any demand lever would first have to refill the cut.
- Noise on demand before the cap: extra fleet releases noise-driven demand (see Monte Carlo above).
- Noise persistent per segment (perfectly correlated across months): the measured lag-1 autocorrelation is at most 0.134.
- Independent noise for baseline and scenario: Δ would carry pure level noise, and a zero scenario would have `P(Δ > 0) ≈ 0.5`.
- Raw `ln P` span as the extrapolation range: it includes the inflation drift and flags too little.
