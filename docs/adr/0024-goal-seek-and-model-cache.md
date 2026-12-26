# ADR-0024: Goal seek for revenue, and one bounded cache for fitted models

- Status: accepted (requested by the human on 2026-12-26)
- Date: 2026-12-26
- Relates to: ADR-0008, ADR-0016, ADR-0017, ADR-0020 (amendment: the solver waits for E4), ADR-0021, ADR-0022

## Context
ADR-0020 split feature F4: the break-even was built before Phase 8, and a solver that looks for lever values had to wait until experiment E4 measured how well the What-If model predicts a known year. E4 is done (`experiments/results/e4_summary.md`, synthetic data, six data sets): the revenue of the 12 held-out months has a WAPE of 2.8 to 4.9 %, the profit one of 65.0 to 94.1 %. The condition is met, and the result decides the scope: a target can be set for revenue, not for profit.

## Decision: goal seek
`POST /whatif/goal-seek` (`whatif_goal_seek`, tag `whatif`, explain kind `goal`) returns the value of **one** lever and key that gives a wanted change of revenue, with the other levers of the scenario in force. The change is the point estimate, `revenue.point` of `/whatif/simulate`.

### Algorithm (`engine/goal_seek.py`)
With `y = 1 + v`, one segment-month of the scenario earns `min(D y^a, C y^b) · P y^c`. `D` is the demand and `C = max(u_cap, R0 / A0) · A1` the most days that can be rented, both with the lever at 0.

| Lever | a | b | c |
|---|---|---|---|
| price | ε | 0 | 1 |
| demand | 1 | 0 | 0 |
| capacity | 0 | 1 | 0 |

1. A cell changes between "free" and "capped" at most once, at `ln y = ln(C / D) / (a - b)`. The range of the slider is cut at these points and at 0.
2. Between two cuts the revenue is `F(t) = Σ w_j e^(k_j t)` with `t = ln y`. The weights are not negative because revenue is not, so `F'' ≥ 0`: `F` is convex and turns at most once, at the only zero of `F'`. That point is found by bisection and becomes a cut as well.
3. `F` is continuous and monotone on each of the finitely many pieces. The smallest and the largest change therefore lie at ends of pieces, and the target is reached inside a piece exactly when it lies between the values of its ends.
4. The pieces are visited from 0 outwards, upwards and downwards. The first one that reaches the target is bisected with `point_delta` itself until two neighbouring floats remain. The answer is the value nearest to 0, the positive one on a tie.

`F` only finds the pieces: every number that is returned has been evaluated with `point_delta`. At a cap point the slope can fall, so the curve as a whole is not convex and may have several peaks; that is why the pieces are needed. For demand and capacity the exponents are 0 or 1 and the revenue never falls. A baseline with a negative revenue breaks step 2 and raises an error.

**Tolerance.** A solution misses the target by at most `1e-12 · (baseline revenue + largest reachable change)`. Rounding of the sums is about 1e-15 of that. Nothing is random.

### Answers
- `solved`: the exact value with the change it gives and the full lever map, and the same three for the nearest slider position, because that is what "Apply" sets. Whether the value is outside the price range the model was estimated on (`extrapolation`, the rule of the simulator: not checked with the elasticity off), and in how many segment-months the cap cuts demand (`capped`, `cells_capped` of `cells`).
- `unreachable`: the smallest and the largest change inside the slider limits and the values that give them.
- `refused`, with a reason:
  - `metric_unsupported`: any metric other than the revenue measure of the What-If section. For profit the message refers to E4 and quotes no figure, because the service does not read the stored result; for a single cost it says that no experiment tested its forecast. `target` and `baseline` are null, because both would be amounts of revenue.
  - `reaction_not_measured`: a price lever that moves a group whose 95 % interval contains 0, also with the elasticity off. Switching the reaction off does not make it known.
  - `lever_no_effect`: a cost lever, a lever that applies to no segment of the selection, or one that leaves revenue unchanged on its whole range (capacity without a cap).
- An invalid request is an error (422), not a refusal: an unknown metric, lever or key, no target or two, a target that is not finite, a profile without What-If.

**The key `*`** follows `lever_values`: a value that is set for a single key wins. The search moves the rest, and the notice `explicit_keys_kept` names what stays. A value already set for the searched lever and key is replaced. Another price lever in force that moves an unmeasured group does not block the search, but the notice `unmeasured_in_force` says that its part of the change is not reliable.

## Decision: results of the published data are computed once
A backtest fitted two elasticity models per request and per Explain, although a fit depends on the published data and not on the request.

- `metrics/cache.py` has one generic `VersionedCache`: results per profile, data version and key, thread-safe, least recently used out first. A result of a new data version drops the older versions of that profile. The data version is the start of the content hash, which covers every served table, so a changed table means another key.
- `ModelCache` is built on it and holds at most 32 fits. The key has everything that changes a fit: profile, data version, elasticity section, time effects and the cut `until`. The simulator, the surface, the goal seek and the backtest share it. A horizon that ends with the data uses the simulator's own model as its hindsight model.
- The blast radius keeps what each error rule holds back (at most 8 entries). It is the only query of that view that reads every quarantined payload, and it does not depend on the selected rules.
- A slow computation blocks only callers of the same key; this replaces the global `fit_lock`. A failure is never stored. The arrays of a stored fit are read-only.
- The factor bridge has no cache. It converted the same decimals to float64 again for every factor of every step; now each value is converted once.

Every response stays the same to the last digit (550 stored requests on S-42 and on M-42, compared before and after). Latency before and after: `experiments/results/history/api_latency_*_20261226T15*.md` and `*_20261226T16*.md`. The first request after a start or a new release still pays for the fits.

## Rejected alternatives
- **A target for profit**: E4 shows errors of the size of the profit itself; an exact-looking price from such a forecast would mislead.
- **Several levers at once, or an optimum**: a target has no single answer then, and ADR-0020 rejects an automatic optimiser.
- **Scan the slider grid, then bisect** (the roadmap's plan): a peak between two grid points is missed, so "unreachable" could be wrong.
- **Newton or a general root finder**: no guarantee at the kinks, and no proof that the nearest solution was found.
- **Return the slider position only**: the page could not say how far it is from the target.
- **Cache whole responses**: the key would hold the filters and the horizon, so the hit rate would be low and the memory hard to bound.
- **Compute the fits at startup or in the ETL**: a slower start, or a second place that must know the profile's model, to save one request.
- **Let DuckDB convert the decimals (`fetchnumpy`)**: not guaranteed to round like Python's `float(Decimal)`, so numbers could change in the last digit.
